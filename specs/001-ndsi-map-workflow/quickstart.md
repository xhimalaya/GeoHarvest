# Quickstart & Verification Guide: NDSI Thematic Map Workflow

**Feature**: `001-ndsi-map-workflow`  
**Date**: 2026-12-11  
**Plan**: [plan.md](./plan.md) | **Contracts**: [api-contracts.md](./contracts/api-contracts.md) | [frontend-contracts.md](./contracts/frontend-contracts.md)

This guide defines the runnable verification scenarios — split into **deterministic offline automated checks**, **provider-dependent checks**, and the **end-to-end Ladakh interactive acceptance scenario** — to validate the NDSI workflow after `/speckit-implement`.

---

## 1. Prerequisites & Environment Setup

```bash
# 1. Verify Python environment (Python 3.11+ with rasterio, shapely, pyogrio, pytest)
.venv/bin/python --version

# 2. Verify frontend build & TypeScript check
cd frontend && ./node_modules/.bin/vue-tsc --noEmit && npm run build && cd ..

# 3. Start GeoHarvest locally (or via Docker Compose: docker compose up -d)
.venv/bin/python geoharvest.py
# Application serves at http://127.0.0.1:9009
```

---

## 2. Deterministic Local Fixture Automated Checks (Offline / CI-Safe)

These checks run with zero external internet access using synthetic Sentinel-2 L2A Collection 1 (PB ≥ 04.00) `uint16` GeoTIFF granules (`scale=0.0001`, `offset=-0.1`, `nodata=0`) staged in a temporary local catalog directory covering a Ladakh UTM 43N (`EPSG:32643`) polygon `[77.4, 34.1, 77.6, 34.25]`.

```bash
# Run deterministic offline backend suite (no network calls)
.venv/bin/pytest tests/test_thematic_ndsi.py -v -m "not live_provider"
```

### Expected Verified Outcomes (Offline Fixture)

1. **Numerical Scientific Accuracy Fixture**:
   - **Snow pixel**: `Green DN = 7000` (`0.60`), `SWIR1 DN = 3000` (`0.20`), `SCL = 11` (Snow/Ice), inside AOI → **NDSI = `0.5000` (± `1e-4`)**.
   - **Valid zero pixel**: `Green DN = 3500` (`0.25`), `SWIR1 DN = 3500` (`0.25`), `SCL = 5` (Bare), inside AOI → **NDSI = `0.0000`** (`isfinite == True`, NOT treated as NoData).
   - **Pure snow dark SWIR1 clamping**: `Green DN = 9000` (`0.80`), `SWIR1 DN = 950` (raw `-0.005` → clamped `0.000`), `SCL = 11` → **NDSI = `1.0000`** (preserved, not dropped).
   - **Masked pixels (all strictly `NaN`)**:
     - Cloud pixel (`SCL = 9`, `Green = 0.80`, `SWIR1 = 0.55`) → `NaN`.
     - Cloud shadow pixel (`SCL = 3`, `Green = 0.12`, `SWIR1 = 0.04`) → `NaN`.
     - Zero denominator (`Green DN = 1000` → `0.00`, `SWIR1 DN = 1000` → `0.00`, `SCL = 6`) → `NaN`.
     - Source NoData (`Green DN = 0`, `SWIR1 DN = 3000`, `SCL = 5`) → `NaN`.
     - Outside AOI (`Green = 0.60`, `SWIR1 = 0.20`, `SCL = 11`, outside polygon) → `NaN`.
2. **AOI & CRS Validation**:
   - Empty polygon, zero-area collapsed polygon, Point/LineString, projected GeoJSON without `crs`, shapefile `.zip` missing `.prj`, and inverted date range all return `422` with structured `error_code`.
   - Valid GeoJSON, valid zipped shapefile (in `EPSG:32643`), and multi-file shapefile (even when `.dbf` is primary file) normalize to `EPSG:4326` Polygon/MultiPolygon.
   - Partial `PUT /selection` updating dates preserves previously saved AOI (and vice versa).
3. **Local-First Reuse & Coverage Classification**:
   - Complete local fixture scene (`B03` + `B11` + `SCL`) yields `coverage_status == "complete_local"` and executes with **zero remote HTTP requests**.
   - Local RGB+NIR-only stack (missing `B11`/`SCL`) is flagged in `incomplete_local_scenes` and NOT misclassified as `complete_local`.
   - Zero intersecting scenes yields `NO_IMAGERY_FOUND` (no synthetic sine-wave fallback).
   - Intersecting scene with 100% `SCL = 9` cloud pixels yields `ALL_PIXELS_MASKED` (distinct from `NO_IMAGERY_FOUND`).
4. **Job Deduplication, Recovery & Immutability**:
   - Duplicate `POST /run` with identical parameters attaches to the same `raster_<plan_key>` job.
   - Simulating restart mid-run preserves already-written `ndsi_<day>.tif` COGs and completes remaining dates.
   - Saving `continuous`, `classified` (custom breaks + labels + grey NoData), and `snow_mask` (`NDSI ≥ 0.40`) legends updates `style_versions` and rendered `256×256` PNG tiles while the SHA-256 checksum of `ndsi_<day>.tif` on disk remains **byte-for-byte identical**.
5. **Share-Link Security & Live Lifecycle**:
   - `GET /api/thematic-maps/shared/{share_id}` NEVER contains `"id"` (`edit_id`), returns `"access": "read_only"`, works across `DRAFT` → `RUNNING` → `COMPLETED` → `FAILED`, and reflects subsequent legend edits at the same URL.
   - Attempting `PUT /api/thematic-maps/edit/{share_id}/legend` returns `404`.

---

## 3. Provider-Dependent Integration Checks (Opt-In Network Tests)

Run explicitly when internet access to AWS Earth Search / Planetary Computer is available:

```bash
# Live Sentinel-2 L2A STAC discovery & SAS token checks
.venv/bin/pytest tests/test_thematic_ndsi.py -v -m "live_provider"
```

### Expected Verified Outcomes (Live Provider)
- `POST /api/thematic-maps/edit/{id}/discover` for Leh/Ladakh (`[77.4, 34.1, 77.6, 34.25]`) over a winter 2025/2026 date range returns real `sentinel-2-c1-l2a` footprints, acquisition dates, `eo:cloud_cover`, and `raster:bands` scale/offset metadata.
- Planetary Computer SAS token lookup respects TTL and refreshes expired tokens cleanly.
- Acquiring a single live scene populates `data/downloads/_ndsi_cache/sentinel-2-c1-l2a/...`, registers `Dataset`/`Asset`, and a second run over the same AOI/dates classifies as `complete_local` with zero new downloads.

---

## 4. End-to-End Ladakh Interactive Acceptance Scenario

Use this walkthrough to validate the complete UI + backend flow manually in a browser at `http://127.0.0.1:9009/ask`:

1. **Conversational Trigger & Left-Map / Right-Chat Layout**:
   - Open `/ask` and type **`Create an NDSI map`**.
   - **Verify**: Left-hand interactive map workspace opens immediately; right-hand chat asks only for the missing inputs (date range and AOI); no external LLM key is required.
2. **Draw Ladakh AOI & Edit Before Processing**:
   - Click **Polygon** on the left-hand map, navigate to Leh / Ladakh (approx. `77.4°E–77.6°E, 34.1°N–34.25°N`), draw a polygon, and drag one vertex using the active modify handles to refine the boundary.
   - **Verify**: Polygon renders immediately on the left-hand map, map zooms to fit, and geodesic area (`km²`) is displayed.
   - *(Optional upload check)*: Upload a zipped shapefile or GeoJSON for Ladakh and verify immediate display; upload an invalid `.zip` missing `.prj` and verify an actionable error appears while the selected date range remains intact.
3. **Date Range & Local-First Discovery Preview**:
   - Enter a user-selected date range (e.g., a 15–30 day winter window with known local fixture or live Sentinel-2 coverage).
   - **Verify**: Discovery preview reports coverage status (`Complete Local` when local bands exist, or `Partial Local` / `Downloadable`), lists acquisition dates, shows scene footprints on the map, and displays cloud cover %.
   - Confirm default mode is **Daily Mosaics** (dated scenes with time selector).
4. **Launch Processing & Copy Live Share Link Mid-Run**:
   - Click **Calculate NDSI**.
   - **Verify**: Right-hand chat displays live stage progression (`Validating` → `Discovering` → `Acquiring` [skipped if local] → `Processing` → `Publishing`).
   - **While the job is running**, click **Share link**, copy `/maps/<share_id>`, and open it in a second browser tab/window.
   - **Verify**: The second tab displays the saved Ladakh AOI and live running stage in read-only mode (no draw/upload/edit controls, no empty left Tools rail).
5. **Page Refresh Recovery & Completion Verification**:
   - Refresh the primary `/ask` browser tab mid-run or right after completion.
   - **Verify**: Active conversation, left-hand NDSI map, AOI, job status/progress, and completed thematic layer restore automatically.
   - **Verify** the second (shared) tab automatically transitions to display the completed NDSI thematic layer on the **same link** without creating a new URL.
6. **Pixel Inspection & Provenance Check**:
   - Click a bright snow-covered pixel and a bare valley pixel inside the Ladakh AOI.
   - **Verify**: Valid numeric NDSI values in `[-1, 1]` and plain-language labels display (and cloud-masked areas report `NoData`); HUD shows acquisition date, product (`Sentinel-2 L2A C1`), and processing resolution (`20 m`).
7. **Legend Editing Without Recomputation & Live Share Reflection**:
   - Record the file modification time / SHA-256 of the generated `ndsi_<date>.tif` under `data/processed/workflows/<plan_key>/`.
   - Open **Edit Legend**, switch to **Classified** (or **Threshold Snow Mask** at `NDSI ≥ 0.40`), customize colors/labels and set NoData tint, and save.
   - **Verify**: Both the left-hand map and legend update in `< 2 s`, the on-disk numeric `ndsi_<date>.tif` checksum is **unchanged**, and the already-open shared tab reflects the updated legend automatically (still read-only).
8. **Local Reuse Verification**:
   - Unlock selection, adjust AOI slightly within the same Ladakh Sentinel-2 granule footprint for the same dates, and run **Check Imagery** / **Calculate NDSI**.
   - **Verify**: Discovery reports **`Complete Local`**, skips the acquisition download stage, and computes the clipped NDSI raster directly from locally cached bands.
