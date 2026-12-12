# Backend API, Tile & WebSocket Contracts: NDSI Thematic Map Workflow

**Feature**: `001-ndsi-map-workflow`  
**Date**: 2026-12-11  
**Spec**: [spec.md](../spec.md) | **Data Model**: [data-model.md](../data-model.md)

---

## 1. Endpoint Inventory (Existing vs. Extended vs. Proposed)

| Operation | Method & Route | Status | Source File | Notes |
|---|---|---|---|---|
| **Conversational NDSI Trigger & Slot-Filling** | `POST /api/ai/chat/stream` & `POST /api/ai/chat` | **Extend existing** | `backend/ai/api/chat.py`, `backend/ai/services/chat_service.py`, `backend/ai/services/map_intent.py` | Add optional `active_aoi`, `active_aoi_name`, `active_map_id` to `ChatRequest`; extract prompt dates & named saved AOIs; ask only for missing inputs; support follow-up slot-filling turns. |
| **AOI Validation** | `POST /api/aoi/validate` | **Harden existing** | `backend/app/api/aoi.py`, `backend/core/aoi/engine.py` | Reject empty/zero-area/non-polygon geometries, invalid/unbounded coordinates when CRS is missing, and handle Feature/Geometry-level `crs`. |
| **AOI Upload (GeoJSON / Zipped or Multi-File Shapefile)** | `POST /api/aoi/upload` | **Harden existing** | `backend/app/api/aoi.py`, `backend/core/aoi/shapefile.py` | Fix multi-file ordering bug (accept `.shp` in either `file` or `sidecars`), enforce streaming 32 MB decompression cap against zip bombs, enforce strict `.prj`, reject non-polygon/zero-area shapes after `make_valid()`. |
| **Saved AOIs & Ladakh Sample** | `GET /api/aoi/saved`, `GET /api/aoi/download/{aoi_id}`, `GET /api/aoi/samples/ladakh`, `POST /api/aoi/save` | **Harden existing** | `backend/app/api/aoi.py` | Add strict `aoi_id` path-traversal validation (`^[A-Za-z0-9_-]+$` + `.is_relative_to(settings.aois_dir)`). |
| **Create / Fetch Creator Map** | `POST /api/thematic-maps/create`, `GET /api/thematic-maps/edit/{edit_id}` | **Extend existing** | `backend/app/api/thematic_maps.py` | Expose `job_id`, `stage`, `stage_message`, `error_code`, `discovery`, `acquisition`, `style_versions`, `viewport`, `selected_date`, `visible_layers`, `selected_scene_ids`, `scl_policy`, `outputs_meta` (with contributing scenes & valid/snow coverage). |
| **Update AOI / Dates / Params (Partial-Safe)** | `PUT /api/thematic-maps/edit/{edit_id}/selection` | **Extend existing** | `backend/app/api/thematic_maps.py` | Use `model_fields_set` so correcting one field (e.g., dates) preserves the other valid field (e.g., AOI); validate dates & AOI independently with field-level error details. |
| **Persist Map View State** | `PATCH /api/thematic-maps/edit/{edit_id}/view-state` | **[PROPOSED]** | `backend/app/api/thematic_maps.py` | Persists `viewport`, `selected_date`, `visible_layers` (basemap, AOI/NDSI toggles, opacity) so refresh and share links restore exact map state without touching `job_id`. |
| **Local-First Scene Discovery Preview** | `POST /api/thematic-maps/edit/{edit_id}/discover` | **[PROPOSED]** | `backend/app/api/thematic_maps.py`, `[PROPOSED] backend/core/processing/workflows/ndsi_discovery.py` | Inspects local `Dataset`/`Asset` + remote Sentinel-2 L2A STAC; returns coverage status (`complete_local` \| `partial_local` \| `remote_downloadable` \| `no_matching_imagery`), dated groups, GeoJSON footprints, cloud cover %, and band readiness. |
| **Submit NDSI Job** | `POST /api/thematic-maps/edit/{edit_id}/run` | **Extend existing** | `backend/app/api/thematic_maps.py`, `backend/core/processing/workflows/jobs.py`, `ndsi.py` | Content-addressed `plan_key` deduplication; optional `selected_scene_ids` & `scl_policy`; switches to sync `def` (FastAPI threadpool) so SQLAlchemy never blocks event loop; reuses local assets first. |
| **Cancel Active NDSI Job** | `POST /api/thematic-maps/edit/{edit_id}/cancel` | **[PROPOSED]** | `backend/app/api/thematic_maps.py`, `backend/core/jobs/engine.py` | Cancels queued/running NDSI job cleanly, updates `Job.status=CANCELLED` and `ProcessingTask.status="cancelled"`, and broadcasts WS update. |
| **Unlock Selection for Re-Run** | `POST /api/thematic-maps/edit/{edit_id}/reset` | **Extend existing** | `backend/app/api/thematic_maps.py` | Returns map to editable state while keeping prior job reference clean (does not orphan files; reuses local cache on re-run). |
| **Job Status Retrieval** | `GET /api/jobs/{job_id}` & `GET /api/thematic-maps/edit/{edit_id}` | **Reuse & extend** | `backend/app/api/jobs.py`, `backend/app/api/thematic_maps.py` | Returns structured `stage`, `progress`, `error_code`, and checkpoint details. |
| **Real-Time Progress Stream** | `WS /api/ws` | **Extend existing** | `backend/app/api/ws.py`, `backend/core/processing/workflows/jobs.py`, `ndsi.py` | Broadcast `thematic_map_progress` and `thematic_map_legend_updated` events alongside `job_status`. |
| **Style / Legend Update & Reset** | `PUT /api/thematic-maps/edit/{edit_id}/legend?day=...`, `DELETE /api/thematic-maps/edit/{edit_id}/legend?day=...` | **Extend existing** | `backend/app/api/thematic_maps.py` | Accepts extended `Legend` (`mode`, `low`, `high`, `colors`, `breaks`, `labels`, `snow_threshold`, `nodata_color`, `nodata_opacity`, `nodata_label`); updates `style_hash` & broadcasts `thematic_map_legend_updated` without rerunning NDSI. |
| **Share-Link Resolution (Read-Only)** | `GET /api/thematic-maps/shared/{share_id}` | **Fix & extend existing** | `backend/app/api/thematic_maps.py` | **CRITICAL FIX**: Omit `"id"` (`edit_id`) completely; return `"access": "read_only"`, `"share_id"`, AOI, dates, live stage/progress, outputs, `viewport`, `selected_date`, `visible_layers`, `legends`, `style_versions`. |
| **256×256 Map Tile Publishing** | `GET /api/thematic-maps/shared/{share_id}/tiles/{date_key}/{z}/{x}/{y}.png?v=<ver>` | **Extend existing** | `backend/app/api/thematic_maps.py`, `backend/core/processing/workflows/engine.py` | Renders 256×256 `EPSG:3857` RGBA PNG from Float32 UTM COG using persisted `Legend` (`continuous` / `classified` / `snow_mask` + NoData styling); returns `ETag`, `X-Tile-Cache`, `Cache-Control: public, max-age=31536000, immutable` when `?v=` matches current `style_hash`. |
| **Pixel Inspection & GeoTIFF Export** | `GET /api/thematic-maps/shared/{share_id}/point?day=...&lon=...&lat=...`, `GET /api/thematic-maps/shared/{share_id}/export/{date_key}.tif` | **Harden existing** | `backend/app/api/thematic_maps.py`, `backend/core/processing/workflows/ndsi.py` | Catch `RasterioError` (return 410/422 instead of 500); include `snow_class` & `acquisition_date` in point response; stream GeoTIFF with embedded provenance tags. |

---

## 2. Main Flow Request & Response Payloads

### 2.1 Conversational Initiation (`POST /api/ai/chat/stream`)

**Request** (user asks `"Create an NDSI map"` while an AOI is already active in `harvestStore`):
```json
{
  "conversation_id": "conv_8b2c4e109f1a3d02",
  "prompt": "Create an NDSI map",
  "provider": "ollama",
  "active_aoi": {
    "type": "Polygon",
    "coordinates": [[[77.4, 34.1], [77.6, 34.1], [77.6, 34.25], [77.4, 34.25], [77.4, 34.1]]]
  },
  "active_aoi_name": "Leh Basin AOI"
}
```

**Response (SSE `event: done` payload)**:
```json
{
  "conversation_id": "conv_8b2c4e109f1a3d02",
  "title": "Create an NDSI map",
  "provider": "GeoHarvest",
  "model": "NDSI",
  "message_id": 42,
  "map_id": "c7e9a1b2d3f44a5b8c9d0e1f2a3b4c5d",
  "share_id": "9f8e7d6c5b4a3210fedcba9876543210",
  "map_index_type": "ndsi",
  "missing_inputs": ["date_range"],
  "prefilled": { "aoi": true, "aoi_name": "Leh Basin AOI", "dates": false },
  "text": "I've opened the **NDSI (Normalized Difference Snow Index)** map on the left using your current **Leh Basin AOI** (you can edit or replace it on the map).\n\nTo continue, please choose a **start date and end date** (or reply with a date range such as `2026-01-01 to 2026-01-31`)."
}
```
*(When neither AOI nor dates are provided, `missing_inputs: ["aoi", "date_range"]` and the reply prompts for both. When both are supplied, `missing_inputs: []` and the assistant confirms inputs and prompts to inspect discovered scenes or start NDSI calculation.)*

### 2.2 AOI Validation / Upload (`POST /api/aoi/upload` & `POST /api/aoi/validate`)

**Request (`POST /api/aoi/upload`)**: `multipart/form-data` with `file=@leh_aoi.zip` (or `file=@leh.geojson`, or `file=@leh.shp` + `sidecars=@leh.shx`, `sidecars=@leh.dbf`, `sidecars=@leh.prj`).

**Response (`200 OK`)**:
```json
{
  "valid": true,
  "crs": "EPSG:4326",
  "source_crs": "EPSG:32643",
  "reprojected": true,
  "geometry_type": "Polygon",
  "area_km2": 307.42,
  "bbox": [77.4, 34.1, 77.6, 34.25],
  "normalized_geometry": {
    "type": "Polygon",
    "coordinates": [[[77.4, 34.1], [77.6, 34.1], [77.6, 34.25], [77.4, 34.25], [77.4, 34.1]]]
  },
  "error": null
}
```

### 2.3 Partial-Safe Selection Update (`PUT /api/thematic-maps/edit/{edit_id}/selection`)

**Request** (user updates only dates; AOI is preserved because `geometry` is omitted):
```json
{
  "start_date": "2026-01-01",
  "end_date": "2026-01-31",
  "max_cloud_cover": 60,
  "composite_mode": "daily"
}
```

**Response (`200 OK`)**: Returns full creator `ThematicMapState` (with `id`, `share_id`, `access: "edit"`, preserved `geometry`, updated dates, `status: "DRAFT"`, `stage: "draft"`).

### 2.4 Local-First Scene Discovery Preview (`POST /api/thematic-maps/edit/{edit_id}/discover`)

**Request**: `{}` (uses saved `ThematicMap` AOI, dates, `max_cloud_cover`, `composite_mode`; optional overrides allowed).

**Response (`200 OK`)**:
```json
{
  "product": "Sentinel-2 L2A Collection 1",
  "collection": "sentinel-2-c1-l2a",
  "coverage_status": "partial_local",
  "summary": "2 acquisition dates found: 1 available locally (complete bands), 1 downloadable from AWS Earth Search (cloud ≤ 60%).",
  "local_scene_count": 1,
  "remote_scene_count": 1,
  "incomplete_local_scenes": [
    {
      "id": "S2A_43SFT_20260105_0_L2A",
      "date": "2026-01-05",
      "present_bands": ["red", "green", "blue", "nir"],
      "missing_bands": ["swir16", "scl"],
      "note": "Local stacked file lacks SWIR1 (B11) and SCL quality mask; remote bands required."
    }
  ],
  "dates": [
    {
      "date": "2026-01-09",
      "label": "2026-01-09",
      "source_status": "local",
      "mean_cloud_cover": 12.4,
      "aoi_coverage_pct": 100.0,
      "scenes": [
        {
          "id": "S2A_43SFT_20260109_0_L2A",
          "datetime": "2026-01-09T05:32:11Z",
          "tile": "MGRS-43SFT",
          "cloud_cover": 12.4,
          "availability": "local",
          "provider": "local-catalog",
          "required_bands_ready": true,
          "footprint": { "type": "Polygon", "coordinates": [[...]] }
        }
      ]
    },
    {
      "date": "2026-01-19",
      "label": "2026-01-19",
      "source_status": "remote_downloadable",
      "mean_cloud_cover": 18.7,
      "aoi_coverage_pct": 100.0,
      "scenes": [
        {
          "id": "S2B_43SFT_20260119_0_L2A",
          "datetime": "2026-01-19T05:31:59Z",
          "tile": "MGRS-43SFT",
          "cloud_cover": 18.7,
          "availability": "remote_downloadable",
          "provider": "aws-earthsearch",
          "estimated_download_bytes": 152000000,
          "required_bands_ready": true,
          "footprint": { "type": "Polygon", "coordinates": [[...]] }
        }
      ]
    }
  ]
}
```

### 2.5 Job Submission (`POST /api/thematic-maps/edit/{edit_id}/run`)

**Request** (optional body):
```json
{
  "selected_scene_ids": ["S2A_43SFT_20260109_0_L2A", "S2B_43SFT_20260119_0_L2A"],
  "scl_policy": "strict"
}
```

**Response (`202 Accepted`)**:
```json
{
  "id": "c7e9a1b2d3f44a5b8c9d0e1f2a3b4c5d",
  "share_id": "9f8e7d6c5b4a3210fedcba9876543210",
  "access": "edit",
  "job_id": "raster_a9f4c2e18b7d60514233445566778899",
  "deduplicated": false,
  "status": "QUEUED",
  "stage": "validating",
  "stage_message": "Queued NDSI calculation for 2 acquisition dates.",
  "progress": 0.0,
  "error": null,
  "error_code": null
}
```

### 2.6 WebSocket Real-Time Progress Event (`WS /api/ws`)

```json
{
  "type": "thematic_map_progress",
  "job_id": "raster_a9f4c2e18b7d60514233445566778899",
  "map_id": "c7e9a1b2d3f44a5b8c9d0e1f2a3b4c5d",
  "share_id": "9f8e7d6c5b4a3210fedcba9876543210",
  "status": "RUNNING",
  "stage": "processing",
  "stage_message": "Calculated NDSI for 2026-01-09 (1 / 2 dates)",
  "progress": 68.5,
  "processed_dates": 1,
  "total_dates": 2,
  "current_date": "2026-01-19",
  "ready_dates": ["2026-01-09"],
  "error": null,
  "error_code": null
}
```

### 2.7 Legend / Style Update (`PUT /api/thematic-maps/edit/{edit_id}/legend?day=2026-01-09`)

**Request** (switching to classified mode with explicit breaks, labels, and grey NoData overlay):
```json
{
  "title": "Ladakh Snow Cover (NDSI)",
  "mode": "classified",
  "low": -1.0,
  "high": 1.0,
  "colors": ["#6b4f3a", "#c2b280", "#56cfe1", "#f0fbff"],
  "breaks": [-1.0, 0.0, 0.2, 0.4, 1.0],
  "labels": ["Snow-free", "Sparse / Bare", "Mixed / Wet Snow", "Snow / Glacier Ice"],
  "snow_threshold": 0.4,
  "nodata_color": "#334155",
  "nodata_opacity": 0.35,
  "nodata_label": "Cloud / Shadow Masked"
}
```

**Response (`200 OK`)**: Returns updated `ThematicMapState` including new `"style_versions": {"default": "7b21a9e01c44", "2026-01-09": "f3a098bc12de"}` while `job_id` and output COG `plan_key` remain untouched. Also broadcasts WS event:
```json
{
  "type": "thematic_map_legend_updated",
  "share_id": "9f8e7d6c5b4a3210fedcba9876543210",
  "scope": "2026-01-09",
  "style_versions": { "default": "7b21a9e01c44", "2026-01-09": "f3a098bc12de" }
}
```

### 2.8 Share-Link Resolution (`GET /api/thematic-maps/shared/{share_id}`)

**Response (`200 OK`) — NOTE: `"id"` (edit key) is strictly ABSENT**:
```json
{
  "share_id": "9f8e7d6c5b4a3210fedcba9876543210",
  "access": "read_only",
  "live_updates": true,
  "index_type": "ndsi",
  "product": "Sentinel-2 L2A Collection 1",
  "collection": "sentinel-2-c1-l2a",
  "geometry": { "type": "Polygon", "coordinates": [[[77.4, 34.1], ...]] },
  "start_date": "2026-01-01",
  "end_date": "2026-01-31",
  "max_cloud_cover": 60.0,
  "composite_mode": "daily",
  "scl_policy": "strict",
  "selected_date": "2026-01-09",
  "viewport": { "center": [77.5, 34.175], "zoom": 11.2, "extent": [77.38, 34.08, 77.62, 34.27] },
  "visible_layers": { "basemap": "satellite", "aoi": true, "ndsi": true, "ndsi_opacity": 0.9, "footprints": false },
  "status": "COMPLETED",
  "stage": "completed",
  "stage_message": "Published 2 NDSI layers (20 m, EPSG:32643).",
  "progress": 100.0,
  "error": null,
  "error_code": null,
  "plan_key": "a9f4c2e18b7d60514233445566778899",
  "resolution_m": 20.0,
  "working_crs": "EPSG:32643",
  "dates": ["2026-01-09", "2026-01-19"],
  "outputs_meta": [
    {
      "date": "2026-01-09",
      "label": "2026-01-09",
      "source_origin": "local",
      "contributing_scenes": ["S2A_43SFT_20260109_0_L2A"],
      "scene_count": 1,
      "mean_cloud_cover": 12.4,
      "valid_coverage_pct": 80.93,
      "snow_coverage_pct_04": 72.2,
      "min": -0.412,
      "max": 0.941,
      "mean": 0.487,
      "tile_url_template": "/api/thematic-maps/shared/9f8e7d6c5b4a3210fedcba9876543210/tiles/2026-01-09/{z}/{x}/{y}.png?v=a9f4c2e1-f3a098bc12de",
      "export_url": "/api/thematic-maps/shared/9f8e7d6c5b4a3210fedcba9876543210/export/2026-01-09.tif"
    }
  ],
  "legends": { "default": { ... }, "2026-01-09": { ... } },
  "style_versions": { "default": "7b21a9e01c44", "2026-01-09": "f3a098bc12de" }
}
```

### 2.9 256×256 Tile Contract (`GET /api/thematic-maps/shared/{share_id}/tiles/{date_key}/{z}/{x}/{y}.png?v={plan8}-{style_hash}`)

- **Input**: XYZ tile coordinates `(z ∈ [0, 30], x ∈ [0, 2^z), y ∈ [0, 2^z))`, `date_key`, optional cache-busting query `?v=`.
- **Execution**:
  1. Resolve `ThematicMap` by `share_id`, output COG path, active `Legend` for `date_key` (falling back to `"default"`), and `style_hash`.
  2. Transform tile `EPSG:3857` bbox → WGS84/native raster bounds; if disjoint, immediately return pre-encoded empty transparent 256×256 PNG (zero disk I/O).
  3. Lookup `_TILE_CACHE[(plan_key, filename, style_hash, z, x, y)]`; on miss, warp 256×256 window from Float32 COG via `WarpedVRT(..., resampling=Resampling.nearest)`, apply `Legend` colorization (`continuous` interpolation, `classified` break binning, or `snow_mask` binary threshold `>= snow_threshold`), paint `NaN` pixels with `(nodata_color, round(nodata_opacity * 255))` (default transparent `rgba(0,0,0,0)`), encode PNG, insert into LRU cache (2048 entries).
- **Headers**:
  - `Content-Type: image/png`
  - `ETag: "<sha256(plan_key, date_key, style_hash, z, x, y)[:24]>"` (supports `If-None-Match` → `304 Not Modified`)
  - `Cache-Control: public, max-age=31536000, immutable` when `?v=` matches `{plan_key[:8]}-{style_hash}`; else `Cache-Control: no-cache`
  - `X-Tile-Cache: HIT | MISS | EMPTY`

---

## 3. Meaningful Failure Payloads

| Scenario | Endpoint | HTTP Status | Example Response Payload |
|---|---|---|---|
| **Empty / Degenerate / Non-Polygon AOI** | `POST /api/aoi/validate` or `PUT .../selection` | `422` | `{"detail": "AOI must be a non-empty Polygon or MultiPolygon with positive area.", "error_code": "INVALID_AOI_GEOMETRY"}` |
| **Missing Shapefile `.prj` / Ambiguous CRS** | `POST /api/aoi/upload` | `422` | `{"detail": "Missing shapefile coordinate system (.prj). Include a valid .prj file or upload a WGS84 GeoJSON.", "error_code": "MISSING_OR_AMBIGUOUS_CRS", "missing_files": [".prj"]}` |
| **Projected GeoJSON Without CRS** | `POST /api/aoi/upload` / `POST /api/aoi/validate` | `422` | `{"detail": "Coordinates lie outside geographic longitude/latitude bounds ([-180,180] × [-90,90]) and no CRS was declared.", "error_code": "AMBIGUOUS_CRS"}` |
| **Inverted Date Range** | `PUT .../selection` | `422` | `{"detail": "End date (2026-01-01) must be on or after start date (2026-01-31).", "error_code": "INVALID_DATE_RANGE", "field": "date_range"}` |
| **No Matching Imagery Found** | `POST .../discover` (`200`) / Job `FAILED` | `200` (preview) / Job `FAILED` | `{"coverage_status": "no_matching_imagery", "error_code": "NO_IMAGERY_FOUND", "summary": "No Sentinel-2 L2A scenes with cloud cover ≤ 20% intersect this AOI between 2026-01-01 and 2026-01-03. Try widening the date range or raising Max Cloud %."}` |
| **Imagery Found, All Pixels Masked** | Job `FAILED` (in `map_state`) | `200` (state `status="FAILED"`) | `{"status": "FAILED", "stage": "processing", "error_code": "ALL_PIXELS_MASKED", "error": "Found 2 Sentinel-2 scenes, but 100% of AOI pixels were masked by cloud, cloud shadow, or NoData flags. Try another date range, higher Max Cloud %, or enabling alpine shadow inclusion.", "discovery": {"total_scenes": 2}}` |
| **Provider Unavailable** | Job `FAILED` / `POST .../discover` | `502` / Job `FAILED` | `{"detail": "Sentinel-2 STAC catalog is temporarily unreachable after retries.", "error_code": "PROVIDER_UNAVAILABLE", "provider": "aws-earthsearch"}` |
| **Invalid Legend Breaks / Bounds** | `PUT .../legend` | `422` | `{"detail": "Classified mode requires strictly increasing breaks with length equal to len(colors) + 1 within [-1, 1].", "error_code": "INVALID_LEGEND"}` |
| **Edit While Job Running** | `PUT .../selection` / `POST .../reset` | `409` | `{"detail": "Cancel or wait for the active NDSI job to finish before changing AOI or dates.", "error_code": "JOB_ACTIVE"}` |
| **Unknown Share Link** | `GET /api/thematic-maps/shared/{bad_id}` | `404` | `{"detail": "Shared map not found.", "error_code": "MAP_NOT_FOUND"}` |
| **Shared Viewer Attempts Write** | `PUT /api/thematic-maps/edit/{share_id}/legend` | `404` | `{"detail": "Map not found.", "error_code": "MAP_NOT_FOUND"}` *(capability token isolation: `share_id` never resolves on `/edit/*`)* |
