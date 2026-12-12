# Phase 0 Research & Codebase Audit: NDSI Thematic Map Workflow

**Feature**: `001-ndsi-map-workflow`  
**Date**: 2026-12-11  
**Spec**: [spec.md](./spec.md)

This document consolidates the repository audit, traces existing workflows end-to-end, evaluates supported Earth observation products, resolves scientific and architectural decisions, and identifies gaps and conflicts between the active specification and the implementation planning requirements.

---

## 1. End-to-End Trace of Existing Workflows

### 1.1 Existing Local Scientific Raster Workflow (`/atlas/rasters`)

GeoHarvest already includes a clean, content-addressed scientific raster workflow pipeline for local assets. Tracing it end-to-end establishes the exact execution, storage, and tile-serving backbone to reuse:

```text
Frontend: frontend/src/views/RasterWorkflowsView.vue
  ├── Reuses active AOI from useHarvestStore() (frontend/src/stores/harvestStore.ts)
  ├── Loads operators via GET /api/processing/workflows/operators
  ├── Loads local catalog assets via GET /api/processing/workflows/sources
  └── Submits POST /api/processing/workflows (202 Accepted)
        │
Backend API: backend/app/api/raster_workflows.py (PREFIX = "/api/processing/workflows")
  ├── compile_workflow() in backend/core/processing/workflows/plan.py
  │     ├── Validates AOI via AOIEngine.validate_and_analyze() (backend/core/aoi/engine.py)
  │     ├── Queries local DB Asset + Dataset via _catalogue_assets() (plan.py:155-204)
  │     ├── Captures file_version() (inode/mtime/size + sidecars, plan.py:112-126)
  │     ├── Builds deterministic analysis grid (_analysis_grid(), plan.py:265-297)
  │     ├── Validates operator DAG from OPERATORS (backend/core/processing/workflows/operators.py)
  │     └── Hashes canonical plan JSON into SHA-256 plan["key"] (identity(), plan.py:107-109)
  ├── jobs.submit(db, plan, name) in backend/core/processing/workflows/jobs.py
  │     └── Inserts deduplicated Job(id="raster_<key>", type="raster_workflow") + ProcessingTask
  └── job_engine.enqueue_workflow(job.id) in backend/core/jobs/engine.py:1551
        │
Background Execution: backend/core/jobs/engine.py:_run_job() -> workflows/jobs.py:run()
  ├── Atomically transitions Job QUEUED -> RUNNING; broadcasts WS "job_status" (backend/app/api/ws.py)
  ├── Dispatches CPU work via GeoProcessExecutor.run_cpu_bound() (backend/core/processing/executor.py)
  └── execute_workflow() in backend/core/processing/workflows/engine.py:203-259
        ├── Streams 256x256 windows on analysis grid via WarpedVRT + geometry_mask()
        ├── Converts each output to validated COG (LAYOUT=COG, DEFLATE, 256x256 blocks, Float64, NaN)
        ├── Writes manifest.json to staging dir & atomically renames to data/processed/workflows/<key>/
        └── Persists ProcessingTask.checkpoint["manifest"], marks Job COMPLETED, broadcasts WS event
        │
Map Display:
  ├── Frontend polls GET /api/jobs/{job_id} -> fetches GET /api/processing/workflows/{job_id}/result
  ├── Persists ?job=<job_id> in route query for refresh recovery
  ├── Renders 256x256 EPSG:3857 RGBA PNG tiles via MapView.vue OpenLayers XYZ layer:
  │     GET /api/processing/workflows/{job_id}/{output_id}/tiles/{z}/{x}/{y}.png
  │       -> engine.tile() (backend/core/processing/workflows/engine.py:274-309)
  │       -> WarpedVRT to EPSG:3857 256x256 + palette interpolation + LRU _TILE_CACHE + ETag
  ├── Point inspection: GET .../{output_id}/point -> engine.point_values()
  └── GeoTIFF download: GET .../{output_id}/export.tif -> FileResponse
```

### 1.2 Existing Prototype Conversational Thematic Map Path (`/ask` and `/maps/:shareId`)

The repository also contains an in-progress prototype of conversational thematic maps that already connects chat to a left-hand map panel, but has critical scientific, security, discovery, legend, and progress gaps:

- **Chat & Intent**: `frontend/src/views/AskView.vue` → `POST /api/ai/chat/stream` (`backend/ai/api/chat.py`) → `ChatService.prepare_execution()` (`backend/ai/services/chat_service.py`) → `requested_spectral_index()` & `extract_prompt_date_range()` (`backend/ai/services/map_intent.py`) → creates `ThematicMap` (`backend/ai/models.py:56-70`) linked 1:1 to assistant `AIMessage` and returns `map_id` in SSE `event: done`.
- **Left-Hand Map & Shared View**: `frontend/src/components/NdsiMap.vue` docked left inside `AskView.vue` (54% default resizable split) and reused read-only in `frontend/src/views/SharedThematicMapView.vue` at `/maps/:shareId`.
- **Thematic Map API & Processing**: `backend/app/api/thematic_maps.py` → `jobs.run()` branches on `plan.get("kind") in ("ndsi", "spectral_index")` (`workflows/jobs.py:65`) → `backend/core/processing/workflows/ndsi.py` → writes Float32 COG to `data/processed/workflows/<version>/ndsi_<day>.tif` → serves tiles via `engine.tile()` at `/api/thematic-maps/shared/{share_id}/tiles/{day}/{z}/{x}/{y}.png`.

### 1.3 Key Gaps Found in Existing Prototype (Justifying Targeted Upgrades)

| Subsystem | Existing File(s) | Concrete Gap / Defect Found |
|---|---|---|
| **Security / Access Control** | `backend/app/api/thematic_maps.py:98,170-172` | **CRITICAL**: `GET /api/thematic-maps/shared/{share_id}` returns `map_state()` which leaks `"id": item.id` (the write/edit capability key), allowing read-only recipients to call `/edit/{id}/*`. |
| **Scientific Reflectance (PB 04.00+)** | `backend/core/processing/workflows/ndsi.py:533-534` | **CRITICAL**: `(b0 >= 0) & (b1 >= 0)` masks pure snow/glacier ice pixels whenever Sentinel-2 Collection 1 L2A `offset = -0.1` yields slightly negative SWIR16 BOA reflectance (DN < 1000). |
| **Resampling & Compositing** | `backend/core/processing/workflows/ndsi.py:283-291,491-497,549-558` | Defaults to `Resampling.nearest` for continuous reflectance bands (aliasing 10 m B03 → 20 m); hardcodes `EPSG:4326` grid with 2048 px cap; `monthly`/`composite` modes use greedy lowest-cloud-scene first-pixel fill instead of pixel-wise temporal median; `output["scenes"]` records candidate scenes rather than contributing scenes. |
| **Local-First Discovery & Preview** | `backend/core/processing/workflows/ndsi.py:423-484`; `backend/core/catalog/engine.py` | Completely ignores local `Dataset`/`Asset`/`data/downloads/`; hardcodes remote Element84 S3 allowlist; no pre-run scene preview endpoint (dates, footprints, cloud %, local vs remote coverage); `CatalogEngine` is write-only. |
| **AOI / CRS Validation** | `backend/core/aoi/engine.py:56-126`; `backend/app/api/aoi.py:66-103`; `backend/core/aoi/shapefile.py:15-41` | Empty polygon returns `valid=True, bbox=[nan,...]`; projected GeoJSON coords without `crs` return `valid=True, area_km2=nan`; Feature/Geometry-level `crs` ignored; multi-file `.shp` upload breaks if primary `file` is `.dbf`/`.prj` instead of `.shp`; zip bomb header-only size check; path traversal in `/download/{aoi_id}` & `/saved/{aoi_id}`; no OL `Modify` vertex editing; `NdsiMap.vue` ignores `useHarvestStore()`. |
| **Conversational Inputs** | `backend/ai/models.py:117-124`; `backend/ai/services/map_intent.py`; `chat_service.py` | `ChatRequest` cannot carry active workspace AOI; no named-AOI or multi-month/relative date extraction; reply always asks for AOI even when one is already selected; no multi-turn slot-filling; right-hand chat pane shows no live job progress. |
| **Job Engine, WS & Recovery** | `backend/core/processing/workflows/jobs.py`; `ndsi.py:649-689`; `backend/core/jobs/engine.py:1760`; `thematic_maps.py:97,234` | `ndsi.execute()` never pushes WS progress; `map_state()` omits `job_id`; `/run` uses random UUID instead of content-addressed key (no dedup/reuse); `cancel_job()` leaves `ProcessingTask.status="running"`; crash recovery restarts `ndsi.execute()` from 0% ignoring completed date COGs; `PUT /selection` nulls omitted fields. |
| **Legend & Tile Caching** | `backend/app/api/thematic_maps.py:31-43,334-352`; `workflows/engine.py:33,274-309` | `Legend` only supports continuous ramp `{title, low, high, colors}` — no class breaks, labels, NoData appearance, or optional threshold snow mask; tiles return `Cache-Control: no-store` with no `ETag`; global 256-tile LRU thrashes; empty tiles outside raster extent still open COG. |
| **Provenance & State Persistence** | `backend/core/processing/workflows/ndsi.py:566-591`; `backend/ai/models.py:56-70` | Zero GDAL tags written to NDSI GeoTIFF; no `manifest.json` on disk; outputs not registered in `Dataset`/`Asset`/`AssetLineage`; `ThematicMap` does not persist `viewport`, `selected_date`, `visible_layers`, or `selected_scene_ids`; `App.vue:519` shows empty 60 px Tools sidebar on `/maps/:shareId`. |
| **Provider Reliability** | `backend/providers/planetary_computer/provider.py:14,24-37`; `backend/core/discovery/manager.py:157-279` | Planetary Computer SAS token cache has no TTL (tokens expire after ~1 h causing 403s); `DiscoveryManager` silently substitutes wrong missions (e.g. Landsat for MODIS) and fabricates fake sine-wave GeoTIFFs on zero results — MUST NEVER occur in scientific NDSI workflow. |

---

## 2. Supported Satellite Products Evaluation & First Product Justification

### Candidate Audit (from `backend/core/satellites/catalog.py`, `bands.py`, and provider adapters)

| Product (`collection_id`) | Green SR Band | SWIR1 SR Band | Quality Mask Band | Open Access / Providers in Repo | Scientific & Repo Readiness |
|---|---|---|---|---|---|
| **Sentinel-2 L2A Collection 1** (`sentinel-2-c1-l2a` / `sentinel-2-l2a`) | `B03` (`green`, 560 nm, **10 m**) | `B11` (`swir16`, 1610 nm, **20 m**) | `SCL` (`scl`, **20 m**, 12 classes) | `OPEN_PUBLIC` (no credentials): AWS Earth Search (`sentinel-2-c1-l2a`, public COGs with `raster:bands` scale/offset) & Planetary Computer (`sentinel-2-l2a`, SAS COGs); CDSE optional | **READY FIRST**: Best spatial (20 m) & temporal (5 d) resolution for mountain basins like Ladakh; `raster:bands` scale/offset exposed directly; `scl` discrete mask simple & well-defined; already wired in `aws_earthsearch/provider.py`, `planetary_computer/provider.py`, `bands.py`, and `ndsi.py`. *(Gap to fix: add `scl` to `MASTER_MISSIONS[0].bands` and provider band mapping; add PC SAS TTL.)* |
| **Landsat 8/9 C2 L2** (`landsat-c2-l2`) | `SR_B3` (`green`, 560 nm, **30 m**) | `SR_B6` (`swir16`, 1610 nm, **30 m**) | `QA_PIXEL` (`qa_pixel`, **30 m**, 16-bit bitmask) | `OPEN_PUBLIC` on Planetary Computer (SAS); AWS Earth Search uses requester-pays USGS S3 | **DEFERRED (v2)**: 30 m / 8-day revisit; USGS C2 L2 scale (`0.0000275`) / offset (`-0.2`) and `QA_PIXEL` bitmask decoding unimplemented; AWS S3 requester-pays fails without credentials; `MasterCatalog._by_collection["landsat-c2-l2"]` currently collides with `landsat-thermal-lst`. |
| **Landsat 4/5/7 C2 L2** (`landsat-c2-l2-historical`) | `SR_B2` (`green`, 30 m) | `SR_B5` (`swir1`, 30 m) | `QA_PIXEL` (30 m) | Historical only (1982–2021) | **DEFERRED**: Collection ID mismatch (`landsat-c2-l2-historical` vs STAC `landsat-c2-l2`), `swir1` vs `swir16` mismatch, no active acquisitions. |
| **MODIS MOD09A1 v061** (`modis-09a1-061`) | `sur_refl_b04` (500 m) | `sur_refl_b06` (500 m) | `qa` (`sur_refl_state_500m`, 500 m) | NASA Earthdata / PC | **DEFERRED**: 500 m resolution too coarse for valley glaciers/watersheds; NASA CMR adapter calls invalid `/stac/search`; `DiscoveryManager` currently spoofs Landsat as MODIS. |
| **VIIRS / Resourcesat / ASTER / PlanetScope / Cartosat** | Missing Green (VIIRS) or missing SWIR1 (PlanetScope/Cartosat) or no SR/QA (AWiFS/ASTER) | — | Missing / uncalibrated | Restricted / Commercial / Simulated fallback | **INELIGIBLE** for calibrated NDSI without major upstream work. |

### Decision R-1: First End-to-End Supported Product
- **Decision**: Support **Sentinel-2 Level-2A Collection 1 (`sentinel-2-c1-l2a`)** via local catalog/downloads first, then AWS Earth Search STAC (primary open COG provider) with Planetary Computer `sentinel-2-l2a` (secondary fallback after adding SAS token TTL). Local catalog lookup also matches `sentinel-2-l2a` items whenever verified `green`/`B03`, `swir16`/`B11`, and `scl` bands exist on disk.
- **Rationale**: Highest open-access spatial/temporal fidelity for cryosphere & Ladakh snow mapping (20 m SWIR1/SCL, 5-day revisit), zero-credential public COG access on AWS Earth Search, explicit `raster:bands` radiometric metadata, and existing partial support in `ndsi.py`, `aws_earthsearch/provider.py`, and `bands.py`.
- **Alternatives Considered**: Landsat 8/9 C2 L2 (rejected as first product due to requester-pays AWS S3, unimplemented `QA_PIXEL` bitmasking, catalog collection collision, and coarser 30 m / 8-day sampling); MODIS (rejected due to 500 m resolution and broken NASA CMR STAC adapter).

---

## 3. Architectural & Scientific Decisions

### Decision R-2: Working CRS, Output Resolution, Alignment & Resampling
- **Decision**: Compute numeric NDSI rasters on a **projected metric local UTM working grid** derived from the AOI centroid via `CRSEngine.recommend()` (`backend/core/crs/engine.py:58-118`, e.g. `EPSG:32643` for Leh/Ladakh; if all contributing granules share one native UTM zone, snap directly to that zone's 20 m pixel grid) at **20 m** native resolution (matching `B11` SWIR1 & `SCL`). Cap interactive output grid at `4096 × 4096` pixels (16.7 M pixels; coarsening cleanly in integer multiples of 20 m with explicit `resolution_m` disclosure when an AOI exceeds ~82 km on a side, such as the full 54,266 km² Ladakh sample polygon).
  - **Band Resampling**: `B03` (Green, 10 m → 20 m): `Resampling.average` (energy-conserving downsampling; `bilinear` if warping across UTM zones); `B11` (SWIR1, 20 m): `Resampling.bilinear` (identity when already on native 20 m grid); `SCL` (20 m categorical): strictly `Resampling.nearest`.
  - **COG Overviews**: `OVERVIEW_RESAMPLING="AVERAGE"` for continuous Float32 NDSI rasters.
  - **Display Tiles**: `engine.tile()` warps from the stored UTM Float32 COG to `EPSG:3857` 256×256 RGBA PNG on demand (already supported by `WarpedVRT` in `workflows/engine.py:279`).
- **Rationale**: Eliminates longitude/latitude area distortion, avoids unnecessary reprojection of 20 m B11/SCL pixels prior to spectral math, preserves accurate snow-area statistics (`m²`/`km²`), and aligns with `plan.py`'s existing multi-CRS grid capability while keeping AOI interchange in `EPSG:4326` and map tiles in `EPSG:3857`.
- **Alternatives Considered**: Keeping `EPSG:4326` grid in `ndsi.py:283-291` (rejected because degree pixels warp unevenly with latitude, force resampling of every UTM granule before calculation, and distort area calculations).

### Decision R-3: Sentinel-2 L2A Radiometric Scaling, Negative BOA Clamping & SCL Policy
- **Decision**:
  1. **Scale & Offset Resolution**: Read `(scale, offset, nodata)` per asset in priority order: (a) STAC `raster:bands[0]` (`nodata` defaults to `0` when missing or `None`), (b) GeoTIFF internal GDAL `src.scales`/`src.offsets` when non-identity, (c) Sentinel-2 product processing-baseline fallback (`PB >= 04.00` / `sentinel-2-c1-l2a`: `scale=0.0001, offset=-0.1, nodata=0`; `PB < 04.00`: `scale=0.0001, offset=0.0, nodata=0`). Local pre-scaled Float32 reflectance rasters (`dtype=float32/float64`) use `scale=1.0, offset=0.0, nodata=NaN`.
  2. **BOA Reflectance Conversion & Clamping**: Convert source `nodata` (DN = 0) to `NaN` prior to warping. Compute `refl = dn * scale + offset`. Reject physically impossible outliers (`refl < -0.1` or `refl > 1.5` → `NaN`). Clamp minor PB 04.00+ atmospheric-correction negative retrieval noise `[-0.1, 0.0) → 0.0` so pure snow/ice pixels with strongly absorbed SWIR16 (DN < 1000) are preserved rather than dropped.
  3. **NDSI Computation**: `denom = green + swir1`; valid mask requires `inside_aoi & clear_scl & isfinite(green) & isfinite(swir1) & (denom > 0)`; `ndsi = clip((green - swir1) / denom, -1.0, 1.0)`; invalid pixels set to `np.nan` (`Float32`, `nodata=NaN`). Valid `0.0` (when `green == swir1 > 0`) is strictly preserved.
  4. **SCL Masking Rule**: Default `standard` policy keeps `SCL ∈ {4 (Vegetation), 5 (Bare/Not-vegetated), 6 (Water), 11 (Snow/Ice)}` and masks `{0 (NoData), 1 (Saturated/Defective), 2 (Dark/Topographic Cast Shadows), 3 (Cloud Shadows), 7 (Unclassified), 8 (Cloud Medium), 9 (Cloud High), 10 (Thin Cirrus)}`. An optional `alpine_shadows` toggle (kept off by default; documented for stakeholder review) may additionally retain `SCL = 2` for shadowed Himalayan glacier valleys.
- **Rationale**: Fixes the critical PB 04.00+ snow-drop bug in `ndsi.py:533-534`, satisfies all numerical acceptance examples (`(0.60-0.20)/(0.60+0.20)=0.50`, valid `0.0`, masked `NaN`), and guarantees scientific reproducibility.
- **Alternatives Considered**: Strict `(b0 >= 0) & (b1 >= 0)` without clamping (rejected because it systematically creates holes over bright alpine snowpacks in Sentinel-2 Collection 1).

### Decision R-4: Local-First Discovery, Scene Caching & Multi-Date vs. Composite Policy
- **Decision**:
  1. **Local-First Lookup**: Query DB `Dataset`/`Asset` + `data/catalog/` for Sentinel-2 scenes (`collection IN ('sentinel-2-c1-l2a', 'sentinel-2-l2a')`) intersecting AOI and date range whose local files exist on disk AND verify band completeness (`green`/`B03`, `swir16`/`B11`, `scl` either as separate band assets or identified bands inside a stacked GeoTIFF via `geoharvest:band_keys` / band descriptions). Local RGB+NIR-only stacks (like the current 141 scenes in `data/downloads/Ladakh_Cryo_S2/`) are explicitly marked `missing_bands: ["swir16", "scl"]` so they are never falsely treated as NDSI-ready.
  2. **Coverage Classification**: Classify discovery into `complete_local`, `partial_local`, `remote_downloadable`, or `no_matching_imagery`. Never invoke `DiscoveryManager`'s cross-mission spoofing or synthetic fallback.
  3. **Acquisition When Needed**: For remote scenes selected for execution, acquire only the 3 required bands (`green`/`B03`, `swir16`/`B11`, `scl`) — either via resumable `DownloadEngine` into a managed scene cache (`data/downloads/_ndsi_cache/sentinel-2-c1-l2a/<YYYY>/<MM>/<scene_id>/<band>.tif`, registered in `Dataset`/`Asset` with STAC `raster:bands` scale/offset preserved in `Asset` / GeoTIFF tags so subsequent runs reuse them as `complete_local`!) — with range-resumable `.part` recovery and zero synthetic fallback.
  4. **Default Multi-Date & Optional Composite**: Default `composite_mode = "daily"` produces one dated NDSI COG per acquisition date (same-day MGRS tiles mosaicked by lowest scene cloud cover first for seamless same-pass swaths) with a date selector on the map. Optional `monthly` and `composite` modes compute a **pixel-wise temporal median (`np.nanmedian`)** across all valid cloud-screened NDSI observations in the period, recording exact contributing scene IDs and `"pixel_median"` method in GeoTIFF tags and `manifest.json`.
- **Rationale**: Satisfies local-first reuse, eliminates repeated network fetches across AOI/parameter tweaks, makes downloads resumable via existing `DownloadEngine`, and replaces the scientifically flawed greedy-first-pixel compositing in `ndsi.py`.
- **Alternatives Considered**: Streaming remote COGs via `/vsicurl/` without caching locally (rejected as default because it cannot reuse downloaded assets across reruns or survive intermittent connectivity, though window-clipped local COG acquisition keeps disk footprint small for large scenes).

### Decision R-5: Unified Raster Storage, 256×256 Tiles, Legend Schema & Optional GeoServer Publishing
- **Decision**:
  - Store authoritative Float32 NDSI COGs + `manifest.json` under `data/processed/workflows/<plan_key>/` (reusing `workflows/jobs.py:workflow_root()`) with full provenance GDAL tags embedded in the GeoTIFF header and lineage registered in `Dataset`/`Asset`/`AssetLineage`.
  - Serve 256×256 `EPSG:3857` RGBA PNG map tiles directly via `GET /api/thematic-maps/shared/{share_id}/tiles/{date_key}/{z}/{x}/{y}.png?v=<plan_key_8>-<style_hash>` backed by `workflows/engine.py:tile()` (upgraded with bounds short-circuit, expanded 2048-entry LRU cache keyed by `(plan_key, filename, style_hash, z, x, y)`, `ETag`, and `Cache-Control: public, max-age=31536000, immutable`).
  - Extend `Legend` schema to support `mode: "continuous" | "classified" | "snow_mask"`, `low`/`high`, `colors`, optional `breaks`, `labels`, `snow_threshold` (default `0.40`), and `nodata_style` (`color`, `opacity`, `label`). Every legend save updates `thematic_maps.legends` and recomputes `style_hash` without touching the numeric COG or re-running the job.
  - Keep optional GeoServer publishing (`geoserver_manager.ingest()`) asynchronous and non-blocking when `settings.geoserver_enabled` is true; GeoServer unavailability never blocks NDSI map completion or tile display.
- **Rationale**: Reuses GeoHarvest's proven `engine.py` 256×256 tile renderer with sub-second live style re-rendering (including discrete class breaks, snow masks, and NoData colors that GeoServer's current ramp-only SLD generator cannot express), while still enabling OGC WMS export when GeoServer is running.
- **Alternatives Considered**: Routing primary interactive tiles through GeoServer WMS + SLD regeneration on every legend edit (rejected because GeoServer is optional in local mode, currently disabled by default in `config.py:23`, and its SLD generator only supports `type="ramp"` without `intervals`/`labels`/NoData styling).

### Decision R-6: Share-Link Security, Persisted Map State & Capability Access Model
- **Decision**:
  - Preserve GeoHarvest's single-workspace capability-token model (`edit_id = ThematicMap.id` for write/edit; `share_id = ThematicMap.share_id` for read-only view) and **fix the critical security breach** by stripping `id` from `GET /api/thematic-maps/shared/{share_id}` and explicitly returning `"access": "read_only"`.
  - Persist full shareable map state on `ThematicMap`: `geometry`, `start_date`, `end_date`, `max_cloud_cover`, `composite_mode`, `selected_scene_ids`, `selected_date`, `viewport` (`center`, `zoom`, `extent`), `visible_layers` (`basemap`, `aoi`, `ndsi`, `ndsi_opacity`, `footprints`), `legends`, `job_id`, `created_at`, `updated_at`.
  - Subsequent style edits by the creator **do appear on the existing share link** (live-linked via persisted `legends` + `style_hash` + WebSocket notification), communicated explicitly in both the creator share bar and shared viewer header (`"Read-only live view — automatically reflects processing progress and legend updates"`).
- **Rationale**: Matches GeoHarvest's existing no-login local/team deployment model, strictly separates view vs. edit capability, and fulfills live sharing from AOI selection through completion and legend updates on one stable URL.
- **Alternatives Considered**: Immutable point-in-time share snapshots (rejected because a link shared during AOI setup or active processing would freeze permanently and never reveal the completed NDSI map).

---

## 4. Conflicts Between `/speckit-plan` Request and Active `spec.md` (Flagged for Clarification)

| ID | Topic | Active `spec.md` | `/speckit-plan` Request / Existing Code | Proposed Plan Resolution & Decision Needed |
|---|---|---|---|---|
| **C-1** | **Shapefile missing `.prj` (ambiguous CRS)** | `spec.md` Assumptions (L151): if `.prj` omitted and coords are within lat/lon bounds, assume geographic CRS. | Prompt §1 requires validating missing/ambiguous CRS; existing `backend/core/aoi/shapefile.py:28-37` strictly rejects missing `.prj`. | **Plan adopts strict rejection** of missing `.prj` and out-of-range unprojected GeoJSON to prevent silent misplacement. *Confirm if strict `.prj` requirement should override `spec.md` Assumption L151.* |
| **C-2** | **Earliest stage for Share Link** | `spec.md` FR-018: Share link available from initial draft (even before AOI). | Prompt §6: "Design sharing from AOI selection onward." | **Plan enables sharing from draft open (strict superset)**, showing `"Waiting for AOI"` before AOI selection and the AOI boundary immediately once defined. *Confirm whether draft-without-AOI sharing is desired or should be gated on AOI presence.* |
| **C-3** | **Rich Legend Controls & Threshold Snow Mask** | `spec.md` FR-014/015 covers title, min/max bounds, and ≥2 color stops (continuous ramp). | Prompt §3 & §5 request class breaks, custom labels, NoData appearance, and optional threshold-based snow classification. | **Plan implements full extended legend** (`continuous`, `classified`, `snow_mask`, breaks, labels, NoData color/opacity) as a backwards-compatible superset. *Confirm updating `spec.md` FR-014/015 to include these capabilities.* |
| **C-4** | **Pre-run Scene Preview & Local-First Selection** | `spec.md` US1/FR-008 moves directly from AOI + dates to imagery retrieval & calculation. | Prompt §2 requests local-first coverage classification (`complete_local` / `partial_local` / `remote_downloadable` / `no_matching_imagery`), footprints, dates, and quality preview before processing. | **Plan adds automatic/on-demand Scene Discovery Preview** while keeping one-click `Calculate NDSI` fast path (auto-discovering if skipped). *Confirm adding pre-run scene preview to `spec.md`.* |
| **C-5** | **Right-Hand Job Progress Placement** | `spec.md` FR-002/008 requires left-hand map workspace and live progress without mandating right-pane placement. | Prompt §1 specifies: *"Keep the interactive map on the left and the conversation and job progress on the right."* Currently `NdsiMap.vue` renders progress only in the left panel. | **Plan adds a live `NdsiJobProgressCard` inside the right-hand chat pane** in `AskView.vue` (synced via WS) while retaining compact map-context status/period controls on the left (and standalone status on `/maps/:shareId`). *Confirm whether left-panel progress bar should be minimized when on `/ask`.* |
| **C-6** | **Working CRS Policy (`EPSG:4326` vs. Local UTM)** | `spec.md` is CRS-agnostic for internal processing. | Existing `ndsi.py:289` and `crs/engine.py:9` enforce `EPSG:4326`, while prompt §3 asks for scientifically sound working CRS, resolution, and band alignment. | **Plan computes numeric NDSI COG in local projected UTM at 20 m** (aligned with Sentinel-2 B11/SCL), while storing AOIs in `EPSG:4326` and serving tiles in `EPSG:3857`. *Confirm exception to `STRICT_OUTPUT_CRS = "EPSG:4326"` for scientific NDSI workflow COGs.* |
| **C-7** | **SCL Class 2 (Topographic Shadows) in Mountain Basins** | Not specified in `spec.md`. | Existing `ndsi.py:554` masks SCL class `2` (Dark/Cast Shadows). In steep Ladakh terrain, shadowed snow/glaciers are sometimes labeled SCL `2`. | **Plan masks SCL `2` by default (`strict` policy)** for clean cloud/shadow separation and exposes an optional `include_topographic_shadows` (`alpine`) setting. *Confirm default `strict` vs `alpine`.* |
