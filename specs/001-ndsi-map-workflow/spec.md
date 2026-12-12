# Feature Specification: NDSI Thematic Map Workflow

**Feature Branch**: `001-ndsi-map-workflow`

**Created**: 2026-12-11

**Status**: Draft

**Input**: User description: "Add an NDSI workflow to the existing GeoHarvest application. When I ask “Create an NDSI map,” prompt me for a date range and let me draw an AOI on the map or upload a GeoJSON or shapefile. Show the AOI on the left-hand map, retrieve the required imagery, calculate NDSI, and display the result as a thematic layer. Let me edit the legend and share the current map by link at any stage."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Create and View an NDSI Thematic Map from Conversation (Priority: P1)

A geospatial analyst working in GeoHarvest's conversational assistant types "Create an NDSI map" (or a similar creation request). GeoHarvest recognizes the request, opens the NDSI workflow in the left-hand map workspace alongside the conversation, and prompts the user to specify a date range and define an Area of Interest (AOI). The user draws an AOI directly on the left-hand map (as a polygon or rectangle), sees the AOI boundary rendered and framed on the map, enters a start and end date, and runs the calculation. GeoHarvest retrieves the required multispectral satellite imagery, computes the Normalized Difference Snow Index (NDSI) across the AOI while displaying live progress, and overlays the resulting snow-cover thematic layer on the left-hand map clipped to the AOI.

**Why this priority**: This delivers the core end-to-end NDSI value proposition — conversational initiation, interactive AOI and date range capture, imagery retrieval, NDSI computation, and thematic map visualization — and forms a complete, independently usable MVP on its own.

**Independent Test**: Enter "Create an NDSI map" in the GeoHarvest conversational assistant, verify the left-hand NDSI map workspace opens and prompts for a date range and AOI, draw a polygon or rectangle on the left-hand map, enter a valid date range, run the NDSI calculation, and confirm that live progress is shown and the colorized NDSI thematic layer appears clipped to the AOI on the left-hand map.

**Acceptance Scenarios**:

1. **Given** a user is in the GeoHarvest conversational workspace, **When** they enter "Create an NDSI map", **Then** the application opens the NDSI map workflow in the left-hand map panel alongside the conversation and clearly prompts the user to provide a date range and define an AOI (by drawing on the map or uploading a GeoJSON or shapefile).
2. **Given** a user is in the GeoHarvest conversational workspace, **When** they ask an informational question such as "What is NDSI?" or "Explain how NDSI works", **Then** the assistant answers in text without launching the NDSI map workflow.
3. **Given** a user is in the GeoHarvest conversational workspace, **When** they enter "Create an NDSI map for January 2025" (or include explicit start and end dates in their request), **Then** the left-hand NDSI workspace opens with those dates pre-filled and editable while prompting for an AOI.
4. **Given** the left-hand NDSI map workspace is open, **When** the user selects the polygon or rectangle drawing tool and finishes drawing an AOI on the map, **Then** the AOI outline immediately appears on the left-hand map and the map view frames the drawn AOI.
5. **Given** the left-hand NDSI map workspace is open with either a missing AOI, a missing date, or a start date later than the end date, **When** the user attempts to start NDSI calculation, **Then** calculation is prevented and the interface clearly indicates which required input needs correction.
6. **Given** both a valid AOI and a valid date range (start date on or before end date) are set, **When** the user initiates NDSI calculation, **Then** the system retrieves the required cloud-screened green and shortwave infrared (SWIR) satellite imagery, shows live progress updates, computes NDSI values in the range `-1` to `1` clipped to the AOI, and displays the result as a colorized thematic layer on the left-hand map with the AOI boundary remaining visible.
7. **Given** the date range yields multiple acquisition dates or periods with valid imagery, **When** calculation completes, **Then** the user can switch between available dates or periods on the left-hand map, see the thematic layer update for the selected period, view period summary context (date/period label, observed NDSI min/max/mean, scene count), and click any location within the AOI to inspect the pixel's NDSI value (or no-data status).
8. **Given** an NDSI calculation has completed or failed, **When** the user chooses to modify the inputs, **Then** they can adjust the AOI or date range and start a new calculation within the same workflow.

---

### User Story 2 - Define AOI by Uploading a GeoJSON or Shapefile (Priority: P2)

An analyst who already has an authoritative study-area boundary (such as a watershed, glacier basin, or administrative region) initiates the NDSI workflow and uploads either a GeoJSON file or a shapefile instead of drawing manually. GeoHarvest validates the uploaded boundary, converts coordinates if needed, immediately renders and frames the AOI on the left-hand map, and uses that exact boundary for imagery retrieval and NDSI calculation.

**Why this priority**: Real-world snow and cryosphere analyses frequently rely on existing GIS boundaries rather than freehand drawings; supporting both GeoJSON and shapefile uploads makes the NDSI workflow practical for operational remote sensing work.

**Independent Test**: Open an NDSI map workflow, upload a valid GeoJSON polygon file, verify it displays and frames on the left-hand map and runs NDSI calculation; repeat with a valid shapefile (both as a `.zip` archive and as a multi-file upload of component files) including a non-geographic projection, verifying accurate placement on the left-hand map and successful NDSI calculation.

**Acceptance Scenarios**:

1. **Given** the NDSI map workflow is waiting for an AOI, **When** the user uploads a valid GeoJSON file containing a polygon or multipolygon (or a feature collection containing polygonal features), **Then** the AOI boundary renders immediately on the left-hand map, the map zooms to fit the AOI, and the AOI is saved as the active selection.
2. **Given** the NDSI map workflow is waiting for an AOI, **When** the user uploads a valid shapefile as a `.zip` archive (containing `.shp`, `.shx`, `.dbf`, and optional `.prj`) or selects the shapefile component files together, **Then** the system extracts the polygonal boundary, reprojects it to geographic coordinates when a projection definition is present, displays the AOI on the left-hand map, and zooms to fit it.
3. **Given** an uploaded GeoJSON or shapefile AOI is displayed on the left-hand map and a valid date range is entered, **When** the user starts NDSI calculation, **Then** imagery retrieval and NDSI output clipping use the uploaded boundary accurately.
4. **Given** the NDSI map workflow already has a date range set, **When** the user uploads an invalid file (unsupported type, corrupted archive, shapefile missing mandatory `.shp`/`.shx`/`.dbf` files, or file containing only non-polygonal point/line geometries), **Then** the system displays a clear, actionable error message explaining what is wrong while preserving the existing date range and workflow state.

---

### User Story 3 - Edit the Thematic Map Legend (Priority: P3)

While preparing or inspecting an NDSI map, the user wants to emphasize specific snow/ice thresholds or match a publication or operational color scale. The user opens the legend editor from the left-hand map workspace, modifies the legend title, adjusts the minimum and maximum NDSI value bounds, selects a preset color palette or customizes individual color stops, and saves the changes. Both the legend card and the thematic NDSI layer on the map update immediately without re-retrieving imagery or recalculating NDSI.

**Why this priority**: Legend customization is essential for interpreting NDSI layers across diverse terrain and seasons (e.g., emphasizing wet snow vs. dry snow thresholds or highlighting glacier boundaries) and turns raw index outputs into presentation-ready thematic maps.

**Independent Test**: On an NDSI map (both before and after calculation), open the legend editor, change the legend title, set custom min/max NDSI bounds (e.g., `0.0` to `0.8`), select a different palette or custom color stops, save, and verify that the legend display and map thematic colors update immediately without recalculating NDSI and persist after refreshing the page.

**Acceptance Scenarios**:

1. **Given** an NDSI map workspace is open with a thematic legend displayed, **When** the user edits the legend title, numeric minimum and maximum bounds within `[-1, 1]`, or color stops (via preset palettes or custom colors) and saves, **Then** the legend immediately reflects the new title, range, and color gradient.
2. **Given** an NDSI thematic layer is currently displayed on the left-hand map, **When** the user saves legend edits (bounds or colors), **Then** the thematic layer immediately re-renders using the updated color mapping without re-retrieving satellite imagery or recalculating NDSI.
3. **Given** an NDSI map contains multiple acquisition dates or periods, **When** the user chooses to apply a legend edit to a single selected date/period rather than the map-wide default, **Then** only that date/period uses the custom legend while other dates continue using the map default, and the user can later reset that date back to the map default.
4. **Given** the user is editing the legend, **When** they enter invalid inputs (such as a minimum value greater than or equal to the maximum value, bounds outside `[-1, 1]`, an empty title, or fewer than two valid color stops), **Then** the system prevents saving, displays clear validation feedback, and leaves the active legend unchanged.
5. **Given** the user has saved legend customizations, **When** they reload the page or reopen the conversation, **Then** their customized legend title, value bounds, and colors are preserved.

---

### User Story 4 - Share the Current Map by Link at Any Stage (Priority: P4)

At any point in the NDSI workflow — right after opening the draft workspace, after drawing or uploading an AOI, while imagery retrieval and NDSI calculation are still running, after the thematic layer renders, or after customizing the legend — the user wants to share the current map with a colleague or open it in another tab. The user clicks the Share Link action to generate and copy a stable link. Anyone opening that link sees a read-only live view of the map reflecting its current stage, which automatically updates as calculation finishes or the creator edits the legend.

**Why this priority**: Collaborative geospatial analysis requires sharing work-in-progress AOIs, live calculation status, and finished thematic maps effortlessly through a single stable URL without forcing recipients to wait or risking accidental overwrites.

**Independent Test**: Generate and copy the share link at three distinct stages — (a) after defining an AOI before running calculation, (b) while NDSI calculation is actively running, and (c) after completion and legend editing — open the exact same link in a separate browser window at each stage, and confirm it renders a read-only live view faithfully matching the creator's map state and updates automatically without generating a new URL.

**Acceptance Scenarios**:

1. **Given** an NDSI map workflow has been created in the draft stage (with or without an AOI or date range entered yet), **When** the user activates the Share Link control, **Then** the system provides a stable shareable link (and copies it to the clipboard or displays it for copying) without requiring the calculation to have started or finished.
2. **Given** a creator shares the link after defining an AOI and date range (before calculation begins), **When** a recipient opens the link, **Then** the recipient sees a dedicated read-only view displaying the AOI framed on the map, the configured date range (if set), the current draft status, and the legend.
3. **Given** a creator shares the link while imagery retrieval and NDSI calculation are actively in progress, **When** a recipient opens the link, **Then** the recipient sees the AOI, the live calculation progress status, and once calculation completes, the rendered NDSI thematic layer appears automatically without requiring a new link.
4. **Given** a completed NDSI map with customized default or per-date legends, **When** a recipient opens the shared link (or when the creator subsequently updates the legend), **Then** the shared view renders the thematic layer using the creator's active legend configuration, allows switching between available dates/periods and inspecting pixel values, and prevents the recipient from modifying the AOI, date range, calculation parameters, or legend.
5. **Given** a user navigates to a share link whose map identifier does not exist, **When** the page loads, **Then** the application displays a clear "map not found" message with navigation back to GeoHarvest rather than an unhandled error or blank screen.

---

### Edge Cases

- **No imagery available or total cloud cover**: When no multispectral scenes overlap the AOI and date range (or all overlapping pixels are obscured by cloud/invalid masks), the workflow reports a clear, non-technical explanation and suggests widening the date range or adjusting cloud tolerance or AOI.
- **Invalid or inverted date ranges**: When the user enters a start date later than the end date, leaves either date blank, or selects future dates with no imagery, calculation is blocked with clear validation feedback (for inverted/incomplete dates) or reports zero available imagery cleanly (for future ranges).
- **Large AOI or long date range**: When a selected AOI or date range spans a large number of satellite scenes, the system budgets or groups scenes transparently and displays a clear summary of how many scenes and periods are included rather than hanging indefinitely.
- **Self-intersecting, multi-part, or projected uploaded geometries**: Multi-polygon files and boundaries in projected coordinate systems (such as regional metric grid projections) are cleanly transformed into geographic coordinates and displayed; degenerate or invalid geometries are either safely normalized or rejected with a specific error message without discarding the rest of the map state.
- **Upstream imagery failure or interrupted processing**: If imagery retrieval fails or processing encounters an error, the workflow transitions to a clear failed state showing the reason on both the creator's left-hand map and any open shared link, and allows retrying or adjusting inputs without losing the AOI or date range.
- **Replacing the AOI mid-setup**: Drawing a new AOI or uploading a new GeoJSON/shapefile while in draft/editable state replaces the previous AOI cleanly on the left-hand map and reframes the map view.
- **Clipboard access unavailable**: When the user clicks Share Link in a browser context that restricts automatic clipboard writing, the shareable URL is still visibly displayed in a selectable field so the user can copy or open it manually.
- **Persistence across reload**: Refreshing the browser or returning to an earlier conversation restores the associated NDSI map, its AOI, date range, status, computed thematic layers, and saved legend settings.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST recognize conversational requests to create an NDSI map (including "Create an NDSI map" and natural phrasing variations expressing intent to generate, compute, or plot an NDSI map) within GeoHarvest's conversational workspace, while answering purely informational or explanatory questions about NDSI in text without triggering the map workflow.
- **FR-002**: Upon recognizing an NDSI map creation request, the system MUST open an interactive NDSI map workspace in the left-hand map panel alongside the conversation and prompt the user to specify a date range and define an Area of Interest (AOI).
- **FR-003**: When the user's initial conversational request includes an explicit date range or month/year, the system MUST pre-fill the corresponding start and end dates in the NDSI workflow while allowing the user to review and modify them before running calculation.
- **FR-004**: Users MUST be able to define an AOI directly on the left-hand map using interactive polygon or rectangle drawing tools, cancel an in-progress drawing, and redraw to replace the AOI before starting calculation.
- **FR-005**: Users MUST be able to define an AOI by uploading a GeoJSON file or a shapefile (either as a `.zip` archive containing the shapefile dataset or as a multi-file upload of the shapefile components including `.shp`, `.shx`, `.dbf`, and optional `.prj`/`.cpg`).
- **FR-006**: System MUST validate uploaded AOI geometries, convert polygonal geometries from projected coordinate systems into geographic coordinates when projection metadata is provided, immediately render the AOI boundary on the left-hand map, and automatically fit the map view to the AOI extent.
- **FR-007**: Users MUST be able to specify an inclusive start date and end date for the NDSI workflow, and the system MUST validate that both dates are supplied and that the start date is on or before the end date before enabling calculation.
- **FR-008**: Upon initiating NDSI calculation with a valid AOI and date range, the system MUST retrieve cloud-screened multispectral satellite imagery covering the AOI and date range that provides the green and shortwave infrared (SWIR) spectral bands, and MUST display live status and progress feedback throughout discovery, retrieval, and calculation.
- **FR-009**: System MUST calculate Normalized Difference Snow Index values across the AOI using `(Green - SWIR) / (Green + SWIR)` bounded within `[-1, 1]`, masking cloud-obscured and invalid pixels as no-data and clipping the resulting thematic layer to the AOI boundary.
- **FR-010**: System MUST display the calculated NDSI result on the left-hand map as a colorized thematic layer overlaid on the basemap while keeping the AOI boundary visible for spatial reference.
- **FR-011**: When imagery spans multiple acquisition dates or periods within the requested date range, the system MUST provide controls to navigate and switch between available dates/periods on the left-hand map and display per-period summary metadata (period label, observed NDSI min/max/mean values, and contributing scene count).
- **FR-012**: Users MUST be able to inspect the NDSI value at any clicked location on a displayed thematic layer, seeing the numeric NDSI value alongside a plain-language snow/surface label or a clear no-data indication for masked pixels.
- **FR-013**: Users MUST be able to unlock and edit the AOI or date range after a calculation completes or fails and trigger a fresh NDSI calculation within the workflow.
- **FR-014**: System MUST display a thematic legend overlaid on or adjacent to the map showing the legend title, color gradient bar, and numeric NDSI minimum and maximum bounds, initialized with a snow-cover default.
- **FR-015**: Users MUST be able to edit the legend at any stage of the creator workflow — updating the legend title, minimum and maximum NDSI display bounds within `[-1, 1]` (with minimum strictly less than maximum), and color stops (via preset palettes or custom color picks with at least two stops).
- **FR-016**: When multiple acquisition dates or periods are available, users MUST be able to apply legend customizations either to the map-wide default legend or to a specific date/period, and reset any date-specific legend back to the map default.
- **FR-017**: Saving legend edits MUST immediately update both the legend display and the thematic NDSI layer color rendering on the map without re-retrieving imagery or recalculating NDSI, and MUST persist the customized legend across reloads.
- **FR-018**: System MUST provide a Share Link control available at every stage of the workflow (initial draft, after AOI and/or date entry, during active calculation, after completion, and after legend edits) that generates and exposes a stable shareable URL for the current map and copies it when permitted.
- **FR-019**: Opening a shareable link MUST load a dedicated, read-only live view displaying the map's current state — including the AOI boundary (if defined), date range (if set), live status and calculation progress, rendered NDSI thematic layer and period switcher (once available), and active legend — and MUST reflect ongoing calculation progress in real time while open as well as subsequent creator updates at the same link without requiring a new URL.
- **FR-020**: Recipients viewing a shared link MUST be able to pan, zoom, switch available dates/periods, inspect pixel values, and view the legend, while being prevented from editing the AOI, date range, calculation execution, or legend settings.
- **FR-021**: System MUST validate all user inputs and display clear, actionable messages for invalid or non-polygonal GeoJSON/shapefile uploads, missing shapefile components, invalid date ranges, invalid legend bounds/colors, zero usable imagery, calculation errors, and unrecognized share links.
- **FR-022**: System MUST persist each NDSI map session (AOI, date range, status, computed thematic outputs, and legend configurations) so reloading the application, revisiting the conversation, or reopening a share link restores the map state faithfully.

### Key Entities *(include if feature involves data)*

- **NDSI Map Session**: A persistent thematic map instance created from a conversational request; tracks its unique identifier, stable share identifier, current workflow stage (draft, in-progress, completed, failed), active AOI, inclusive date range, calculation progress and error details, discovery summary, computed NDSI thematic outputs, and legend definitions.
- **Area of Interest (AOI)**: A validated polygonal geographic boundary (polygon or multipolygon) created via map drawing or GeoJSON/shapefile upload; defines the spatial bounds for imagery search, NDSI layer clipping, and map framing.
- **Date Range**: An inclusive pair of calendar dates (start date and end date) defining the temporal window for satellite imagery retrieval.
- **NDSI Thematic Output**: The calculated snow-index layer for a single acquisition date or compositing period within the AOI, storing pixel values in `[-1, 1]` (with masked clouds and outside-AOI pixels marked as no-data) alongside period summary statistics (min, max, mean, scene count).
- **Thematic Legend**: Visual color-mapping configuration for an NDSI map, consisting of a title, numeric low/high display bounds within `[-1, 1]`, an ordered list of color stops, and a scope (map-wide default or specific acquisition date/period).
- **Shared Map View**: A read-only live presentation resolved by a map session's stable share identifier, mirroring the session's current AOI, date range, live processing status, thematic layers, and legends without exposing mutation controls.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of explicit NDSI map creation requests (such as "Create an NDSI map") open the left-hand NDSI workspace and prompt for a date range and AOI within 2 seconds, while 100% of informational questions about NDSI are answered in text without opening the workflow.
- **SC-002**: Users can define an AOI (by drawing on the left-hand map or uploading a valid GeoJSON or shapefile), enter a date range, and launch NDSI calculation in under 2 minutes on their first attempt.
- **SC-003**: Valid GeoJSON and shapefile uploads render on the left-hand map and frame the AOI within 3 seconds of file selection, and invalid uploads display an actionable error message within 3 seconds without losing previously entered date range or map settings.
- **SC-004**: Once calculation starts for an AOI and date range with available optical imagery, users see live progress updates within 5 seconds and receive a clipped thematic NDSI layer where 100% of valid pixels fall within `[-1, 1]` and cloud-obscured or outside-AOI areas are cleanly masked as no-data.
- **SC-005**: Saved legend edits (title, NDSI bounds, or color palette/stops) visibly update both the legend and the rendered thematic layer within 2 seconds without triggering imagery re-retrieval or NDSI recalculation, and remain intact after reloading the application.
- **SC-006**: A share link copied at any workflow stage (draft, AOI-selected, in-progress calculation, completed, or post-legend-edit) opens in a separate browser session within 3 seconds in read-only mode, faithfully mirrors the current stage, and automatically reflects subsequent progress and legend edits at the same link.
- **SC-007**: At least 95% of first-time users can complete the entire end-to-end journey — requesting an NDSI map, supplying an AOI and date range, inspecting the thematic layer, editing the legend, and opening a shared link — without external instructions.

## Assumptions

- **Integration with Existing GeoHarvest Workspace**: The NDSI workflow integrates into GeoHarvest's existing conversational assistant workspace where interactive spatial workflows dock on the left-hand side of the conversation, preserving all existing GeoHarvest views and tools without regression.
- **Multispectral Imagery Availability**: Cloud-screened optical satellite imagery providing green and SWIR bands (such as medium-resolution Earth observation surface reflectance archives) is accessible from the GeoHarvest deployment environment during calculation.
- **Access Model for Shared Links**: Consistent with GeoHarvest's current single-workspace deployment model (no multi-tenant user accounts), any recipient who can reach the GeoHarvest application can open a shared link in read-only mode without additional login, while editing controls remain confined to the creator workspace.
- **Shapefile File Requirements**: Standard ESRI shapefiles require at least `.shp`, `.shx`, and `.dbf` files; when `.prj` is included, coordinates are automatically transformed into geographic coordinates, and when `.prj` is omitted, coordinates within valid latitude/longitude bounds are interpreted as geographic coordinates.
- **Scene Budgeting for Wide Queries**: For large AOIs or long date ranges with many overlapping scenes, the system may automatically cap or group scenes (for example, by acquisition period or default cloud-cover threshold) and present a transparent summary to the user so processing remains responsive.
- **Responsive Viewports**: On desktop and tablet screens, the NDSI map docks on the left-hand side beside the conversation; on smaller screens, the layout adapts cleanly so both map and conversation remain accessible.
