# Implementation Plan: NDSI Thematic Map Workflow

**Branch**: `001-ndsi-map-workflow` | **Date**: 2026-12-11 | **Spec**: [spec.md](./spec.md)  
**Input**: Feature specification [spec.md](./spec.md) and planning directive for the GeoHarvest conversational NDSI workflow.  
**Supporting Artifacts**: [research.md](./research.md) | [data-model.md](./data-model.md) | [contracts/api-contracts.md](./contracts/api-contracts.md) | [contracts/frontend-contracts.md](./contracts/frontend-contracts.md) | [quickstart.md](./quickstart.md)

> **Scope Guard**: Planning artifacts only — no application source code (`backend/`, `frontend/`, `tests/`) is modified until `/speckit-implement`. All changes remain scoped strictly to the NDSI workflow while preserving backward compatibility for existing GeoHarvest views and spectral indices.

---

## Summary

Extend GeoHarvest's existing conversational assistant (`/ask`), local-first catalog/discovery layer, resumable `JobEngine`, scientific raster workflow engine (`backend/core/processing/workflows/`), and OpenLayers workspace into a scientifically rigorous, end-to-end **NDSI Thematic Map Workflow**. Starting from a user typing `"Create an NDSI map"`, GeoHarvest extracts any supplied AOI/dates, asks only for missing inputs, anchors the interactive map on the left with conversation and live job progress on the right, validates polygon drawings / GeoJSON / zipped shapefiles, checks locally available Sentinel-2 L2A bands before downloading missing granules, computes calibrated Float32 NDSI Cloud-Optimized GeoTIFFs in a metric local UTM 20 m grid with provenance metadata, renders cache-busted 256×256 map tiles with editable continuous/classified/snow-mask legends without recomputation, and provides read-only live shareable links (`/maps/{share_id}`) across every stage.

---

## Technical Context

**Language/Version**: Python 3.11+ (backend), TypeScript 5.5 + Vue 3.5 (frontend)  
**Primary Dependencies**: FastAPI 0.115+, SQLAlchemy 2.0, Pydantic 2.8, Rasterio 1.3.10+, GDAL/PROJ, Shapely 2.0, Pyogrio 0.9, GeoPandas 1.0, NumPy/Pillow, httpx, Vue 3, Pinia, Vue Router 4, OpenLayers 10, Tailwind CSS 3  
**Storage**: PostgreSQL 16 + PostGIS 3.4 (SQLite WAL fallback locally); host filesystem (`data/aois/`, `data/downloads/_ndsi_cache/`, `data/processed/workflows/<plan_key>/`, `data/catalog/`)  
**Testing**: `pytest` + `pytest-asyncio` (deterministic local fixture suite + opt-in `@pytest.mark.live_provider` tests); `vue-tsc --noEmit` + Vite production build  
**Target Platform**: Linux server / Docker Compose (`geoharvest` on `:9009`, `geoharvest-db`, optional `geoharvest-geoserver`) + modern desktop/tablet web browsers  
**Project Type**: Full-stack geospatial web application (`backend/` + `frontend/`)  
**Performance Goals**: Intent detection & map dock open < 2 s; AOI validation/render < 3 s; first job stage update < 5 s; legend re-style tile update < 2 s (zero recomputation); cached tile hits < 30 ms  
**Constraints**: No external LLM key required to trigger or run NDSI; offline-reproducible via local fixture; strictly read-only shared links without leaking edit capability keys; no synthetic fake GeoTIFF substitution for missing Sentinel-2 imagery; interactive analysis grid bounded cleanly (≤ 4096×4096 pixels per period by default)  
**Scale/Scope**: Single-workspace local/team GeoHarvest deployment; basin-to-regional AOIs (e.g., Leh sub-basin to full Ladakh ~54,267 km²); up to 36 acquisition periods / 256 granules per run

---

## Constitution Check

*GATE: Checked pre-Phase 0 and re-evaluated post-Phase 1.*

The repository file `.specify/memory/constitution.md` currently contains the unratified default template placeholders (`[PROJECT_NAME] Constitution`). Until the user ratifies a custom constitution via `/speckit-constitution`, this plan enforces GeoHarvest's documented platform invariants from `README.md`:

| Principle / Gate | Pre-Design Check | Post-Design Check | Status |
|---|---|---|---|
| **1. "Everything is a job. Everything is persistent. Everything can resume."** | All NDSI processing runs via `JobEngine` (`type="raster_workflow"`), persists state in `jobs` / `processing_tasks` / `thematic_maps`, and checkpoints per date. | Adds resumable local band caching via `DownloadEngine`, per-date checkpoint resume in `ndsi.execute()`, content-addressed deduplication, and URL/DB state persistence across browser refreshes. | **PASS** |
| **2. Scientific Fidelity & Reproducibility** | Existing `ndsi.py` had PB 04.00+ negative SWIR1 drop bug, nearest-neighbor reflectance resampling, greedy compositing, and no GeoTIFF provenance tags. | Resolved via documented scale/offset + `[-0.1,0)→0` clamping, explicit resampling per band type, pixel-wise median compositing, embedded GDAL tags, and on-disk `manifest.json`. | **PASS** |
| **3. Security & Capability Isolation** | Existing `GET /api/thematic-maps/shared/{share_id}` leaked write key `item.id`; `/api/aoi/download/{id}` lacked path sanitization. | Stripped `id` from `/shared/*` responses (`access="read_only"`); sanitized `aoi_id` and zip extraction bytes. | **PASS** |
| **4. Reuse Before Invention & Non-Regression** | Plan reuses `workflows/engine.py`, `workflows/jobs.py`, `JobEngine`, `DownloadEngine`, `AOIEngine`, `CRSEngine`, `NdsiMap.vue`, `AskView.vue`, `harvestStore.ts`. | Only 2 new backend modules (`ndsi_discovery.py`, `ndsi_style.py`) and 4 focused frontend modules (decomposing 1,370-line `NdsiMap.vue`); existing routes/tests remain backwards-compatible. | **PASS** |

---

## Existing Raster Workflow Trace & Reuse Map

A full trace of the existing **Atlas Scientific Raster Workflow (`/atlas/rasters`)** and the existing **prototype Thematic NDSI path (`/ask`)** is documented in [research.md §1](./research.md#1-end-to-end-trace-of-existing-workflows). Summary of what is reused vs. what requires fixes or new code:

```text
Existing /atlas/rasters flow (REUSED BACKBONE):
  RasterWorkflowsView.vue + MapView.vue (reads harvestStore.aoi, persists ?job= in URL)
    -> POST /api/processing/workflows (backend/app/api/raster_workflows.py)
    -> compile_workflow() (backend/core/processing/workflows/plan.py: SHA-256 plan key, local Asset lookup)
    -> jobs.submit() (backend/core/processing/workflows/jobs.py: deduplicated Job + ProcessingTask)
    -> job_engine.enqueue_workflow() -> workflow_jobs.run() (backend/core/jobs/engine.py)
    -> GeoProcessExecutor.run_cpu_bound() (backend/core/processing/executor.py)
    -> data/processed/workflows/<key>/ (Float COG + manifest.json)
    -> engine.tile() (backend/core/processing/workflows/engine.py: 256x256 EPSG:3857 PNG + ETag + LRU)
```

| Capability | Existing Code to Reuse | Gap Requiring Changes / New Code |
|---|---|---|
| **Chat Trigger & Intent** | `backend/ai/services/map_intent.py`, `chat_service.py`, `AskView.vue` | Extend `ChatRequest` for active AOI reuse; parse multi-month/relative dates & named saved AOIs; ask only for missing inputs; support follow-up slot-filling turns; display right-hand live progress card. |
| **AOI Drawing / Upload / Validation** | `backend/app/api/aoi.py`, `backend/core/aoi/engine.py`, `shapefile.py`, `frontend/src/stores/harvestStore.ts`, `NdsiMap.vue` | Fix empty/zero-area/non-polygon validation, missing-CRS projected GeoJSON acceptance, shapefile sidecar ordering, zip bomb limit, and `aoi_id` path traversal; add OpenLayers `Modify` vertex editing and `harvestStore` active-AOI button in `NdsiMap.vue`. |
| **Local-First Discovery & Acquisition** | `backend/core/satellites/bands.py`, `backend/providers/aws_earthsearch/provider.py`, `planetary_computer/provider.py`, `backend/core/download/engine.py`, `backend/core/catalog/engine.py` | **New** `backend/core/processing/workflows/ndsi_discovery.py` for local-first band-completeness checks (`B03`+`B11`+`SCL`) & 4-state coverage preview; add `scl` to `catalog.py`/`providers`; add TTL to Planetary Computer SAS token cache; cache acquired bands locally via `DownloadEngine` with zero synthetic fallback. |
| **Scientific NDSI Processing** | `backend/core/processing/workflows/ndsi.py`, `backend/core/crs/engine.py`, `backend/core/processing/executor.py` | Fix PB 04.00+ negative SWIR1 clamping; switch to local metric UTM 20 m grid; use `average`/`bilinear` for reflectance & `nearest` for SCL; replace greedy compositing with pixel-wise `nanmedian`; write GDAL provenance tags, disk `manifest.json`, and `Dataset`/`Asset`/`AssetLineage`; distinguish `NO_IMAGERY_FOUND` vs `ALL_PIXELS_MASKED`. |
| **Jobs, Progress & Recovery** | `backend/core/jobs/engine.py`, `workflows/jobs.py`, `backend/app/api/ws.py`, `backend/core/recovery/manager.py` | Pass `broadcast` into `ndsi.execute()` for real-time WS stage events; expose `job_id` in creator state; content-address `plan_key` for deduplication; add cancel endpoint + fix `ProcessingTask.status` on cancel; resume completed date COGs on crash recovery; fix `websocket.ts` heartbeat interval leak. |
| **Tiling, Legend & Publishing** | `backend/core/processing/workflows/engine.py:tile()`, `backend/app/api/thematic_maps.py`, `backend/core/geoserver/manager.py` | **New** `backend/core/processing/workflows/ndsi_style.py` for extended `Legend` (`continuous`, `classified`, `snow_mask`, breaks, labels, NoData color/opacity) & deterministic `style_hash`; upgrade `engine.tile()` with bounds short-circuit, 2048-entry cache, `ETag`, and immutable `?v=` caching; optional non-blocking GeoServer publish. |
| **Shareable Live Map** | `backend/ai/models.py` (`ThematicMap`), `backend/app/api/thematic_maps.py`, `SharedThematicMapView.vue`, `App.vue` | **CRITICAL FIX**: strip `id` (`edit_id`) from `GET /shared/{share_id}`; persist `viewport`, `selected_date`, `visible_layers`; fix `App.vue:519` empty Tools rail on `/maps/:shareId`; decompose `NdsiMap.vue` into modular `ndsi/` child components. |

---

## 1. Conversational Workflow and Map Interaction

### 1.1 Conversational Flow ("Create an NDSI map")
1. **Intent Recognition (`backend/ai/services/map_intent.py`)**:
   - Trigger on explicit and natural creation phrasings (`"Create an NDSI map"`, `"Calculate NDSI for Ladakh"`, `"Generate snow cover map for Jan 2026"`).
   - Reject informational/coding prompts (`"What is NDSI?"`, `"Write Python code to calculate NDSI"`), routing them to standard chat.
2. **Input Extraction & Ask-Only-What's-Missing (`chat_service.py` + `map_intent.py`)**:
   - Extract dates: ISO range (`2026-01-01 to 2026-01-31`), single date, `YYYY-MM`, `Month YYYY`, multi-month natural spans (`January 2026 to March 2026`), and relative phrases (`last 30 days`).
   - Extract or reuse AOI: (a) `active_aoi` passed from `harvestStore.currentAoiGeometry` when user has an active workspace AOI, or (b) named saved AOI / bundled `"Ladakh"` match in prompt.
   - Persist `ThematicMap` with all extracted/reused inputs pre-populated, return `missing_inputs` (`[]`, `["aoi"]`, `["date_range"]`, or `["aoi", "date_range"]`), and reply asking **only** for what is missing.
   - **Follow-up slot-filling**: When `active_map_id` is in `DRAFT` and the user sends a follow-up message containing dates (e.g., `"2026-01-01 to 2026-01-31"`) or naming a saved AOI (e.g., `"Use Ladakh AOI"`), update `ThematicMap` directly via selection validation and reply with updated status instead of sending to a generic LLM.
3. **Layout**:
   - **Left pane (`AskView.vue` ATLAS Spatial Dock, default 54% width, resizable 35–72%)**: Interactive OpenLayers map (`NdsiMap.vue`) with AOI tools, footprints, thematic NDSI layer, legend card, and date selector.
   - **Right pane (`AskView.vue` Chat Workspace)**: Conversation turns + embedded live **`NdsiJobProgressCard.vue`** showing the 5 observable job stages, progress bar, cancel/retry controls, and quick share-link button.

### 1.2 AOI Capture, Immediate Display, Editing & Validation
- **Four AOI input methods**:
  1. **Draw Polygon / Rectangle** on the left map (OpenLayers `Draw` interaction).
  2. **Upload GeoJSON** (`.geojson`, `.json` — `Polygon`, `MultiPolygon`, `Feature`, or `FeatureCollection`).
  3. **Upload Zipped Shapefile** (`.zip`) or multi-file `.shp` + `.shx` + `.dbf` + `.prj` (+ optional `.cpg`), fixing `api/aoi.py:69` so `.shp` need not be the first alphabetically selected file.
  4. **Reuse Current Map AOI / Saved AOIs**: One-click **"Use current map AOI"** from `useHarvestStore().currentAoiGeometry` plus existing `/api/aoi/saved` dropdown and `Ladakh Sample`.
- **Immediate Display & Pre-Processing Edit**: Rendered instantly on the left map's vector layer, auto-fitted to extent, showing geodesic area (`km²`) and WGS84 bbox, with OpenLayers `Modify` interaction active while editable so vertices can be dragged before running (plus Redraw / Clear AOI).
- **Strict Validation Rules**:
  - **Empty / Invalid / Non-Polygon Geometry**: Reject empty coordinates, zero-area collapsed polygons, `Point`/`LineString` inputs, and non-polygonal artifacts after `make_valid()` (filtering `GeometryCollection` to polygonal parts; rejecting if remaining area == 0). Fix `AOIEngine.validate_and_analyze()` so it never returns `valid=True` with `bbox=[nan,...]`.
  - **Missing or Ambiguous CRS**:
    - Shapefiles: strictly require `.prj` with valid parseable CRS (reject missing `.prj` with `error_code: "MISSING_OR_AMBIGUOUS_CRS"`), reproject via `pyogrio`/`to_crs(4326)`, verify finite WGS84 bounds (`[-180,180] × [-90,90]`).
    - GeoJSON: inspect top-level, Feature-level, and Geometry-level `crs`; if declared and non-EPSG:4326, reproject via `crs_engine.transform_geometry()`; if undeclared and any coordinate falls outside `[-180,180] × [-90,90]` or is non-finite, reject with `error_code: "AMBIGUOUS_CRS"`.
  - **Invalid Date Ranges**: Require both `start_date` and `end_date` (valid ISO calendar dates) with `start_date <= end_date`; warn (non-blocking) if range predates Sentinel-2 launch (`2015-06-23`) or extends into the future.
- **Partial Input Correction Preserving Other Inputs**: `PUT /api/thematic-maps/edit/{key}/selection` checks `selection.model_fields_set` so updating only dates never clears `geometry`, and failing an AOI upload never clears previously saved dates (and vice versa).

---

## 2. Imagery Discovery and Scene Selection

### 2.1 Supported Product Justification
Full audit in [research.md §2](./research.md#2-supported-satellite-products-evaluation--first-product-justification).
- **Selected First Product**: **Sentinel-2 Level-2A Collection 1 (`sentinel-2-c1-l2a`, with local alias matching for `sentinel-2-l2a`)**.
  - **Repository Justification**: Open public access without credentials on AWS Earth Search (`sentinel-2-c1-l2a` COGs with `raster:bands` scale/offset metadata) and Planetary Computer (`sentinel-2-l2a` SAS COGs); 10 m Green (`B03`), 20 m SWIR1 (`B11`), and 20 m `SCL` quality classification; 5-day revisit ideal for mountain snow cover (`is_ladakh_priority=True` in `backend/core/satellites/catalog.py:155`); canonical band tokens (`green`, `swir16`, `scl`) already registered in `backend/core/satellites/bands.py:60,69,73`.
  - **Catalog fixes required**: Add `scl` `MissionBand` to `MASTER_MISSIONS[0]` (`catalog.py:160-176`) and map `scl` in `aws_earthsearch/provider.py` & `planetary_computer/provider.py`; add TTL expiry tracking to `PlanetaryComputerProvider._token_cache` (`planetary_computer/provider.py:14,24-37`).
  - **Why Landsat 8/9 C2 L2 and MODIS are deferred**: AWS Landsat C2 L2 COGs are requester-pays, USGS C2 L2 radiometric scaling & 16-bit `QA_PIXEL` decoding are not implemented, `MasterCatalog._by_collection["landsat-c2-l2"]` currently collides with `landsat-thermal-lst`, and MODIS (500 m) is both too coarse and blocked by a broken NASA CMR STAC endpoint.

### 2.2 Local-First Discovery, Coverage States & Scene Preview
New service `[PROPOSED] backend/core/processing/workflows/ndsi_discovery.py` exposed via `POST /api/thematic-maps/edit/{edit_id}/discover`:
1. **Local Check First**: Queries DB `Dataset` + `Asset` (where `Asset.local_path` exists on disk and `collection IN ('sentinel-2-c1-l2a', 'sentinel-2-l2a')` within AOI + dates) and verifies **band completeness** (`green`/`B03`, `swir16`/`B11`, `scl` — checking individual band assets or stacked GeoTIFF band descriptions/keys). Local RGB+NIR-only stacks (like existing `data/downloads/Ladakh_Cryo_S2/` scenes) are surfaced under `incomplete_local_scenes` with `missing_bands: ["swir16", "scl"]` so they are never misused.
2. **Remote STAC Check**: Queries AWS Earth Search `sentinel-2-c1-l2a` (with Planetary Computer `sentinel-2-l2a` fallback if AWS fails) using `search_pages()` (`backend/providers/base/stac_pages.py`) and filters by `eo:cloud_cover <= max_cloud_cover`. **Never** falls back to `DiscoveryManager`'s cross-mission spoofing or synthetic GeoTIFF generator.
3. **Four Explicit Coverage Classifications**:
   - `complete_local`: All selected dates/tiles covering the AOI have complete local `B03`, `B11`, `SCL` assets (acquisition stage skipped, 0 bytes downloaded).
   - `partial_local`: Some scenes/dates are locally complete; remaining scenes/tiles are downloadable from remote STAC.
   - `remote_downloadable`: No locally complete NDSI scenes match; downloadable remote scenes are available.
   - `no_matching_imagery`: Neither local nor remote scenes match AOI + date range + cloud filter.
4. **User-Facing Scene Preview (`NdsiSceneSelector.vue`)**: Displays acquisition dates, interactive scene footprint polygons on the left-hand map, cloud cover %, MGRS tile ID, local vs. downloadable badges, estimated download size, and optional scene selection checkboxes.
5. **Default Multi-Date vs. Explicit Compositing**:
   - **Default (`composite_mode = "daily"`)**: Dated scenes with a time selector on the map. Multiple MGRS granules on the same UTC date are mosaicked into one daily NDSI COG ordered by lowest scene `eo:cloud_cover` first (filling clear pixels).
   - **Optional Composites (`"monthly"` or `"composite"`)**: Explicitly labeled (e.g., `2026-01 (Monthly Median Composite · 6 scenes)` or `2026-01-01 → 2026-01-31 (Median Composite · 12 scenes)`), computed via **pixel-wise temporal median (`np.nanmedian`)** across all valid cloud-screened NDSI observations in the period, with exact contributing scene IDs, date range, and `"pixel_median"` recorded in GeoTIFF tags and `manifest.json`.

---

## 3. Scientific Processing

### 3.1 Mathematical Definition & Pipeline Trace
$$\text{NDSI} = \frac{\rho_{\text{Green}} - \rho_{\text{SWIR1}}}{\rho_{\text{Green}} + \rho_{\text{SWIR1}}} \in [-1, 1]$$

```text
Numeric Reflectance Entry -> Tile Display Trace:
1. Band Source: Local cache/catalog GeoTIFF (data/downloads/_ndsi_cache/... or Asset.local_path)
2. Alignment: rasterio.open() -> WarpedVRT onto metric local UTM 20 m grid (src_nodata -> NaN)
     - Green (B03, 10 m): Resampling.average (or bilinear across UTM zones)
     - SWIR1 (B11, 20 m): Resampling.bilinear (identity on native grid)
     - Quality (SCL, 20 m): Resampling.nearest (categorical integers preserved)
3. Radiometric Calibration: refl = DN * scale + offset
     - PB >= 04.00 (sentinel-2-c1-l2a): scale = 0.0001, offset = -0.1, src_nodata = 0
     - Pre-PB 04.00: scale = 0.0001, offset = 0.0, src_nodata = 0
     - Physical noise clamp: [-0.1, 0.0) -> 0.0; values < -0.1 or > 1.5 -> NaN
4. Masking:
     - AOI mask: rasterio.features.geometry_mask([aoi_in_working_crs], invert=True)
     - SCL mask (strict default): valid iff SCL in {4, 5, 6, 11}; masks {0, 1, 2, 3, 7, 8, 9, 10}
       (optional alpine_shadows policy also retains SCL 2 for shaded Himalayan glaciers)
     - Zero denominator: masked iff (Green + SWIR1) <= 0
5. Calculation: ndsi = np.clip((Green - SWIR1) / (Green + SWIR1), -1.0, 1.0) on valid mask; else np.nan
     - Valid 0.0 (Green == SWIR1 > 0) preserved as finite float32 0.0 (distinct from nodata=NaN)
6. Storage: Float32 COG (LAYOUT=COG, DEFLATE, 256x256 blocks, OVERVIEW_RESAMPLING=AVERAGE, nodata=NaN)
     at data/processed/workflows/<plan_key>/ndsi_<period_key>.tif + embedded GDAL tags + manifest.json
7. Display Tile: GET /api/thematic-maps/shared/{share_id}/tiles/{date_key}/{z}/{x}/{y}.png?v=<plan8>-<style_hash>
     -> engine.tile() warps COG to EPSG:3857 256x256 -> ndsi_style.colorize(values, legend) -> RGBA PNG
```

### 3.2 Sentinel-2 L2A Processing Specification

| Parameter | Specification |
|---|---|
| **Product / Collection** | Sentinel-2 L2A Collection 1 (`sentinel-2-c1-l2a`; local alias `sentinel-2-l2a`) |
| **Band Identifiers** | Green = `B03` (`green`, 560 nm, 10 m); SWIR1 = `B11` (`swir16`, 1610 nm, 20 m); QA = `SCL` (`scl`, 20 m) |
| **Scale & Offset** | Read from STAC `raster:bands[0]` or GeoTIFF GDAL `scales`/`offsets`; PB ≥ 04.00 default `scale=0.0001, offset=-0.1, nodata=0`; pre-PB 04.00 `scale=0.0001, offset=0.0, nodata=0`; Float32 pre-scaled local rasters `scale=1.0, offset=0.0, nodata=NaN` |
| **Negative BOA Handling** | Clamp valid PB 04.00+ dark-target noise `[-0.1, 0.0) → 0.0` (prevents dropping pure snow pixels where SWIR1 absorption yields DN < 1000); reject `< -0.1` or `> 1.5` as `NaN` |
| **SCL Quality Rules** | Keep: `4` (Vegetation), `5` (Not-vegetated/Bare), `6` (Water), `11` (Snow/Ice). Mask to `NaN`: `0` (NoData), `1` (Saturated/Defective), `2` (Dark/Topographic Shadow — optional keep in `alpine` policy), `3` (Cloud Shadow), `7` (Unclassified), `8` (Cloud Med), `9` (Cloud High), `10` (Thin Cirrus) |
| **Working CRS** | Local projected metric UTM zone from `CRSEngine.recommend(aoi)` (e.g., `EPSG:32643` for Leh/Ladakh; snaps directly to native granule UTM when all scenes share one zone) |
| **Output Resolution & Alignment** | **20 m** native SWIR1/SCL grid (aligned to 20 m pixel origin); capped at `4096 × 4096` pixels per period (coarsened in integer multiples of 20 m with explicit `resolution_m` disclosure for very large basins) |
| **Resampling** | `B03`: `average` (downsampling 10 m → 20 m) / `bilinear` (cross-zone warp); `B11`: `bilinear`; `SCL`: `nearest`; COG overviews: `average` |
| **Output Format & NoData** | Single-band `Float32` COG, `nodata = NaN`, values strictly in `[-1.0, 1.0]`, valid `0.0` preserved |

### 3.3 Continuous NDSI vs. Optional Threshold-Based Snow Classification
- **Single Numeric Source of Truth**: Only the continuous Float32 NDSI raster is computed and stored.
- **Explicit Visual Mode Distinction** (zero recomputation; clearly badged in map header & legend):
  1. **Continuous NDSI (`mode = "continuous"`, default)**: Smooth color interpolation across `[low, high]` (`-1.0` to `1.0`).
  2. **Classified NDSI (`mode = "classified"`)**: Discrete intervals defined by explicit `breaks` and `labels`.
  3. **Threshold Snow Classification (`mode = "snow_mask"`, optional)**: Binary classification over the continuous NDSI raster (`NDSI ≥ snow_threshold`, default `0.40` per standard Hall/Dozier snow-mapping threshold), explicitly labeled `"Threshold Snow Mask (NDSI ≥ 0.40)"` with Snow vs. Non-Snow vs. Masked/NoData swatches and snow-area coverage percentage (`snow_coverage_pct_04` / live threshold note).

### 3.4 Numerical Acceptance Examples (Deterministic Fixture Matrix)

| Test Case | PB 04.00 DN (`B03`, `B11`) | Calibrated Reflectance (`Green`, `SWIR1`) | `SCL` | Inside AOI? | Expected Output |
|---|---|---|---|---|---|
| **1. Snow / Ice (Required)** | `7000`, `3000` | `0.60`, `0.20` | `11` (Snow/Ice) | Yes | **`0.5000`** (`(0.60 - 0.20) / (0.60 + 0.20)`) |
| **2. Valid Zero (Required)** | `3500`, `3500` | `0.25`, `0.25` | `5` (Bare) | Yes | **`0.0000`** (finite `0.0`, NOT NoData) |
| **3. Cloud Masked (Required)** | `9000`, `6500` | `0.80`, `0.55` | `9` (Cloud High) | Yes | **`NaN`** (NoData) |
| **4. Cloud Shadow Masked** | `2200`, `1400` | `0.12`, `0.04` | `3` (Cloud Shadow) | Yes | **`NaN`** (NoData) |
| **5. Zero Denominator** | `1000`, `1000` | `0.00`, `0.00` | `6` (Water) | Yes | **`NaN`** (NoData, `denom == 0`) |
| **6. Source NoData** | `0`, `3000` | `NaN`, `0.20` | `5` (Bare) | Yes | **`NaN`** (NoData) |
| **7. Outside AOI** | `7000`, `3000` | `0.60`, `0.20` | `11` (Snow/Ice) | No | **`NaN`** (NoData) |
| **8. Pure Snow Dark SWIR1 Clamp** | `9000`, `950` | `0.80`, `-0.005 → 0.00` | `11` (Snow/Ice) | Yes | **`1.0000`** (preserved via clamp) |

---

## 4. Job Execution, Progress, and Recovery

### 4.1 Mapping to Existing `JobEngine` & Observable Stages
NDSI runs execute as `Job(type="raster_workflow")` + `ProcessingTask(task_type="ndsi")` via `job_engine.enqueue_workflow()` (`backend/core/jobs/engine.py:1551`) → `workflow_jobs.run(job_id, broadcast)` (`backend/core/processing/workflows/jobs.py:46`). Passing `broadcast` into `ndsi.execute()` streams structured `thematic_map_progress` events over `WS /api/ws` (`backend/app/api/ws.py`) to both `/ask` (`AskView.vue` right-hand progress card + `NdsiMap.vue`) and `/maps/:shareId` (`SharedThematicMapView.vue`), with 5 s fallback HTTP polling only if WS disconnects.

| Stage | Progress % | Creator Sees (`/ask`) | Shared Viewer Sees (`/maps/{share_id}`) | Shareable? |
|---|---|---|---|---|
| `draft` | `0%` | Editable AOI/dates, optional scene preview, default legend | Saved AOI (or "Waiting for AOI"), dates, `"Draft"` status, legend | Yes (stable URL) |
| `validating` (`QUEUED`/`RUNNING`) | `0–5%` | Stage badge `"Validating inputs…"`, Cancel button | AOI + `"Validating inputs…"` | Yes |
| `discovering` | `5–15%` | `"Checking local catalog & Sentinel-2 archive…"`, coverage summary once found | AOI + `"Discovering imagery…"` | Yes |
| `acquiring` | `15–45%` | Per-scene/file byte progress from `DownloadEngine` (skipped instantly if `complete_local`) | AOI + `"Acquiring Sentinel-2 bands (X/Y files)…"` | Yes |
| `processing` | `45–92%` | `"Calculating NDSI for <date> (i/N)"` + incremental date chips viewable as soon as written | AOI + live progress + newly completed dates appear live | Yes |
| `publishing` | `92–100%` | `"Writing provenance & publishing layers…"` | Live progress | Yes |
| `completed` | `100%` | Full NDSI thematic layer, date switcher, pixel inspect, GeoTIFF export, Legend Editor, `"Change AOI / Dates"` | Full read-only NDSI layer, date switcher, pixel inspect, GeoTIFF export, live legend | Yes |
| `failed` | `0%` (or last) | Failed stage + actionable reason (`NO_IMAGERY_FOUND` vs `ALL_PIXELS_MASKED` vs `PROVIDER_UNAVAILABLE`), Retry & Edit buttons | Saved AOI + clear failed stage & human-readable reason | Yes |
| `cancelled` | last | `"Cancelled"` badge + Resume/Edit inputs | Saved AOI + `"Cancelled"` status | Yes |

### 4.2 Resilience, Failure Disambiguation & Reuse
- **Partial Downloads**: Missing remote `B03`/`B11`/`SCL` files download via `DownloadEngine.download_file()` (`backend/core/download/engine.py`) with `.part` HTTP Range resumption, persisted `etag` / `If-Range` checks, size validation, and atomic rename into `data/downloads/_ndsi_cache/sentinel-2-c1-l2a/...` (explicitly disabling `SYNTHETIC_FALLBACK_HOSTS` for Sentinel-2).
- **Provider Failures & Retries**: Exponential backoff (408/429/5xx) on AWS Earth Search, automatic fallback to Planetary Computer (after fixing `_token_cache` 1 h TTL expiry), clear `error_code: "PROVIDER_UNAVAILABLE"` on total failure.
- **Duplicate Submissions**: Content-addressed `job_id = f"raster_{plan_key}"` (`data-model.md §3.2`) attaches concurrent or repeated identical submissions to the existing job/publication instead of duplicating disk files or compute.
- **Cancellation & Crash Recovery**:
  - `POST /api/thematic-maps/edit/{key}/cancel` cancels the `Job`, sets `ProcessingTask.status = "cancelled"`, stops processing cleanly before the next file/date, and broadcasts WS `thematic_map_progress`.
  - On server restart, `CrashRecoveryManager.recover_interrupted_jobs()` (`backend/core/recovery/manager.py`) resumes interrupted `ndsi` jobs; `ndsi.execute()` inspects `checkpoint["manifest"]["outputs"]` and skips already-validated `ndsi_<day>.tif` COGs on disk (resuming partial `.part` downloads via `DownloadEngine`) instead of restarting from 0%.
- **Page Refreshes**: `AskView.vue` persists `?conv=&map=` in route query and `ThematicMap` persists `selected_date`, `viewport`, `visible_layers`, and `job_id` in DB — reloading `/ask` or `/maps/{share_id}` restores the exact map, stage, progress, and active layer.
- **`NO_IMAGERY_FOUND` vs. `ALL_PIXELS_MASKED`**:
  - `NO_IMAGERY_FOUND`: raised during `discovering` when `local_scene_count + remote_scene_count == 0` (`discovery.total_scenes == 0`). Message advises widening date range or raising Max Cloud %.
  - `ALL_PIXELS_MASKED`: raised during `processing` when `discovery.total_scenes > 0` but `valid_pixel_count == 0` across all scenes after SCL cloud/shadow and NoData masking. Message explicitly reports how many scenes intersected and why 0 valid pixels remained (advising higher Max Cloud %, another date range, or `alpine` shadow mode).
- **Result Reuse Across Input Changes**: Detailed in [data-model.md §3.2](./data-model.md#32-deterministic-content-addressed-key--result-reuse-matrix) — legend edits reuse 100% of COGs & scenes; narrowing/widening dates or changing AOI reuses locally cached Sentinel-2 granules and matching unchanged date COGs.

---

## 5. Raster Output, Map Tiles, and Legend Editing

- **Numeric Raster Storage & Publishing**:
  - Authoritative Float32 COG written atomically to `data/processed/workflows/<plan_key>/ndsi_<period_key>.tif` with embedded GDAL provenance tags (`data-model.md §2.4`) and sibling `manifest.json`.
  - Registered in `datasets`, `assets` (`asset_type="local_processed"`), and `asset_lineage` (linking source scene assets → NDSI COG).
  - When `settings.geoserver_enabled` is true, optionally published asynchronously via `geoserver_manager.ingest()` without blocking NDSI completion (matching `JobEngine._publish_to_geoserver()`).
- **256×256 Map Tile Contract (`workflows/engine.py:tile()` + `[PROPOSED] ndsi_style.py`)**:
  - Served at `GET /api/thematic-maps/shared/{share_id}/tiles/{date_key}/{z}/{x}/{y}.png?v={plan8}-{style_hash}`.
  - Bounds short-circuit returns pre-encoded transparent 256×256 PNG when tile is outside raster extent (no disk open).
  - Applies persisted `Legend` styling (`continuous` linear/breakpoint interpolation, `classified` interval binning, or `snow_mask` binary threshold `>= snow_threshold`) and paints `NaN` pixels using `nodata_color` + `nodata_opacity` (default transparent).
- **Zero-Recompute Legend Editing & Cache Invalidation**:
  - `NdsiLegendEditor.vue` edits palette presets, 2–8 hex colors, `[low, high]` range, custom `breaks`, human `labels`, `mode` (`continuous` | `classified` | `snow_mask`), `snow_threshold`, and `nodata_color`/`nodata_opacity`/`nodata_label` (scoped to `"default"` or a specific date, with per-date reset).
  - `PUT /edit/{edit_id}/legend` updates `thematic_maps.legends` ONLY, recomputes deterministic `style_hash = sha256(canonical_legend)[:12]`, leaves `job_id` and on-disk COGs completely untouched, and broadcasts `thematic_map_legend_updated`.
  - Tile URL query `?v={plan8}-{style_hash}` immediately busts browser cache while allowing `Cache-Control: public, max-age=31536000, immutable` + `ETag` (`304`) for unchanged styles; server `_TILE_CACHE` (expanded from 256 → 2048 entries) keys by `(plan_key, filename, style_hash, z, x, y)`.
- **Persistent Metadata HUD**: Always shows Acquisition Date/Period, Product (`Sentinel-2 L2A C1`), Processing Resolution (`20 m`), Working CRS (`EPSG:32643`), Contributing Scene count/origin (`Local`/`Remote`), Valid Coverage %, and NDSI Min/Max/Mean (+ Snow % in `snow_mask` mode).

---

## 6. Shareable Maps Throughout the Workflow

- **Single Stable URL Across All Stages**: `${origin}/maps/${share_id}` resolves via `GET /api/thematic-maps/shared/{share_id}` from AOI selection (and draft open — see Conflict C-2) through running, completed, and failed states.
  - While running → shows saved AOI, date range, and live stage/progress bar via `WS /api/ws`.
  - When completed → automatically transitions on the **same link** to show the published NDSI thematic layer, date switcher, pixel inspector, GeoTIFF download, and active legend.
  - When failed → displays saved AOI plus failed stage and actionable reason (`NO_IMAGERY_FOUND`, `ALL_PIXELS_MASKED`, etc.).
- **Persisted Map State**: `geometry` (AOI), `start_date`, `end_date`, `max_cloud_cover`, `composite_mode`, `scl_policy`, `selected_scene_ids`, `selected_date`, `viewport` (`center`, `zoom`, `extent`), `visible_layers` (`basemap`, `aoi`, `ndsi`, `ndsi_opacity`, `footprints`), `legends`, and `job_id`.
- **Live Style Edit Propagation & Communication**: Subsequent creator legend edits **do appear on the existing share link** (live via `thematic_map_legend_updated` WS event and on reload). Explicitly communicated in both the creator's share bar (`"Live link — updates automatically as processing completes or legend styles change"`) and the recipient header (`"Read-only live view"`).
- **Access Model (View vs. Edit Separation)**:
  - Reuses GeoHarvest's single-workspace capability-token access model (no user-account barrier).
  - Creator holds 32-hex `edit_id` (`ThematicMap.id`) for `/api/thematic-maps/edit/{edit_id}/*`.
  - Recipients receive ONLY 32-hex `share_id` (`ThematicMap.share_id`) for read-only `/api/thematic-maps/shared/{share_id}*`.
  - **CRITICAL Security Fix**: `GET /api/thematic-maps/shared/{share_id}` MUST omit `"id"` (`edit_id`) and include `"access": "read_only"`; `/edit/{share_id}/*` always returns `404`. `SharedThematicMapView.vue` hides all mutation controls and fixes `App.vue:519` so no empty Tools rail renders.

---

## 7. Backend & Frontend Contracts

Detailed endpoint definitions, main-flow JSON payloads, failure payloads (`422`, `409`, `404`, `502`, `NO_IMAGERY_FOUND`, `ALL_PIXELS_MASKED`), 256×256 tile headers, and WebSocket schemas are specified in:
- **[contracts/api-contracts.md](./contracts/api-contracts.md)**
- **[contracts/frontend-contracts.md](./contracts/frontend-contracts.md)**
- **[data-model.md](./data-model.md)**

---

## 8. Proposed Architecture & Repository Change List

### 8.1 Proposed Architecture

```text
+---------------------------------------------------------------------------------------------------+
|                               GeoHarvest Vue 3 + OpenLayers SPA                                   |
|  +-----------------------------------------+    +----------------------------------------------+  |
|  | Left Dock: NdsiMap.vue (or /maps/:id)   |    | Right Pane: AskView.vue                      |  |
|  | - OL Map (Draw/Modify/AOI/Footprints)   |    | - Conversational Chat ("Create an NDSI map") |  |
|  | - 256x256 XYZ NDSI Tile Layer (?v=hash) |    | - [NEW] NdsiJobProgressCard.vue (5 stages)   |  |
|  | - [NEW] NdsiSceneSelector.vue           |    | - Slot-filling & active AOI from harvestStore|  |
|  | - [NEW] NdsiLegendEditor.vue            |    +---------------------+------------------------+  |
|  +--------------------+--------------------+                          |                           |
|                       | [NEW] thematicMapsApi.ts + wsService (/api/ws)|                           |
+-----------------------+-----------------------------------------------+---------------------------+
                        | HTTP REST / SSE / WebSocket
+-----------------------v-----------------------------------------------v---------------------------+
|                                     FastAPI Backend Core                                          |
|  ai/api/chat.py -> chat_service.py + map_intent.py   app/api/aoi.py -> aoi/engine.py + shapefile  |
|  app/api/thematic_maps.py (edit + read-only shared)  app/api/ws.py  <- job_engine broadcasts      |
|                       |                                                                           |
|                       v                                                                           |
|  +---------------------------------------------------------------------------------------------+  |
|  | NDSI Workflow Pipeline (backend/core/processing/workflows/)                                 |  |
|  | 1. [NEW] ndsi_discovery.py : Local DB/Catalog check first -> AWS Earth Search / PC fallback |  |
|  | 2. DownloadEngine          : Resumable .part acquisition -> data/downloads/_ndsi_cache/     |  |
|  | 3. ndsi.py + jobs.py       : UTM 20 m grid, PB04 scale/clamp, SCL mask, NDSI Float32 COG    |  |
|  | 4. [NEW] ndsi_style.py     : Continuous / Classified / Snow Mask + NoData -> engine.tile()  |  |
|  +---------------------------------------------------------------------------------------------+  |
|          |                               |                                   |                    |
|          v                               v                                   v                    |
|  PostgreSQL/PostGIS (or SQLite)    Host Filesystem                    Optional GeoServer          |
|  thematic_maps, jobs, datasets,    data/downloads/_ndsi_cache/        geoserver_manager.ingest()  |
|  processing_tasks, assets, lineage data/processed/workflows/<key>/                                |
+---------------------------------------------------------------------------------------------------+
```

### 8.2 Project Structure & Complete Repository Change List

```text
specs/001-ndsi-map-workflow/
├── plan.md                          # This implementation plan
├── research.md                      # Phase 0 codebase audit & scientific decisions
├── data-model.md                    # Entities, schemas, state machine, reuse matrix
├── quickstart.md                    # Offline fixture, live provider & Ladakh acceptance guide
└── contracts/
    ├── api-contracts.md             # REST, SSE, WS, Tile & error payload contracts
    └── frontend-contracts.md        # Component, store & interaction contracts

backend/
├── ai/
│   ├── models.py                    # [MODIFY] Add viewport/selected_date/visible_layers/selected_scene_ids/scl_policy/timestamps on ThematicMap; active_aoi/active_map_id on ChatRequest
│   └── services/
│       ├── map_intent.py            # [MODIFY] Enhanced date & named-AOI extraction; ask-only-missing reply; follow-up slot-filling detector
│       └── chat_service.py          # [MODIFY] Accept active_aoi/active_map_id; prefill ThematicMap; handle follow-up slot-filling turns
├── app/
│   ├── dependencies/
│   │   └── database.py              # [MODIFY] Extend ensure_thematic_map_schema() with new nullable/defaulted ThematicMap columns
│   └── api/
│       ├── aoi.py                   # [MODIFY] Fix multi-file .shp ordering; enforce 32 MB streaming cap; sanitize aoi_id path traversal
│       └── thematic_maps.py         # [MODIFY] Strip edit `id` from /shared/*; partial-safe PUT /selection; add /discover, /cancel, PATCH /view-state; rich Legend + style_hash + ETag/immutable tiles; expose job_id & provenance
├── core/
│   ├── aoi/
│   │   ├── engine.py                # [MODIFY] Reject empty/zero-area/non-polygon/unbounded no-CRS GeoJSON; inspect Feature/Geometry CRS
│   │   └── shapefile.py             # [MODIFY] Streaming byte-capped zip read; post-reprojection bounds & polygon area check
│   ├── catalog/
│   │   └── engine.py                # [MODIFY] Populate acquisition_date/cloud_cover/radiometry on Dataset; add local Sentinel-2 query helper
│   ├── jobs/
│   │   └── engine.py                # [MODIFY] Update ProcessingTask.status="cancelled" on cancel_job() for WORKFLOW_JOB
│   ├── satellites/
│   │   └── catalog.py               # [MODIFY] Add `scl` MissionBand to sentinel-2; fix _by_collection collision for landsat-c2-l2/cop-dem
│   └── processing/
│       └── workflows/
│           ├── engine.py            # [MODIFY] Bounds short-circuit in _render_tile; expand _TILE_CACHE to 2048; delegate colorization to ndsi_style
│           ├── jobs.py              # [MODIFY] Pass WS broadcast callback into ndsi.execute()
│           ├── ndsi.py              # [MODIFY] UTM 20 m grid, PB04 scale/offset/clamp, resampling per band, pixel-wise median composites, GDAL provenance tags, manifest.json, Asset/Lineage registration, checkpoint resume, NO_IMAGERY_FOUND vs ALL_PIXELS_MASKED
│           ├── ndsi_discovery.py    # [PROPOSED] Local-first band-completeness inspection, 4-state coverage classification, remote STAC discovery & resumable local band caching
│           └── ndsi_style.py        # [PROPOSED] Extended Legend validation, style_hash, continuous/classified/snow_mask/NoData RGBA tile renderer
└── providers/
    ├── aws_earthsearch/provider.py  # [MODIFY] Map `scl` band & preserve `raster:bands` scale/offset/nodata metadata
    └── planetary_computer/provider.py # [MODIFY] Add TTL expiry to `_token_cache`; map `scl` & `raster:bands` metadata

frontend/src/
├── App.vue                          # [MODIFY] Exclude 'shared-thematic-map' from showToolRail (removes empty 60 px Tools sidebar)
├── types/index.ts                   # [MODIFY] Add shared TypeScript interfaces for ThematicMap, Legend, Discovery, Progress, ViewState
├── services/
│   ├── websocket.ts                 # [MODIFY] Clear heartbeat interval in onclose to fix timer leak
│   └── thematicMapsApi.ts           # [PROPOSED] Typed REST/SSE client for /api/thematic-maps/* & /api/ai/*
├── views/
│   ├── AskView.vue                  # [MODIFY] Send active workspace AOI & active_map_id; persist ?conv=&map= in URL; render NdsiJobProgressCard in right chat pane
│   └── SharedThematicMapView.vue    # [MODIFY] Live-update banner copy & graceful 404 map-not-found UX
└── components/
    ├── NdsiMap.vue                  # [MODIFY] Integrate harvestStore active AOI, OL Modify vertex editing, WS progress/legend sync, debounced view-state persistence, metadata HUD; delegate subpanels to ndsi/*
    └── ndsi/
        ├── NdsiSceneSelector.vue    # [PROPOSED] Coverage status badge, footprints toggle, acquisition dates & cloud cover table
        ├── NdsiLegendEditor.vue     # [PROPOSED] Palette, min/max, class breaks, labels, NoData styling, continuous vs snow-mask toggle
        └── NdsiJobProgressCard.vue  # [PROPOSED] Right-pane 5-stage progress stepper, Cancel/Retry & Share Link actions

tests/
├── test_thematic_ndsi.py            # [MODIFY] Expand deterministic offline fixture tests (numerical 0.50/0.00/masked, local reuse, AOI/CRS validation, refresh/recovery, legend immutability, share-link isolation) + opt-in @pytest.mark.live_provider tests
└── fixtures/
    └── ndsi_fixture.py              # [PROPOSED] Deterministic synthetic Sentinel-2 L2A PB 04.00 Ladakh GeoTIFF generator (B03, B11, SCL)
```

**Structure Decision**: Retain GeoHarvest's existing `backend/` + `frontend/` monorepo layout, placing new NDSI backend services alongside existing raster workflow modules in `backend/core/processing/workflows/` and decomposing `NdsiMap.vue` into focused subcomponents under `frontend/src/components/ndsi/`.

---

## 9. Delivery Sequence & Milestones

| Milestone | Scope & Goal | Dependencies | Affected Files | Observable Completion Criteria |
|---|---|---|---|---|
| **M1 — Scientific Vertical Slice (Local Fixture → Numeric NDSI COG → 256×256 Map Tiles)** | One supported product (`sentinel-2-c1-l2a`), one Ladakh AOI, one local fixture scene (`B03`, `B11`, `SCL`), UTM 20 m grid, PB 04.00 scale/offset/clamp, SCL masking, Float32 COG + GDAL provenance + `manifest.json`, 256×256 tile + point inspect. | None | `ndsi.py`, `ndsi_style.py` [NEW], `engine.py`, `thematic_maps.py`, `tests/fixtures/ndsi_fixture.py` [NEW], `test_thematic_ndsi.py` | Offline pytest passes all 8 numerical acceptance cases (`0.60/0.20 → 0.5000`, `0.25/0.25 → 0.0000`, cloud/shadow/zero-denom/NoData/outside → `NaN`, pure-snow dark SWIR1 → `1.0000`); GeoTIFF has `LAYOUT=COG`, `nodata=NaN`, UTM CRS, provenance tags; 256×256 tile & `/point` match COG. |
| **M2 — Hardened AOI Ingestion, Validation & Conversational Left-Map / Right-Chat Workflow** | Harden `AOIEngine` & `shapefile.py` (empty/CRS/sidecars/path traversal); add OL `Modify` vertex editing & `harvestStore` active AOI reuse; upgrade `map_intent.py`/`chat_service.py` to ask only for missing inputs + slot-filling; partial-safe `PUT /selection`; add `thematicMapsApi.ts` & right-pane `NdsiJobProgressCard.vue`. | M1 | `aoi/engine.py`, `aoi/shapefile.py`, `api/aoi.py`, `ai/models.py`, `map_intent.py`, `chat_service.py`, `thematic_maps.py`, `AskView.vue`, `NdsiMap.vue`, `thematicMapsApi.ts` [NEW], `NdsiJobProgressCard.vue` [NEW], `types/index.ts` | `"Create an NDSI map"` opens left map & asks only for missing inputs; existing `harvestStore` AOI is reusable in 1 click; drawn polygon vertices are editable before run; GeoJSON + zipped & unordered multi-file shapefiles validate cleanly; missing `.prj`, unprojected GeoJSON, empty polygon, and inverted dates return 422 while preserving other inputs. |
| **M3 — Local-First Discovery, Scene Preview & Resumable Provider Acquisition** | Implement `ndsi_discovery.py` checking local DB/disk assets for complete `B03`+`B11`+`SCL` before querying AWS Earth Search / Planetary Computer (with SAS TTL fix); add `POST /discover` + `NdsiSceneSelector.vue` footprints/dates/quality UI; cache remote bands via resumable `DownloadEngine` (no synthetic fallback); disambiguate `NO_IMAGERY_FOUND` vs `ALL_PIXELS_MASKED`. | M1, M2 | `ndsi_discovery.py` [NEW], `catalog/engine.py`, `satellites/catalog.py`, `aws_earthsearch/provider.py`, `planetary_computer/provider.py`, `thematic_maps.py`, `NdsiSceneSelector.vue` [NEW], `NdsiMap.vue` | Complete local fixture classifies as `complete_local` and runs with 0 remote HTTP calls; RGB-only local stacks report missing `swir16`/`scl`; footprints & cloud % display on map; zero-scene vs 100%-masked-scene errors produce distinct `error_code`s and messages. |
| **M4 — Multi-Date Selection, Median Compositing, Live WS Progress & Recovery** | Default dated scenes (`daily`) with time selector; true pixel-wise `nanmedian` for optional `monthly`/`composite` with provenance labeling; pass WS `broadcast` through `jobs.py` → `ndsi.execute()`; add `/cancel`, content-addressed dedup, checkpoint resume on restart, `websocket.ts` timer fix, and `?conv=&map=` refresh restoration. | M1, M3 | `workflows/jobs.py`, `ndsi.py`, `jobs/engine.py`, `thematic_maps.py`, `websocket.ts`, `AskView.vue`, `NdsiMap.vue`, `NdsiJobProgressCard.vue` | Multi-date runs stream 5-stage progress live to right chat pane & left map over `/api/ws`; duplicate submission reuses existing job; cancel cleanly sets `ProcessingTask.status="cancelled"`; simulated crash resumes skipping completed dates; browser refresh restores conversation, map, and live/completed state. |
| **M5 — Rich Editable Legends, Threshold Snow Classification & Cache-Busted Tiling** | Extend `Legend` schema & `ndsi_style.py` for continuous, classified (breaks + labels), optional `snow_mask` (`NDSI ≥ 0.40`), and NoData color/opacity; build `NdsiLegendEditor.vue`; wire `style_hash`, `ETag`, `Cache-Control: immutable`, 2048-entry cache & bounds short-circuit; display full metadata HUD. | M1, M4 | `ndsi_style.py`, `engine.py`, `thematic_maps.py`, `NdsiLegendEditor.vue` [NEW], `NdsiMap.vue` | Editing palette, range, class breaks, labels, snow threshold, or NoData style updates map & legend in `< 2 s` without altering numeric COG SHA-256; per-date legends override & reset cleanly; HUD shows acquisition date, product, 20 m resolution, CRS, and coverage stats. |
| **M6 — Any-Stage Read-Only Live Share Links, Security Hardening & E2E Acceptance Suite** | Strip `id` (`edit_id`) from `/shared/{share_id}`; persist `viewport`, `selected_date`, `visible_layers` via `PATCH /view-state`; add live-update banners & 404 UX; remove empty Tools rail on `/maps/:shareId` in `App.vue`; finalize offline Ladakh E2E + tagged live-provider test suites. | M2–M5 | `ai/models.py`, `database.py`, `thematic_maps.py`, `SharedThematicMapView.vue`, `App.vue`, `NdsiMap.vue`, `test_thematic_ndsi.py` | Link copied during draft/AOI or active processing opens read-only without edit key, tracks live progress, reveals completed NDSI layer on same URL, and reflects subsequent legend edits; `/edit/{share_id}/*` returns `404`; all offline & `vue-tsc`/build checks pass cleanly. |

---

## 10. Acceptance Criteria

1. **Conversational & Spatial UX**: Typing `"Create an NDSI map"` opens the left-hand map workspace and right-hand chat/progress panel, extracts any dates/active AOI already provided, asks only for missing inputs, and allows drawing (plus vertex editing before run), uploading GeoJSON, uploading a zipped or multi-file shapefile, or reusing the active workspace AOI. Correcting one invalid input preserves the other valid inputs.
2. **Imagery Discovery & Local Reuse**: Local Sentinel-2 scenes with verified `B03`, `B11`, and `SCL` bands are reused with zero remote downloads (`complete_local`), incomplete local stacks are flagged honestly, footprints/dates/cloud % are shown before running, dated scenes (`daily`) with a time selector are the default, and optional composites compute a documented pixel-wise median.
3. **Scientific Accuracy**: On the deterministic Ladakh fixture, `(0.60, 0.20, SCL=11) → 0.5000`, `(0.25, 0.25, SCL=5) → 0.0000`, `(0.80, -0.005 clamped, SCL=11) → 1.0000`, and cloud (`SCL=9`), shadow (`SCL=3`), zero-denominator, source NoData, and outside-AOI pixels all yield `NaN` (`nodata=NaN`). Continuous NDSI and optional threshold snow classification (`NDSI ≥ 0.40`) are clearly distinguished.
4. **Job Resilience & Recovery**: Five observable stages stream over WebSocket to the right-hand chat pane and left map; `NO_IMAGERY_FOUND` and `ALL_PIXELS_MASKED` produce distinct error codes/messages; duplicate submissions deduplicate; page refresh restores conversation/job/map state; mid-run restart resumes from completed date checkpoints.
5. **Raster Storage, Tiles & Legend Editing**: Numeric Float32 NDSI COGs persist with embedded GDAL provenance tags and `manifest.json`; editing palette, bounds, class breaks, labels, snow threshold, or NoData appearance updates 256×256 tiles and legend in `< 2 s` while keeping the on-disk numeric COG checksum unchanged.
6. **Any-Stage Read-Only Live Sharing**: A single stable `/maps/{share_id}` URL works from AOI selection (and draft) through running, completed, and failed states, reflects subsequent legend edits with clear live-link messaging, and strictly enforces read-only isolation (no `edit_id` leaked).
7. **End-to-End Ladakh Verification**: All steps in [quickstart.md §2 & §4](./quickstart.md) pass deterministically offline (and live provider checks pass when invoked with `-m live_provider`).

---

## 11. Conflicts, Decisions Needing Your Input & Explicit Assumptions

### Decisions Flagged for User Confirmation (Conflicts Between Plan Request, `spec.md`, & Existing Repo)

| # | Decision / Conflict | Recommended Default in This Plan | Question for You |
|---|---|---|---|
| **D-1 (C-1)** | **Shapefile missing `.prj`** (`spec.md` Assumptions L151 allows bounded WGS84 fallback vs. prompt §1 & `shapefile.py:28` strict CRS validation) | **Strict rejection** of shapefiles without `.prj` (`MISSING_OR_AMBIGUOUS_CRS`) and out-of-range GeoJSON without `crs`. | Should we keep strict `.prj` rejection and update `spec.md` Assumption L151? |
| **D-2 (C-2)** | **Earliest Share Link Stage** (`spec.md` FR-018 allows draft before AOI vs. prompt §6 "from AOI selection onward") | **Enable from draft open** (superset of AOI-onward; shows `"Waiting for AOI"` until AOI is saved). | Keep draft-stage sharing enabled, or disable the Share button until an AOI is set? |
| **D-3 (C-3/C-4)** | **Spec Sync for Extended Capabilities** (pre-run scene discovery preview, class breaks/labels/NoData styling, optional threshold snow classification) | Included in this plan as backwards-compatible extensions over `spec.md`. | Should we back-port these additions into `spec.md` before `/speckit-tasks`? |
| **D-4 (C-5)** | **Left vs. Right Progress Display on `/ask`** (prompt §1 places job progress on the right with chat vs. existing `NdsiMap.vue` bottom drawer) | Show rich 5-stage **`NdsiJobProgressCard.vue` in the right chat pane** and keep only a compact status pill/period selector on the left map (retaining full status in standalone `/maps/:shareId`). | Confirm this split between right-pane progress and left-pane map controls. |
| **D-5 (C-6)** | **Working CRS for Numeric NDSI COGs** (local metric UTM 20 m vs. GeoHarvest's existing `STRICT_OUTPUT_CRS = "EPSG:4326"` download policy) | Compute and store numeric NDSI COGs in **local projected UTM at 20 m** (snapped to Sentinel-2 native grid), while keeping AOIs in `EPSG:4326` and map tiles in `EPSG:3857`. | Confirm local UTM 20 m exception for NDSI workflow COGs (or prefer `EPSG:4326`)? |
| **D-6 (C-7)** | **SCL Class 2 (Topographic Cast Shadows) Default** (mountainous Ladakh valleys have deep terrain shadows) | Mask SCL `2` by default (`strict` policy: keep `[4,5,6,11]`) with an optional `alpine` toggle to retain SCL `2`. | Confirm `strict` default vs. retaining SCL `2` by default for Ladakh? |

### Explicit Assumptions
1. **No Multi-User Authentication Layer**: GeoHarvest operates as a single-workspace local/team application without user login; view vs. edit permission on shared maps is enforced by unguessable 32-hex capability tokens (`share_id` vs. `edit_id`), with `edit_id` strictly omitted from all `/shared/*` endpoints.
2. **Existing Multi-Index Backward Compatibility**: Although this plan is strictly scoped to NDSI, existing routes and tests for other indices (`ndvi`, `ndwi`, `nbr`, `ndbi`, `ndmi`, `evi`) in `thematic_maps.py` and `ndsi.py` remain operational without breaking changes.
3. **GeoServer Is Optional**: Local deployments often run with `GEOSERVER_ENABLED=false`; primary NDSI map display uses the built-in FastAPI/Rasterio 256×256 tile server (`workflows/engine.py`), with GeoServer publication running asynchronously only when enabled.
4. **Disk Budget for Local Band Cache**: Only the 3 bands required for NDSI (`B03`, `B11`, `SCL`) are cached locally under `data/downloads/_ndsi_cache/` (roughly 50–150 MB per Sentinel-2 granule, far smaller than full 13-band `.SAFE` archives), enabling local reuse across AOI/date reruns.
5. **Database Compatibility**: All schema additions on `thematic_maps` remain idempotent across both PostgreSQL 16/PostGIS and SQLite WAL via `ensure_thematic_map_schema()` in `backend/app/dependencies/database.py`.

---

## Complexity Tracking

*No Constitution Check violations requiring justification. Every new file decomposes an existing monolithic component (`NdsiMap.vue`, 1,370 lines) or isolates cohesive domain logic (`ndsi_discovery.py`, `ndsi_style.py`) rather than introducing unnecessary abstraction layers.*
