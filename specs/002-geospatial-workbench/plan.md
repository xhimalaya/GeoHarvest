# Architecture plan · GeoHarvest Conversational Geospatial Workbench

12 December 2026 · Feature `002-geospatial-workbench` · Checkout `main` · [Feature specification](spec.md)

## Summary

Build the first release around **one path from a resolved question to a published measurement**. Extend Ask and the existing raster job engine. Give each workflow responsibility for its scientific inputs, validation and output types. Give Atlas responsibility for displaying and sharing those outputs. A researcher should be able to inspect the same numeric value in the editor, in a downloaded raster and through a viewer link after the producing session ends.

**First delivery decision.** Prefer NDSI plus a monthly daytime land surface temperature (LST) anomaly over Leh. The catalog describes a Landsat thermal product. The checkout's 141 local Sentinel-2 stacks contain RGB and near infrared, and its one other downloaded TIFF is a Copernicus surface-height tile. No usable local LST observations and monthly reference were identified. Acquire verified green/SWIR/quality inputs for NDSI. Qualify real Landsat temperature, quality and reference coverage before claiming the LST workflow works on Leh. If the LST gate fails, deliver NDSI plus basin elevation statistics on a verified DEM through the same lifecycle. The LST known-answer fixture and real-data readiness check remain in scope. [Local evidence and product gates](research.md)

## Technical context and project structure

Use the existing Python 3.11+ FastAPI/SQLAlchemy backend, Rasterio/GDAL numeric processing, NumPy, local managed artifacts, JobEngine and Vue/TypeScript/OpenLayers frontend. PostgreSQL/PostGIS is the deployment store. SQLite is supported for local validation. The first slice must be testable with offline numeric fixtures, two separate editor/viewer contexts, process restart and no model service. Use current compiler limits for local raster jobs; estimate unbounded requests before submission and offer smaller AOIs or time windows where needed. Current limits and product sampling budgets differ by executor. Record any user-accepted reduction and resulting coverage.

| Design detail | Document |
| --- | --- |
| Actual Ask, catalog, processing, job, Atlas, Python and EE paths; compatibility and permission findings | [Repository audit](repository-audit.md) |
| Data readiness, thesis architecture, snowfall/flood request traces, forecast evaluation | [Research decisions](research.md) |
| Entities, context merge, lifecycle and migration | [Data model](data-model.md) |
| Concrete operation and parameter entries, scientific grid/mask/unit rules and fixtures | [Registry contract](contracts/registry.md) |
| Structured request, API, publication, shared reader and workspace controls | [API and Atlas contracts](contracts/api.md) |
| Reproducible baseline checks and milestone acceptance walkthrough | [Validation guide](quickstart.md) |

Keep implementation in the existing application. Extend `backend/ai/services/` for request resolution and `backend/core/processing/workflows/` for registry, compilation and execution. Add versioned workspace routes alongside `backend/app/api/raster_workflows.py` and `thematic_maps.py`. Adapt `frontend/src/views/AskView.vue` and the existing Atlas components. Forecast experiments belong in `research/third_pole/`. Proposed workbench APIs and data types in this plan describe future interfaces.

## Constitution check

The repository constitution is an unratified template. Pre-design review used the requested compatibility and scientific constraints plus the README's persistence and recovery objective. Post-design review maps those constraints to persisted revision/attempt records, additive readers for legacy data, numeric fixtures, server-side viewer authorization, and target-specific forecast validation. These are implementation acceptance conditions. A design review cannot establish that a deployed server enforces them.

## Architecture

```mermaid
flowchart TD
    A["Ask + current AOI, dates, layers"] --> B["Resolve typed request and slot origins"]
    B --> C{"Required inputs resolved?"}
    C -->|No| D["Ask a focused question"]
    D --> B
    C -->|Yes| E["Select versioned recipe or compose registered operations"]
    E --> F["Check coverage and dependencies"]
    F --> S["Local numeric assets / providers / observations"]
    S --> F
    F -->|Unmet requirement| G["Show gap or ask for a choice"]
    F -->|Eligible| H["Freeze inputs, compile and submit job"]
    T["Research model card + issue-time eligibility"] --> F
    H --> I["Numeric artifacts, tables and provenance"]
    P["Local Python cell output"] --> J["Validate preview manifest"]
    Q["EE expression and verified live export"] --> J
    I --> J
    J --> K["Versioned thematic publication"]
    K --> L["Atlas map, point, chart, table and legend"]
    K --> M["Read-only scoped viewer"]
    H --> N["Persisted progress on right of map"]
```

The baseline runs without learned components. Match action plus target against versioned aliases, distinguish explanations, bind slots to workflow input types, compute required dependency closure and validate the resulting graph. A declared recipe wins when its type and scope match. Otherwise compose a bounded sequence of registered operations whose output ports satisfy the requested types (e.g. clip a selected numeric layer → polygon statistics). Require a unique scientifically admissible plan or ask about the competing meaning, product or aggregation. Reject a missing operator or unsupported unit explicitly. Run forecast eligibility before inference. The encoder, retrieval agents and Ollama can propose choices; the registry and scientific evidence decide what may execute. [Component responsibilities and promotion criteria](research.md)

## Request-to-result trace

| Step | “Create an NDSI map for this AOI” | “Plot monthly land surface temperature anomalies over Leh” |
| --- | --- | --- |
| 1. Resolve intent and slots | Reference the active basin version and draft share ID. Ask only for missing dates. | Resolve the intended Leh boundary, target months, daytime product, reference years, units and requested aggregation. Identify compatible selected layers. |
| 2. Check data | Intersect exact L2A granules and asset footprints with the AOI and dates. Record missing green/SWIR/SCL inputs. A local RGB+NIR stack alone is insufficient. | For each target/reference month, bind numeric daytime ST and QA to the AOI. Show observation counts and coverage. A missing reference month yields a gap. |
| 3. Acquire and run | Transfer only missing verified scene assets. Pin calibrated inputs and mask rules; calculate per-day indices on the registered grid. Record date checkpoints. | Decode and mask, combine unique valid days, compute same-calendar-month reference on comparable support and subtract. Aggregate the common valid area and record count/area per month. |
| 4. Publish and inspect | Commit dated layers and QA, select a date, inspect reflectance-derived index and edit legend. | Commit monthly rasters and a typed table. The chart and point read the same month/version; the map legend identifies a temperature difference. |
| 5. Share and refine | An independent browser follows the AOI-stage URL through publication. Recoloring reuses the numeric result. | “Use the same basin, change the dates, and show monthly values” carries forward the basin, product and compatible reference. Recheck windows and make a new result version; the old result remains inspectable. |

On the DEM fallback, the time selector is inapplicable. Resolve one AOI and surface-height asset, clip on its native grid, publish the numeric layer and table, and run the same submit/recovery/point/share checks. This exercises a materially different product and output without inventing a temperature series.

## Workflow capability matrix

| Capability | Verified starting point | Release or research deliverable | Blocking evidence |
| --- | --- | --- | --- |
| NDSI by date | Working index intent, spectral runner, dated layers, sample, export and legend | Shared lifecycle with reusable coverage/progress and registered NDSI science | Complete calibrated bands, QA and AOI coverage |
| Basin elevation summary | Readable DSM; local DAG and polygon statistics | M1 contingency with numeric surface-height map and statistics | Product identity, vertical meaning/units, void policy, intersecting AOI |
| LST anomaly | Thermal product entry, local DAG, display overlays | M1 preferred analytic; monthly typed series, numeric raster and common valid support | QA-qualified target dates and matching reference years |
| Historical snow change | Snow products/protocol in research, single-period spectral worker | M2 comparable periods, classified change and area table | Matched temporal/spatial support, approved class rule and QA |
| Python publication | Local notebook descriptors, files and vector preview | Durable selected output in common Atlas preview/publication | Managed numeric bytes or typed table, grid, lineage |
| EE publication | Cloud preview, notebook and export code; simulated mode also exists | Export actual live expression and publish via same contract | Authenticated live export, checked data, source identity |
| Snowfall | Parameter graph and experimental intelligence view | Research only; accumulation distribution for declared unit and lead | Issue-time inputs, confirmed snowfall measurements, validated model and uncertainty |
| Flash flood | Hazard graph, event/station schema and research cases | Research only; outlet threshold-crossing probability | Confirmed station, threshold/datum, event labels, flood-specific model and calibration |

## Ordered delivery milestones

Each exit is an independently demonstrable increment. The dependencies, file references and gates here are intended for subsequent task generation.

### 1. Two analytical workflows from chat to a shared result

**Dependencies and decisions.** Choose an intersecting pilot basin. Inspect and verify an NDSI scene with green, SWIR1 and SCL. In parallel qualify Landsat 8 C2 L2SP numeric/QA samples and a versioned same-calendar-month baseline for Leh. Record days, years and usable area, selected reference period and thresholds. Decide the second real-data case by that evidence. For the fallback confirm DSM product metadata, datum, units and void handling. Fixtures prove arithmetic separately from real coverage.

**Reuse and change.** Start with the public serializer in `backend/app/api/thematic_maps.py` and scoped delivery in `backend/app/api/ws.py`. Separate editor identity and public IDs and secure legacy routes before enabling the new viewer. Extend `backend/ai/services/map_intent.py`, `chat_service.py`, `backend/core/processing/workflows/{operators,plan,jobs,engine,ndsi}.py`, `backend/core/download/engine.py` and `backend/core/recovery/manager.py` for request patches, strict coverage, registered workflows, idempotent jobs and verified work-unit resume. Add public-safe publication and typed status/manifest adapters. In `AskView.vue`, `NdsiMap.vue`, `SharedThematicMapView.vue` and `harvestStore.ts`, extract common AOI, time, progress, layer, table, chart, point, share and legend controls. Retain index-specific parameters in the recipe. Reuse existing thematic routes and `/atlas/rasters` as compatibility entry points.

**Exit.** Show two distinct real-data workflows through the same chat, job, Atlas and early share URL; record input manifests. Display steps and period counts on the right with a persistent map on the left. Both workflows pass the fixture, duplicate-submit, restart, style, scope and read-only checks in the validation guide. Require an actual usable input for each real-data demonstration. An offline fixture is a separate engineering result. Confirm whether public/editor surfaces will use a trusted workspace gateway or application session before enabling external reads. Both must enforce the same server-side boundary.

### 2. Multi-period analysis and context-preserving follow-ups

**Depends on** the first milestone's registry, result and viewer contracts. Reuse `backend/core/processing/workflows/{plan,operators,engine}.py`, `backend/core/satellites/{catalog,bands}.py`, `backend/core/discovery/manager.py` and `frontend/src/views/RasterWorkflowsView.vue`. Add explicit period roles, common-support comparison, a versioned MOD10A1.061 reader and QA policy, transitions/area statistics, linked month/period views and reference invalidation. Complete real-data LST qualification if the M1 fallback was used; delivery of a real Leh anomaly remains gated on its own evidence.

**Decisions and exit.** Agree matched seasonal windows, minimum valid support and classification rule before publishing gain/loss. Establish provider access and actual dates for 2000; if unavailable, ask about alternatives. Demonstrate the paired historical fixture and an unavailable sensor case, changed dates with retained basin, linked chart/map selection and a failed comparison with its denominator and reason. Compare on common spatial and temporal support. Preserve older run versions.

### 3. Common publication from Python and Earth Engine

**Depends on** the first milestone's typed manifests and access boundary. Reuse `frontend/src/views/EarthEngineView.vue`, `backend/app/api/earthengine.py`, `backend/core/earthengine/{emulator,service}.py`, `backend/core/catalog/engine.py` and the existing tile/point readers. Offer Preview and Publish for explicitly selected cell outputs. Add durable artifact handles, runtime attestation, a tracked export of the selected EE expression, a table adapter and optional GeoServer projection after commit. Preserve existing notebook sessions, exports and handoffs from Atlas.

**Decisions and exit.** Select managed export storage and EE quota/size limits for the deployment, with recoverable expired-export handling. Verify exactly the same numeric example through chat, local Python and a real EE export, including inspection after session close. Offline adapter tests may use marked fixtures. A simulated export, stale tile token or untraceable output cannot pass the live publication gate. Retest old map URLs and generic raster entry points.

### 4. Snowfall hindcasts and thesis intelligence evaluation

**Depends on** a versioned parameter graph and registry; scientific publication uses M1–3 contracts. Reuse `research/third_pole/{models.py,physics/dependency_graph.py,objectives/objective_01/temporal_windows.py}`, `backend/intelligence/{neural_rag,decision_maker,gnn_engine}.py` and `backend/ai/providers/ollama.py`. Establish an as-of feature/label archive, deterministic phase-partition/climatology baselines, held-out evaluation and model-card registry. Evaluate geo-adapted encoder, retrieval and explanation separately. A candidate GNN uses locked features and an independently testable model head.

**Decisions and exit.** Confirm accumulation target, station instruments, available-at-issue forecast archive, supported lead/domain and preregistered skill/calibration thresholds. First demonstrate the correct missing-model outcome. Release a forecast only after the independent snowfall evaluation passes, with interval coverage and baseline error by lead. Record a decision to withhold when labels or skill are inadequate. [Forecast evaluation protocol](research.md)

### 5. Flash-flood hindcasts and independent promotion

**Depends on** the shared forecast interface and publication gate. Snowfall skill is independent of flood eligibility. Reuse `research/third_pole/models.py`, `research/third_pole/physics/dependency_graph.py`, `research/third_pole/ground_observations/isro_ground_data_requirements.md` and `backend/intelligence/orchestrator.py`. Register a flood-specific dependency set, threshold and gauge metadata, issue-time rainfall/antecedent series, routing lags, baseline and calibrated event model. Preserve the existing exploratory intelligence view and label its mode.

**Decisions and exit.** Obtain basin–outlet mapping, threshold history, gauge datum, coverage of events and non-events, and rating curve if discharge is the target. Hold out entire storms and catchments for spatial claims. Confirm acceptable detection, false alarms, calibration and lead against persistence/event climatology. Withhold unsupported requests; a supported case names issue time, valid window, outlet, probability, uncertainty and model evidence.

## Decisions inherited from the NDSI plan

Promote AOI correction and reuse, availability by required variable, progress and recovery, numeric rasters plus independent styled tiles, point samples, per-period legends and stable scoped sharing to workbench contracts. Leave the Sentinel-2 collection, band aliases, reflectance calibration, SCL classes, 20 m grid, compositing, snow thresholds, date grouping and index range with the scientific recipe. Expand a single date range into role-labelled periods and forecasts. Generalize a dated spectral raster to a typed raster/table/chart publication. Correct the prior audit's proposed improvements against [the current source trace](repository-audit.md); a proposal in feature 001 is not evidence of an implemented capability.
