# Data Model & Persistence Design: NDSI Thematic Map Workflow

**Feature**: `001-ndsi-map-workflow`  
**Date**: 2026-12-11  
**Spec**: [spec.md](./spec.md) | **Research**: [research.md](./research.md)

---

## 1. Entity Ownership & Persistence Matrix

| Domain Artifact | Primary Owner (Backend / Frontend) | Persistent Store | Existing Table / Path | Proposed Extension / Gap |
|---|---|---|---|---|
| **Area of Interest (AOI)** | `backend/core/aoi/engine.py`, `shapefile.py`, `backend/app/api/aoi.py` | DB (`thematic_maps.geometry` as `EPSG:4326` GeoJSON Polygon/MultiPolygon) + optional flat file `data/aois/aoi_<hex>.geojson` + frontend `useHarvestStore` (`localStorage['geoharvest_active_aoi']`) | `thematic_maps.geometry`; `data/aois/*.geojson` | Harden geometry/CRS validation (reject empty/zero-area/non-polygon/out-of-bounds unprojected GeoJSON, strict `.prj`); sync `NdsiMap` ↔ `harvestStore`; sanitize `aoi_id` path traversal. |
| **Source Scenes & Local Band Cache** | `backend/core/catalog/engine.py`, `backend/core/download/engine.py`, `[PROPOSED] backend/core/processing/workflows/ndsi_discovery.py` | DB `datasets` + `assets` (`local_path`, `band`, `checksum`, `size`, `status`) + local STAC `data/catalog/` + cached GeoTIFF bands under `data/downloads/_ndsi_cache/sentinel-2-c1-l2a/<YYYY>/<MM>/<scene_id>/<band>.tif` | `datasets`, `assets`, `downloads`; `data/downloads/`, `data/catalog/` | Add local-first band-completeness query (`green`/`B03`, `swir16`/`B11`, `scl`); preserve `scale`/`offset`/`nodata` metadata on `Dataset.dataset_metadata["band_radiometry"]` & downloaded GeoTIFF tags; populate `acquisition_date`/`cloud_cover` in `CatalogEngine`. |
| **Processing Job & Observable Stages** | `backend/core/jobs/engine.py`, `backend/core/processing/workflows/jobs.py`, `backend/core/recovery/manager.py` | DB `jobs` (`type="raster_workflow"`) + `processing_tasks` (`parameters`, `checkpoint`, `input_assets`, `output_assets`, `attempt_count`, `error`) | `jobs`, `processing_tasks` | Content-addressed `plan_key` deduplication (`raster_<sha256[:32]>`); persist `checkpoint.stage`, `checkpoint.error_code`, `checkpoint.discovery`, `checkpoint.acquisition`, `checkpoint.manifest`; resume completed dates on crash recovery; update `ProcessingTask.status="cancelled"` on cancel. |
| **Numeric NDSI Result (COG + Provenance)** | `backend/core/processing/workflows/ndsi.py`, `backend/core/processing/workflows/engine.py` | Filesystem `data/processed/workflows/<plan_key>/ndsi_<period_key>.tif` (Float32 COG, `nodata=NaN`, metric local UTM 20 m) + `data/processed/workflows/<plan_key>/manifest.json` + DB `datasets`/`assets`/`asset_lineage` (+ optional `geoserver_layers`) | `data/processed/workflows/<key>/`; `datasets`, `assets`, `asset_lineage`, `geoserver_layers` | Write GDAL provenance tags into GeoTIFF header; write atomic `manifest.json` to disk; register derived `Asset` + `AssetLineage` rows linking source scene assets → NDSI COG; optional non-blocking GeoServer publish. |
| **Layer Style / Thematic Legend** | `backend/app/api/thematic_maps.py`, `[PROPOSED] frontend/src/components/ndsi/NdsiLegendEditor.vue` | DB `thematic_maps.legends` (JSON keyed by `"default"` and `<period_key>`) + deterministic `style_hash` per entry | `thematic_maps.legends` | Extend `Legend` schema with `mode` (`continuous` \| `classified` \| `snow_mask`), `breaks`, `labels`, `snow_threshold`, `nodata_color`, `nodata_opacity`, `nodata_label`. Zero recomputation on edit. |
| **Shared Map & View State** | `backend/ai/models.py` (`ThematicMap`), `backend/app/api/thematic_maps.py`, `frontend/src/views/SharedThematicMapView.vue` | DB `thematic_maps` (`share_id` opaque 32-hex capability token) linked 1:1 to `ai_messages.id` | `thematic_maps`, `ai_messages`, `ai_conversations` | Add persisted `viewport`, `selected_date`, `visible_layers`, `selected_scene_ids`, `scl_policy`, `created_at`, `updated_at`; **strip `id` (`edit_id`) from `/shared/{share_id}` response** (`access="read_only"`). |

---

## 2. Database Entity Schemas & Additive Migrations

Schema evolution follows GeoHarvest's existing idempotent helper pattern in `backend/app/dependencies/database.py:ensure_thematic_map_schema(engine)` (compatible with both PostgreSQL 16 + PostGIS and SQLite WAL).

### 2.1 `ThematicMap` (`thematic_maps` in `backend/ai/models.py`)

| Column | Type | Nullable | Default | Status | Description |
|---|---|---|---|---|---|
| `id` | `String(32)` | No (PK) | `uuid4().hex` | Existing | Creator write/edit capability key (NEVER returned by `/shared/*`). |
| `share_id` | `String(32)` | No (Unique, Indexed) | `uuid4().hex` | Existing | Read-only live share capability key for `/maps/{share_id}`. |
| `message_id` | `Integer` | Yes (Unique FK → `ai_messages.id` `SET NULL`) | `None` | Existing | Links conversational map creation turn to this map session. |
| `index_type` | `String(32)` | No | `"ndsi"` | Existing | Spectral index identifier (`"ndsi"` for this feature). |
| `geometry` | `JSON` | Yes | `None` | Existing | Validated `EPSG:4326` GeoJSON `Polygon` or `MultiPolygon`. |
| `start_date` | `String(10)` | Yes | `None` | Existing | Inclusive ISO start date `YYYY-MM-DD`. |
| `end_date` | `String(10)` | Yes | `None` | Existing | Inclusive ISO end date `YYYY-MM-DD`. |
| `max_cloud_cover` | `Float` | No | `80.0` | Existing | Scene-level maximum cloud cover filter (`0.0–100.0`). |
| `composite_mode` | `String(16)` | No | `"daily"` | Existing | `"daily"` (default dated scenes) \| `"monthly"` \| `"composite"`. |
| `legends` | `JSON` | No | `{"default": ...}` | Existing (extended JSON) | Map of `"default"` and optional `<period_key>` → `Legend` object. |
| `job_id` | `String` | Yes (FK → `jobs.id` `SET NULL`) | `None` | Existing | Active or latest `raster_workflow` `Job` ID. |
| `selected_scene_ids` | `JSON` | Yes | `None` | **[PROPOSED]** | Optional explicit list of user-selected scene IDs from discovery preview (`None` = auto-select all matching scenes within budget). |
| `scl_policy` | `String(16)` | No | `"strict"` | **[PROPOSED]** | `"strict"` (keep SCL `[4,5,6,11]`) \| `"alpine"` (also keep SCL `2` dark/topographic shadow). |
| `selected_date` | `String(10)` | Yes | `None` | **[PROPOSED]** | Currently active acquisition/period key persisted for refresh & shared link fidelity. |
| `viewport` | `JSON` | Yes | `None` | **[PROPOSED]** | Persisted map view: `{"center": [lon, lat], "zoom": float, "extent": [w, s, e, n]}`. |
| `visible_layers` | `JSON` | No | `{"basemap":"satellite","aoi":true,"ndsi":true,"ndsi_opacity":0.9,"footprints":false}` | **[PROPOSED]** | Layer visibility, opacity, and basemap preferences mirrored onto shared links. |
| `created_at` | `DateTime` | No | `utcnow()` | **[PROPOSED]** | Creation timestamp (UTC naive). |
| `updated_at` | `DateTime` | No | `utcnow()` | **[PROPOSED]** | Last update timestamp (UTC naive). |

### 2.2 `Legend` Embedded JSON Structure (inside `thematic_maps.legends[scope]`)

```json
{
  "title": "Normalized Difference Snow Index (NDSI)",
  "mode": "continuous",
  "low": -1.0,
  "high": 1.0,
  "colors": ["#5e4632", "#359592", "#edfaff"],
  "breaks": null,
  "labels": ["Snow-free (-1.0)", "Transition (0.0)", "Snow / Ice (1.0)"],
  "snow_threshold": 0.4,
  "nodata_color": null,
  "nodata_opacity": 0.0,
  "nodata_label": "Cloud-masked / NoData"
}
```

#### Legend Validation Rules
1. `title`: trimmed string, `1 <= len <= 80`.
2. `mode`: one of `"continuous"`, `"classified"`, `"snow_mask"`.
3. `low`, `high`: finite floats within `[-1.0, 1.0]` with `low < high`.
4. `colors`: list of `2..8` hex RGB strings matching `^#[0-9a-fA-F]{6}$`.
5. `breaks`:
   - In `"continuous"` mode: `null` (evenly spaced across `[low, high]`) OR strictly increasing list of floats matching `len(colors)` within `[low, high]`.
   - In `"classified"` mode: required strictly increasing list of `len(colors) + 1` class boundary floats within `[-1.0, 1.0]` (e.g., `[-1.0, 0.0, 0.2, 0.4, 1.0]` for 4 classes), where class $i$ covers `[breaks[i], breaks[i+1])` and the final class covers `[breaks[-2], breaks[-1]]`.
   - In `"snow_mask"` mode: `snow_threshold` required within `[-1.0, 1.0]` (default `0.40`); `colors` has 2 entries `[non_snow_color, snow_color]` (default `["#4b5563", "#e0f7ff"]`).
6. `labels`: optional list of strings (`1..40` chars each); when provided in `"classified"` mode, `len(labels) == len(colors)`; in `"snow_mask"` mode, `len(labels) == 2` (default `["Non-Snow (< 0.40)", "Snow / Ice (≥ 0.40)"]`).
7. `nodata_color`: `null` (fully transparent) or `#RRGGBB`; `nodata_opacity`: float in `[0.0, 1.0]` (default `0.0` when `nodata_color` is `null`).
8. `nodata_label`: string `1..40` chars (default `"Cloud-masked / NoData"`).
9. **Backwards compatibility**: Existing stored records lacking `mode`, `breaks`, `labels`, `snow_threshold`, `nodata_*` hydrate seamlessly with `mode="continuous"` and transparent NoData defaults.

### 2.3 `ProcessingTask.checkpoint` Structure (for `task_type="ndsi"`)

```json
{
  "stage": "processing",
  "stage_message": "Calculating NDSI for 2026-01-14 (2 / 4 dates)",
  "error_code": null,
  "discovery": {
    "coverage_status": "partial_local",
    "local_scene_count": 2,
    "remote_scene_count": 2,
    "total_scenes": 4,
    "summary": "2 local scenes reused, 2 remote Sentinel-2 L2A scenes acquired (cloud ≤ 80%)."
  },
  "acquisition": {
    "completed_files": 6,
    "total_files": 6,
    "downloaded_bytes": 184320000,
    "total_bytes": 184320000
  },
  "processing_date": "2026-01-14",
  "manifest": {
    "schema_version": 2,
    "key": "a9f4c2e1...32hex",
    "index_type": "ndsi",
    "product": "Sentinel-2 L2A Collection 1",
    "collection": "sentinel-2-c1-l2a",
    "formula": "(Green - SWIR1) / (Green + SWIR1)",
    "composite_mode": "daily",
    "composite_method": "same_day_lowest_cloud_mosaic",
    "scl_policy": "strict",
    "scl_keep_classes": [4, 5, 6, 11],
    "max_cloud_cover": 80.0,
    "discovery_summary": "...",
    "grid": {
      "crs": "EPSG:32643",
      "bounds_wgs84": [77.4, 34.1, 77.6, 34.25],
      "bounds_native": [721100.0, 3776200.0, 739900.0, 3793100.0],
      "width": 940,
      "height": 845,
      "resolution_m": 20.0,
      "transform": [20.0, 0.0, 721100.0, 0.0, -20.0, 3793100.0],
      "resampling": { "green": "average", "swir16": "bilinear", "scl": "nearest" }
    },
    "total_dates": 4,
    "processed_dates": 2,
    "outputs": [
      {
        "id": "ndsi_2026-01-09",
        "kind": "raster",
        "index_type": "ndsi",
        "filename": "ndsi_2026-01-09.tif",
        "date": "2026-01-09",
        "label": "2026-01-09",
        "source_origin": "local",
        "contributing_scenes": ["S2A_43SFT_20260109_0_L2A"],
        "candidate_scenes": ["S2A_43SFT_20260109_0_L2A"],
        "mean_cloud_cover": 12.4,
        "valid_pixel_count": 412890,
        "aoi_pixel_count": 510200,
        "valid_coverage_pct": 80.93,
        "snow_pixel_count_04": 298110,
        "snow_coverage_pct_04": 72.2,
        "geoserver_layer": null,
        "bands": [
          {
            "index": 1,
            "name": "NDSI",
            "unit": "1",
            "date": "2026-01-09",
            "min": -0.412,
            "max": 0.941,
            "mean": 0.487
          }
        ]
      }
    ]
  }
}
```

### 2.4 On-Disk Provenance (`data/processed/workflows/<plan_key>/`)

Each published numeric NDSI COG (`ndsi_<period_key>.tif`) embeds self-describing GDAL metadata tags so the GeoTIFF remains reproducible even after export:
- `GEOHARVEST_WORKFLOW = "ndsi"`
- `GEOHARVEST_PLAN_KEY = "<plan_key>"`
- `GEOHARVEST_PRODUCT = "Sentinel-2 L2A Collection 1"`
- `GEOHARVEST_COLLECTION = "sentinel-2-c1-l2a"`
- `GEOHARVEST_FORMULA = "(Green - SWIR1) / (Green + SWIR1)"`
- `GEOHARVEST_BANDS = "green=B03(10m->20m average), swir1=B11(20m bilinear), qa=SCL(20m nearest)"`
- `GEOHARVEST_RADIOMETRY = "scale=0.0001, offset=-0.1 (or per-scene STAC/GDAL), clamp=[-0.1,0)->0.0"`
- `GEOHARVEST_SCL_KEEP = "4,5,6,11"`
- `GEOHARVEST_COMPOSITE_MODE = "daily | monthly | composite"`
- `GEOHARVEST_COMPOSITE_METHOD = "same_day_lowest_cloud_mosaic | pixel_median"`
- `GEOHARVEST_ACQUISITION_DATE = "<period_key>"`
- `GEOHARVEST_CONTRIBUTING_SCENES = "<comma-separated scene IDs>"`
- `GEOHARVEST_RESOLUTION_M = "20.0"`
- `GEOHARVEST_CREATED_AT = "<UTC ISO-8601>"`

Alongside the COGs, `data/processed/workflows/<plan_key>/manifest.json` is written atomically via temp file + `replace()` (matching `workflows/engine.py:252`).

---

## 3. State Machines & Lifecycle Transitions

### 3.1 NDSI Workflow & Job Stage Lifecycle

```text
[DRAFT] (ThematicMap created; editable AOI/dates; shareable via /maps/{share_id})
   │  (optional) POST /edit/{key}/discover -> returns SceneDiscoveryPreview (stays DRAFT)
   │  POST /edit/{key}/run (validates AOI + dates -> creates/reuses content-addressed Job)
   ▼
[QUEUED] (stage: "validating")
   │  JobEngine worker claims job -> status = RUNNING
   ▼
[RUNNING]
   ├── stage: "validating"   (0–5%)   Validate AOI, CRS, dates, parameters
   ├── stage: "discovering"  (5–15%)  Check local DB/disk assets first, then remote STAC
   │     └── 0 matching scenes -> FAILED (error_code: "NO_IMAGERY_FOUND")
   ├── stage: "acquiring"    (15–45%) Download missing B03/B11/SCL via DownloadEngine (skipped if complete_local -> jumps to 45%)
   │     └── unrecoverable provider error -> FAILED (error_code: "PROVIDER_UNAVAILABLE" | "ACQUISITION_FAILED")
   ├── stage: "processing"   (45–92%) Per-date grid align, scale/clamp, SCL mask, NDSI calc, atomic COG write + checkpoint
   │     ├── incremental date outputs become viewable/tileable as soon as written
   │     └── >0 scenes discovered, 0 valid pixels after masking -> FAILED (error_code: "ALL_PIXELS_MASKED")
   └── stage: "publishing"   (92–100%) Write manifest.json, register Dataset/Asset/AssetLineage, optional GeoServer ingest
   ▼
[COMPLETED] (100%, stage: "completed"; live tiles, point inspect, GeoTIFF export, zero-recompute legend editing)
   │  POST /edit/{key}/reset (or new selection + run) -> transitions back to editable DRAFT (or retains prior job_id until new run starts!)
   │
   └── Cancel while QUEUED/RUNNING -> [CANCELLED] (stage: "cancelled", ProcessingTask.status = "cancelled")
```

### 3.2 Deterministic Content-Addressed Key & Result Reuse Matrix

`plan_key = sha256(canonical_json({engine_version: 2, index_type: "ndsi", geometry_wkb_rounded, start_date, end_date, max_cloud_cover, composite_mode, scl_policy, selected_scene_ids_sorted, working_crs, resolution_m}))[:32]`

| User Action / Input Change | Source Scenes (`_ndsi_cache` / Local Catalog) | Numeric NDSI COGs (`processed/workflows/<key>`) | 256×256 Display Tiles (`_TILE_CACHE`) | Job Re-execution Needed? |
|---|---|---|---|---|
| **Edit Legend** (palette, min/max, breaks, labels, NoData color, continuous ↔ classified ↔ snow mask) | Reused (untouched) | Reused (checksum unchanged) | New `style_hash` cache key; old tiles ignored cleanly | **No** (instant `< 2 s`) |
| **Duplicate Run Submission** (same AOI, dates, filters, scenes) | Reused | Reused (attaches to existing `raster_<plan_key>` job/publication) | Reused | **No** (returns existing job/result) |
| **Narrow Date Range** (subset of computed dates, same AOI/policy) | Reused (`complete_local`) | Matching date COGs copied/reused from prior `plan_key` if same grid/scenes | Reused for matching dates | **Fast metadata/re-link** (no download) |
| **Widen Date Range** (superset of dates, same AOI/policy) | Existing dates reused (`partial_local`); acquire only new dates | Reuse existing date COGs on identical grid; compute only new dates | Reused for unchanged dates | **Yes (incremental)** |
| **Change AOI** (same dates) | Intersecting local Sentinel-2 scenes reused (`complete_local` / `partial_local`) | Recomputed & clipped to new AOI under new `plan_key` | New tiles for new `plan_key` | **Yes (reuses local scenes)** |
| **Change Cloud % / SCL Policy / Composite Mode** (same AOI & dates) | Local scenes reused; acquire any newly included scenes | Recomputed under new `plan_key` | New tiles for new `plan_key` | **Yes (reuses local scenes)** |
| **Page Refresh / Reopen Conversation / Crash Recovery** | `.part` files resumed via HTTP Range | Already-validated `ndsi_<day>.tif` skipped on crash resume | Restored from persisted `legends` + `selected_date` | **Resumes cleanly from checkpoint** |
