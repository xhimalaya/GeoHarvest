# GeoHarvest

> **High-Performance Geospatial Data Harvesting, Processing & OGC Publishing Platform (v0.2.0)**  
> *"Everything is a job. Everything is persistent. Everything can resume."*

GeoHarvest is a full-stack geospatial harvesting and analysis platform for Earth observation and remote sensing workflows. It pairs an asynchronous Python backend (FastAPI, PostgreSQL/PostGIS, custom resumable Job & Download Engine, GDAL/Rasterio/Shapely, GeoServer REST manager, and ATLAS AI) with an interactive Vue 3 + TypeScript + OpenLayers + Tailwind CSS + Pinia workspace served on `http://localhost:9009`.

---

## Architecture Overview

```text
                       GeoHarvest Platform (http://localhost:9009)
                                           │
                      Vue 3 + OpenLayers + Pinia SPA (Vite)
                                           │
                        ┌──────────────────┴──────────────────┐
                        │        FastAPI Core Engine          │
                        │   REST API + WebSocket + Static UI  │
                        └──────────────────┬──────────────────┘
                                           │
   ┌──────────────┬────────────┬───────────┼──────────┬──────────────┬────────────┐
   ▼              ▼            ▼           ▼          ▼              ▼            ▼
Discovery        Job       Processing   GeoServer   Catalog        ATLAS AI   Third Pole
 & STAC        Engine     & Workflows    Manager     Engine     (Gemini/Ollama) Research
   │              │            │           │          │              │            │
   ▼              ▼            ▼           ▼          ▼              ▼            ▼
STAC/GEE/    HTTP Range    GDAL /      GeoServer   Local STAC    Chat & Tool   Physics &
SOI/WMS      + Recovery    Rasterio    2.26.2 OGC  + PostGIS     Execution     Events DB
                                      (WMS/WFS/WCS)
```

---

## Key Capabilities

### 1. Interactive Map & Workspace (`/`)
- **Full-Bleed OpenLayers Map with Ambient UI**: YouTube-style center-of-map ambient color sampling dynamically tints the frosted transparent header, footer, and sidebar to match the active map terrain (e.g., highland olive over land, deep blue-teal over ocean).
- **Non-Overlapping Docked Workspace & Compact Sidebar**: A `52px` left icon sidebar organizes workspace panels, spatial tools, and layer toggles, while Discovery, View/Layers & Basemap, Geodesic Distance HUD, Point Telemetry & Weather HUD, and Scenes panels dock cleanly without overlapping each other or the bottom-right View/Compass/Zoom controls.
- **Sky-Blue Local GeoServer Coverage Overlay**: Automatically displays downloaded areas stored in your local GeoServer as translucent sky-blue (`#38BDF8`) polygons on the main map, grouping layers that share identical extents, with hover tooltips, opacity slider, sidebar toggle, and click-to-zoom controls in **View, Layers & Basemap**.
- **AOI & Measurement Tools**: Draw bounding boxes or polygons, upload GeoJSON/KML/WKT boundaries, load the bundled **Ladakh Region** sample (`resources/samples/ladakh.geojson`), compute WGS-84 geodesic area ($\text{km}^2$), and measure multi-leg geodesic distances with bearing.
- **Click-Anywhere Point Telemetry & Weather**: Clicking any point on the map fetches live temperature, precipitation, elevation/altitude, cloud cover, humidity, wind speed, and optical imaging viability alongside exact lat/lon coordinates.

### 2. Multi-Provider Discovery & Persistent Harvesting
- **Data Sources**: AWS Earth Search STAC, Microsoft Planetary Computer STAC (automatic SAS signing), Copernicus Data Space Ecosystem (CDSE), NASA Earthdata, ISRO/Bhuvan, Google Earth Engine (`/earthengine`), OGC WMS servers, and Survey of India Topo Sheets (`/toposheets`).
- **Persistent Job Engine (`/jobs`)**: Concurrency-controlled worker pool with full lifecycle states (`PENDING`, `QUEUED`, `RUNNING`, `PAUSED`, `RETRYING`, `PROCESSING`, `VERIFYING`, `COMPLETED`, `FAILED`, `CANCELLED`), live pause/resume/cancel/restart, and real-time WebSocket progress streaming.
- **Resumable Downloads & Crash Recovery**: Streams chunks into `.part` files, resumes via HTTP `Range` requests on interruption, verifies SHA-256 and byte sizes before atomic rename, retries transient HTTP/network failures with exponential backoff, and automatically recovers interrupted jobs on restart.
- **Storage Estimator**: Estimates raw download size, temporary processing overhead, output size, and safety buffer against available host disk space.

### 3. Geoprocessing & Raster Workflows (`/processing`, `/atlas/rasters`)
- GDAL/Rasterio-backed raster operations: AOI clipping, mosaicking & clipping, band stacking, spectral indices, terrain derivatives (slope, aspect, hillshade, TRI, TPI), reprojection/resampling, raster statistics, and interactive tiled raster workflow pipelines with point inspection and GeoTIFF export.

### 4. Local GeoServer OGC Publishing & WMS Proxy
- **Automatic GeoTIFF Publishing**: Startup sync (`sync_known_downloads`) and harvest completion publish downloaded `.tif`/`.tiff` files into the local GeoServer `geoharvest` workspace via `/external.geotiff`.
- **CRS & Naming Resilience**: Automatically resolves duplicate filenames across subdirectories with unique path-hashed coverage names and generates cached `EPSG:4326` GeoTIFF mirrors in `data/geoserver_files/` for projections GeoTools 32 / GeoServer 2.26 cannot read or advertise natively (such as `EPSG:6933` NSIDC EASE-Grid 2.0 and unnamed MODIS Sinusoidal tiles) while keeping original downloads untouched.
- **WMS Proxy & Custom Color Ramps**: Includes an OGC WMS proxy (`/api/wms/*`) and dynamic SLD color-ramp registration (`/api/geoserver/wms-url`).

### 5. ATLAS AI Assistant & Third Pole Research Engine (`/ask`)
- Conversational geospatial assistant powered by **Google Gemini** or local **Ollama** models discovered directly from the host (`http://host.docker.internal:11434`).
- Dynamic Third Pole research engine (`/api/research/third-pole`) for cataloging data sources, physical parameters, equations, dependency graphs, historical events, station channels, and snowfall/flash-flood physics diagnostics.

---

## Quickstart

### Running with Docker Compose (Recommended)

The Compose stack runs three services:
- **`geoharvest`** (`http://localhost:9009`) — FastAPI backend + compiled Vue 3 frontend + GDAL/Rasterio runtime.
- **`geoharvest-geoserver`** (`http://localhost:8080/geoserver/web`, WMS at `http://localhost:8080/geoserver/wms`) — GeoServer `2.26.2` with CORS enabled.
- **`geoharvest-db`** (`localhost:5433`) — PostgreSQL 16 + PostGIS 3.4 (`postgis/postgis:16-3.4-alpine`).

> **Local Host File Storage:**  
> All downloaded datasets, processed rasters, AOIs, and credentials are saved directly on your host machine via bind mounts:
> - `./data/downloads/` (override with `LOCAL_DOWNLOADS_DIR`)
> - `./data/processed/` (override with `LOCAL_PROCESSED_DIR`)
> - `./data/aois/` and `./data/credentials/`
> - `./data/geoserver_files/` (cached mirrors for custom folders & EPSG:4326 GeoServer compatibility)
> - The `geoharvest` container runs as your local `UID:GID` and mounts `${HOME}` at `/host_home` so the in-app Directory Picker can browse and save to host folders (`~/Downloads`, `~/Desktop`, etc.).

> **Host Ollama Support:**  
> If Ollama is running on your host, Docker Compose connects GeoHarvest to it via `http://host.docker.internal:11434` without starting a duplicate Ollama container. Override with `OLLAMA_BASE_URL` or `OLLAMA_MODEL` in `.env` if needed.

```bash
# 1. Create local environment configuration (optional)
cp .env.example .env

# 2. Build and start all services
docker compose up --build -d

# 3. Follow logs
docker compose logs -f
```

Open **`http://localhost:9009`** in your browser.

To stop the stack:
```bash
docker compose down
```

#### Standalone Docker Run
```bash
docker build -t geoharvest .
docker run -d \
  --name geoharvest \
  -p 9009:9009 \
  -v "$(pwd)/data:/app/data" \
  --env-file .env \
  geoharvest
```

### Local Development Setup

#### Prerequisites
- Python 3.11+ / 3.12+ (with GDAL/PROJ/GEOS installed, managed with `uv` or a virtual environment)
- Node.js 20+ (for frontend builds and Vite dev server)

#### Backend & Unified Launcher
```bash
# Starts FastAPI on http://127.0.0.1:9009 and opens your browser
python3 geoharvest.py
```

#### Frontend Development & Production Build
```bash
# Install dependencies
npm --prefix frontend ci

# Run Vite dev server
npm --prefix frontend run dev

# Type-check and build production bundle (outputs to frontend/dist/)
cd frontend && ./node_modules/.bin/vue-tsc --noEmit && npm run build
```

#### Running Automated Tests
```bash
# Using uv
uv run pytest tests/ -v

# Or using a local test venv
.venv-test/bin/pytest tests/ -v
```

---

## Where Data & Metadata Are Stored

| Store | Location | Contents |
|---|---|---|
| **PostgreSQL / PostGIS** | Docker volume `postgres_data` (`geoharvest-db`, port `5433`) | Structured metadata tables (`jobs`, `downloads`, `datasets`, `assets`, `asset_lineage`, `processing_tasks`, `projects`, `providers`, `geoserver_layers`, `ai_conversations`, `ai_messages`, `tp_*` research tables) and PostGIS views. Falls back to `data/geoharvest.db` (SQLite WAL) when running locally without `DATABASE_URL`. |
| **GeoServer Catalog** | Docker volume `geoserver_data` (`/opt/geoserver_data/workspaces/geoharvest/`) | `coveragestore.xml`, `coverage.xml` (CRS, native & WGS-84 lat/lon bounding boxes, bands, grid dimensions), and `layer.xml` for every published WMS/WCS layer. |
| **Local STAC Catalog** | `./data/catalog/` | STAC 1.0.0 `catalog.json` and `collections/` JSON items written for harvested scenes. |
| **Downloaded Rasters** | `./data/downloads/` (mounted read-only in GeoServer at `/opt/geoserver_data/downloads`) | Raw & stacked GeoTIFFs/COGs (with embedded GeoTIFF CRS, transform, and band headers). |
| **GeoServer Mirrors** | `./data/geoserver_files/` (mounted read-only in GeoServer at `/opt/geoserver_external`) | Hardlinked/copied mirrors for custom destination downloads and cached `EPSG:4326` reprojections for GeoTools-unsupported projections (`EPSG:6933`, unnamed MODIS Sinusoidal). |
| **Processed Outputs** | `./data/processed/` | Clipped, mosaicked, stacked, spectral-index, terrain, and reprojected raster outputs. |
| **Saved AOIs & Credentials** | `./data/aois/`, `./data/credentials/` | Saved AOI boundary GeoJSON files (`aoi_*.geojson`) and local connector credentials. |

---

## Configuration (`.env`)

Copy [`.env.example`](.env.example) to `.env` to customize settings:

| Variable | Default | Purpose |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` | `geouser` / `geopass` / `geoharvest` / `5433` | PostgreSQL/PostGIS credentials and host port |
| `GEOHARVEST_HOST`, `GEOHARVEST_PORT` | `0.0.0.0` / `9009` | Backend bind address and port |
| `GEOSERVER_PORT`, `GEOSERVER_ADMIN_USER`, `GEOSERVER_ADMIN_PASSWORD`, `GEOSERVER_WORKSPACE` | `8080` / `admin` / `geoserver` / `geoharvest` | Local GeoServer port, admin login, and workspace |
| `GEOSERVER_AUTO_PUBLISH` | `true` | Automatically publish completed downloads to GeoServer |
| `LOCAL_DOWNLOADS_DIR`, `LOCAL_PROCESSED_DIR` | `./data/downloads`, `./data/processed` | Host directories for downloads and processed rasters |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | `gemini-3.1-pro-preview` | Optional Gemini API configuration for ATLAS AI |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | `http://host.docker.internal:11434` | Host Ollama endpoint and default local model |
| `GEOHARVEST_CDSE_*`, `GEOHARVEST_EARTHDATA_*`, `GEOHARVEST_ISRO_*`, `GEOHARVEST_EE_PROJECT` | *(empty)* | Optional Earth observation provider credentials |

---

## GeoServer WMS 1.3.0 & Color Ramps

- `GET /api/geoserver/status`: GeoServer connectivity, workspace list, layer count, and WMS endpoint.
- `GET /api/geoserver/layers`: Lists published layers in the `geoharvest` workspace enriched with WGS-84 `bbox`, `qualified_name`, `title`, and `wms_url` (used by the map's sky-blue downloaded coverage overlay).
- `GET /api/geoserver/wms-url`: Builds a WMS 1.3.0 `GetMap` URL for a published layer. Accepts `layer`, `bbox`, `width`, `height`, and optional `crs`, `format`, `transparent`, `name`, `args`, and `styles`.
- `POST /api/geoserver/publish/raster`, `POST /api/geoserver/publish/postgis-table`, `POST /api/geoserver/sync`, `DELETE /api/geoserver/layers/{workspace}/{layer_name}`: Manage raster/vector publishing and synchronization.

Example URL returned by `/api/geoserver/wms-url`:

```text
http://localhost:8080/geoserver/wms?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&FORMAT=image%2Fpng&TRANSPARENT=true&name=Snow%20Melt&layers=geoharvest%3Agh_snow_melt_0123abcd&ARGS=merge_method%3Amax%3Bdataset_id%3AT4S3P1&STYLES=gh_ramp_0123456789ab&PROJECTION=EPSG%3A4326&WIDTH=256&HEIGHT=256&CRS=EPSG%3A4326&BBOX=35.33203125%2C76.11328125%2C35.5078125%2C76.2890625
```

When `styles` is supplied as a `[value:RGBA:value:RGBA:...]` ramp, GeoHarvest registers an equivalent SLD color map in GeoServer and inserts the generated style name into `STYLES`. Named GeoServer styles can also be passed directly. For `EPSG:4326` with WMS 1.3.0, pass `BBOX` in `lat_min,lon_min,lat_max,lon_max` axis order.

---

## Frontend Views

| Route | View | Description |
|---|---|---|
| `/` | Map & Harvest | Full-bleed map, AOI tools, satellite/topo discovery, sky-blue GeoServer coverage overlay, weather telemetry, distance measurement, and scene harvest queue |
| `/processing` | Geoprocessing | Clip, mosaic, stack, spectral index, terrain, reproject/resample, and raster statistics |
| `/earthengine` | Earth Engine | GEE authentication, dataset visualization, GeoTIFF export, and script emulator |
| `/jobs` | Downloads | Live job progress, per-file download status, pause/resume/restart/cancel controls |
| `/files` | File Manager | Local storage browser for downloaded and processed rasters |
| `/catalog` | Catalogue | Local STAC catalog explorer |
| `/toposheets` | Topo Sheets | Survey of India 1:250k and 1:50k sheet grid intersection and acquisition links |
| `/ask` | ATLAS AI | Geospatial AI chat assistant (Gemini / Ollama) |
| `/atlas/rasters` | Raster Workflows | Multi-source raster workflow runner with tiled preview, point inspector, and export |
| `/settings` | Settings | Connectors, provider credentials, and system settings |

---

## API Overview

Interactive OpenAPI documentation is always available at **`http://localhost:9009/docs`**.

- **Core & Health**: `GET /api/health`, `GET /api/system/status`, `WS /api/ws`
- **AOI & CRS**: `POST /api/aoi/validate`, `POST /api/aoi/upload`, `GET /api/aoi/samples/ladakh`, `/api/crs/*`
- **Discovery & Providers**: `GET /api/providers`, `GET /api/satellites`, `/api/sources/*`, `POST /api/search`, `POST /api/storage/estimate`, `/api/credentials/*`
- **Jobs & Catalog**: `POST /api/jobs`, `GET /api/jobs`, `GET /api/jobs/{id}`, `POST /api/jobs/{id}/{pause|resume|restart|cancel}`, `GET /api/catalog/datasets`
- **Weather & Telemetry**: `GET /api/weather/live`, `GET /api/weather/radar-frames`, `GET /api/weather/nasa-gibs`
- **Processing & Raster Workflows**: `/api/processing/{execute|clip|mosaic-clip|stack-bands|spectral-index|terrain|reproject-resample|raster-stats}`, `/api/raster-workflows/*`
- **GeoServer & WMS**: `/api/geoserver/{status|layers|wms-url|publish/raster|publish/postgis-table|sync|harvest/climate|harvest/multi-source}`, `/api/wms/{proxy|presets|parse-url|capabilities|export}`
- **Google Earth Engine**: `/api/earthengine/{status|auth/*|datasets|visualize|export|emulator/*}`
- **ATLAS AI & Research**: `/api/ai/{status|models|configure|conversations|chat|chat/stream|ollama/pull}`, `/api/research/third-pole/*`

---

## Survey of India Topo Sheets

GeoHarvest includes a Survey of India (SOI) Topo Sheets discovery interface at `/toposheets` and endpoints under `/api/toposheets`:

- `GET /api/toposheets/status`: Reports index status, loaded footprint count, and official SOI links.
- `POST /api/toposheets/index/upload`: Accepts a user-supplied GeoJSON FeatureCollection of Polygon/MultiPolygon sheet footprints.
- `POST /api/toposheets/index/generate-standard`: Installs mathematical Survey of India grid footprints (1:250k Degree Sheets & 1:50k OSM sheets) covering India and Ladakh.
- `POST /api/toposheets/search`: Spatial intersection between AOI and sheet footprints.
- `GET /api/toposheets/official-links`: Official SOI Nakshe and Open Series Maps links.

**Acquisition Policy:**  
Survey of India requires government declarations, CAPTCHA, and portal authentication for downloading high-resolution maps. GeoHarvest computes authoritative sheet footprints and numbers according to the official national grid, then provides pre-filled links to official SOI portals for assisted acquisition.

---

## GeoHarvest AI — Multi-Modal Seasonal Anomaly Forecasting Across the Earth's Third Pole

Side-by-side with the GeoHarvest v0.2.0 geospatial platform, this repository hosts **GeoHarvest AI** (`src/geoharvest_ai/`), a headless, pod-ready scientific forecasting engine targeting monthly/seasonal anomalies across Ladakh sub-regions (`Leh`, `Nubra`, `Zanskar`, `Changthang`) and elevation bands, designed to scale to pan-Third Pole basins.

See [`AGENTS.md`](AGENTS.md) for hardware/anti-leakage invariants and [`docs/ARCHITECTURE_DECISIONS.md`](docs/ARCHITECTURE_DECISIONS.md) for the 3-level intelligence hierarchy, E01–E09 ablation benchmark matrix, and Two-Paper separation rule.

### Workspace Layout (GeoHarvest AI)
- `AGENTS.md` — Always-active engineering, hardware (64 GB RAM / RTX A1000 8 GB VRAM), and anti-leakage invariants.
- `.agents/rules/` — Flat, glob-scoped Antigravity governance rules (`anti-leakage.md`, `hardware-vram.md`, `contracts-and-pods.md`).
- `.agents/skills/phase-gate-verify/SKILL.md` — Reusable 5-step phase-gate audit skill.
- `docs/ARCHITECTURE_DECISIONS.md` — Architecture Decision Records, 3-level hierarchy, E01–E09 matrix, and 6-phase roadmap.
- `src/geoharvest_ai/` — Modular Python package (`contracts`, `data`, `neurons`, `knowledge`, `causal`, `experts`, `hindcast`, `meta`, `evaluation`, `atlas`).
- `configs/`, `artifacts/`, `deploy/` — Declarative experiment configs, gitignored local experiment outputs, and Phase 6 deployment templates.
- `tests/test_phase0_bootstrap.py` — Offline Phase 0 workspace, rule-frontmatter, importability, and dependency-hygiene checks.

### Quickstart (GeoHarvest AI Development & Verification)

Using **`uv`** (recommended — matches existing `uv.lock` & `.venv`):
```bash
# Install/sync the package in editable mode with Phase 0 dev tooling
uv pip install --python .venv/bin/python --no-deps -e .
uv pip install --python .venv/bin/python pytest ruff pyyaml mypy

# Run Phase 0 lint and bootstrap tests offline
.venv/bin/ruff check src tests/test_phase0_bootstrap.py
.venv/bin/pytest -v --noconftest tests/test_phase0_bootstrap.py
```

Using standard **`venv` + `pip`**:
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check src tests/test_phase0_bootstrap.py
.venv/bin/pytest -v --noconftest tests/test_phase0_bootstrap.py
```

### Phase 0–6 Build Status

- [x] **Phase 0:** Workspace Foundation, Guardrails, and Verification Harness
- [ ] **Phase 1:** Typed Contracts, Zarr v3/Xarray Data Cubes, Spatial Support Matching & Upstream Sensor QC
- [ ] **Phase 2:** Parameter Neurons, NetworkX + YAML Physical Ontology & Rolling-Origin Tigramite PCMCI+
- [ ] **Phase 3:** 5 Competing Scientific Pathways, Physics-Constrained GNN & `gpu_lease` VRAM Guardrail
- [ ] **Phase 4:** Rolling-Origin OOF Hindcast Harness (`1981–2000` / `2001–2020` / `2021–2025`) & E01–E08 Ablations
- [ ] **Phase 5:** Context-Aware FFORMA Meta-Weighting, Dynamic Graph Fusion, Ground-Obs Feedback Replay & Conformal Calibration (E09)
- [ ] **Phase 6:** GeoHarvest Atlas Shell (FastAPI Microservices, PostGIS + PGVector, LangGraph + Ollama Qwen, Pods)

