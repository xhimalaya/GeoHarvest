# Frontend Component, Store & Interaction Contracts: NDSI Thematic Map Workflow

**Feature**: `001-ndsi-map-workflow`  
**Date**: 2026-12-11  
**Spec**: [spec.md](../spec.md) | **API Contracts**: [api-contracts.md](./api-contracts.md)

---

## 1. Component & Module Ownership Map

| Responsibility | Repository Path | Status | Contract / Role |
|---|---|---|---|
| **Typed Thematic Map & AI Client** | `frontend/src/services/thematicMapsApi.ts` | **[PROPOSED]** | Typed wrappers for `/api/thematic-maps/*` (create, edit/shared state, selection, view-state, discover, run, cancel, reset, legend put/delete, point inspect) and `/api/ai/chat/stream`; replaces raw `fetch()` calls in `AskView.vue` and `NdsiMap.vue`. |
| **Shared Domain Types** | `frontend/src/types/index.ts` | **Extend existing** | Add `ThematicMapState`, `ThematicLegend`, `LegendMode`, `SceneDiscoveryResponse`, `DiscoveryDateGroup`, `DiscoveryScene`, `MapViewportState`, `VisibleLayersState`, `ThematicProgressEvent`, `PixelSample`. |
| **Workspace AOI Store** | `frontend/src/stores/harvestStore.ts` | **Reuse existing** | Single source of truth for active workspace AOI (`currentAoiGeometry`, `activeAoiName`, `aoiAnalysis`, `localStorage['geoharvest_active_aoi']`). `AskView.vue` and `NdsiMap.vue` read and optionally sync drawn/uploaded AOIs with `harvestStore`. |
| **WebSocket Service** | `frontend/src/services/websocket.ts` | **Fix existing** | Clear `setInterval` heartbeat timer inside `onclose` (fixes timer leak across reconnects); deliver `thematic_map_progress` and `thematic_map_legend_updated` events to subscribed components. |
| **App Shell Layout** | `frontend/src/App.vue` | **Fix existing** | Add `'shared-thematic-map'` (and `'raster-workflows'`) to `showToolRail` exclusion (`App.vue:519-521`) so `/maps/:shareId` renders full-width without an empty 60 px `"Tools"` sidebar. |
| **Conversational Workspace & Split Layout** | `frontend/src/views/AskView.vue` | **Extend existing** | Keeps interactive map docked on the **left** (`dockWidthPct`, resizable 35–72%) and conversation + live job progress on the **right**. Sends `active_aoi`/`active_aoi_name`/`active_map_id` in chat requests; persists `?conv=&map=` in URL query for full refresh recovery; renders `NdsiJobProgressCard` inside assistant messages linked to a `map_id`. |
| **Interactive Left-Hand NDSI Map Container** | `frontend/src/components/NdsiMap.vue` | **Refactor & extend existing** | Hosts OpenLayers map (`Satellite`/`Streets` basemaps, AOI vector layer + `Draw` polygon/rectangle + **`Modify` vertex editing before processing**, scene footprint vector layer, 256×256 `XYZ` NDSI tile layer with `?v=<plan8>-<style_hash>`, click-to-inspect pixel crosshair). Connects to `useHarvestStore()` ("Use current map AOI"), `wsService` (with fallback polling only if WS closed), debounced `PATCH .../view-state` persistence, and Share Link banner. Delegates UI subpanels to focused child components below. |
| **Scene Discovery & Quality Preview Panel** | `frontend/src/components/ndsi/NdsiSceneSelector.vue` | **[PROPOSED]** | Displays coverage status pill (`Complete Local`, `Partial Local`, `Downloadable`, `No Matching Imagery`), acquisition dates, cloud cover %, MGRS tile ID, local vs remote badge, band readiness warnings (e.g. local RGB-only stack missing SWIR1/SCL), footprint toggle on map, and per-date / per-scene selection checkboxes (defaulting to dated scenes). |
| **Editable Thematic Legend Panel** | `frontend/src/components/ndsi/NdsiLegendEditor.vue` | **[PROPOSED]** | Edits map-wide default or per-date legend: title, display mode (`Continuous NDSI`, `Classified Breaks`, `Threshold Snow Mask`), palette presets, custom 2–8 hex stops, min/max bounds (`[-1, 1]`), editable class breaks & human labels, snow threshold slider (`0.40` default), and NoData color/opacity/label controls. Inline validation prevents invalid saves; live preview + instant tile refresh on save without recomputation. |
| **Right-Hand Chat Job Progress Card** | `frontend/src/components/ndsi/NdsiJobProgressCard.vue` | **[PROPOSED]** | Rendered inside the right-hand chat thread in `AskView.vue` for each NDSI map message: displays 5-step stage indicator (`Validate` → `Discover` → `Acquire` → `Process` → `Publish`), live % progress, active date counter, `Cancel` / `Retry` buttons, `"Copy live share link"` button, and distinct empty/error guidance (`No imagery found` vs `All pixels cloud-masked`). |
| **Read-Only Shared Live Map View** | `frontend/src/views/SharedThematicMapView.vue` | **Extend existing** | Renders full-bleed read-only `<NdsiMap :map-id="shareId" :shared="true" />` with clear `"Read-only live view — updates automatically as processing completes or legend styles change"` banner, `"Open GeoHarvest AI"` link, and graceful 404 `"Shared map not found"` state. |

---

## 2. Left-Hand Map / Right-Hand Chat Interaction Flow

1. **Prompt Submission (`AskView.vue`)**:
   - User types `"Create an NDSI map"` (with or without dates/place name).
   - `AskView.vue` attaches `harvestStore.currentAoiGeometry` (if present and user has not cleared it) + `harvestStore.activeAoiName` + `activeMapId` (for multi-turn slot-filling) to `POST /api/ai/chat/stream`.
   - On `event: done` with `map_id`, `AskView.vue` opens the left-hand dock with `<NdsiMap :map-id="map_id" />`, updates URL query `?conv=<cid>&map=<mid>`, and displays the assistant message asking **only** for missing inputs alongside `<NdsiJobProgressCard />`.
2. **AOI Capture & Editing Before Processing (`NdsiMap.vue`)**:
   - Four ways to set AOI:
     1. **Draw Polygon / Rectangle**: OpenLayers `Draw` interaction onto `aoiSource`; upon completion, immediately activates OpenLayers `Modify` interaction on `aoiSource` so vertices can be dragged/adjusted prior to processing, validates via `POST /api/aoi/validate`, fits map extent, displays geodesic area (`km²`) and bbox, and persists via `PUT /edit/{id}/selection`.
     2. **Upload GeoJSON / Zipped Shapefile (or multi-file `.shp` + sidecars)**: Submits via `POST /api/aoi/upload` (sending `.shp` as primary `file` automatically even if user multi-selected alphabetically!); on `200`, renders on map, enables `Modify`, fits extent, and saves selection; on `422`, displays inline error banner while keeping existing date range & settings untouched.
     3. **Use Current Map AOI**: One-click button visible whenever `harvestStore.hasAoi` is true (or pre-populated when opened with an active AOI).
     4. **Saved AOI / Ladakh Sample**: Reuses `/api/aoi/saved` and `/api/aoi/samples/ladakh`.
   - **Clear / Redraw** resets AOI only (preserving dates).
3. **Date Range & Partial Correction**:
   - Changing start/end dates validates `start <= end` inline before calling `PUT /edit/{id}/selection` with only `{ start_date, end_date }` — preserving the AOI.
   - Fixing an invalid date range or replacing an invalid AOI file never clears the other valid field.
4. **Scene Discovery & Execution (`NdsiSceneSelector.vue` + `NdsiMap.vue`)**:
   - Once both AOI and date range are valid, clicking **"Check Imagery"** (or auto-triggering debounced discovery) calls `POST /edit/{id}/discover`, plots candidate scene footprints on the left map's `footprintLayer`, and shows local vs. remote coverage, dates, and cloud cover.
   - Clicking **"Calculate NDSI"** calls `POST /edit/{id}/run` (defaulting to dated scenes `composite_mode="daily"`). Both the right-hand `NdsiJobProgressCard` and left-hand map receive live `thematic_map_progress` events over `WS /api/ws`.
5. **Thematic Display, Metadata HUD & Legend Editing (`NdsiMap.vue` + `NdsiLegendEditor.vue`)**:
   - As each date completes, the date chip becomes active; selecting a date updates `XYZ` tile URL to `/api/thematic-maps/shared/{share_id}/tiles/{date}/{z}/{x}/{y}.png?v={plan8}-{style_hash}`, calls `PATCH /edit/{id}/view-state` (debounced) to persist `selected_date`, `viewport`, and `visible_layers`.
   - Persistent metadata bar always displays: **Acquisition Date/Period**, **Product** (`Sentinel-2 L2A C1`), **Processing Resolution** (`20 m`), **Working CRS** (`EPSG:32643`), **Scene Count & Origin** (`Local` / `Remote`), and **Valid / Snow Coverage %**.
   - Opening `NdsiLegendEditor.vue` and saving updates `style_versions[scope]`, instantly swapping the `XYZ` tile source URL `?v=` parameter to invalidate browser tiles and re-render colors without touching the numeric raster.
6. **Live Sharing at Any Stage (`NdsiMap.vue` + `SharedThematicMapView.vue`)**:
   - `"Share link"` button copies `${origin}/maps/${share_id}` (and shows selectable input bar if clipboard API is unavailable) from draft/AOI selection onward.
   - On `/maps/:shareId`, `NdsiMap` runs in `:shared="true"` mode: loads `GET /api/thematic-maps/shared/{share_id}`, subscribes to `WS /api/ws` filtered by `event.share_id === shareId` (with 5 s fallback poll only if WS disconnected), restores persisted `viewport`, `selected_date`, `visible_layers`, and `legends`, hides all mutation controls (`Draw`, `Upload`, `Modify`, `Calculate`, `Cancel`, `Reset`, `Edit Legend`), and dynamically updates as calculation completes or creator saves legend edits.
