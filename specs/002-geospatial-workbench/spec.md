# GeoHarvest Conversational Geospatial Workbench

**Feature 002** · Planning checkout `main` · 12 December 2026 · Draft for implementation planning

A researcher can start with a question, supply what is missing, see which measurements support an answer and inspect the result in Atlas. NDSI (Normalized Difference Snow Index) is the [first worked example](../001-ndsi-map-workflow/spec.md). The workbench owns the experience common to analyses and forecasts.

## User Scenarios & Testing

### 1. Make a dated NDSI map of the selected basin · P1

A researcher opens Ask with a basin already selected and types “Create an NDSI map for this AOI.” This is the shortest useful path from a question to a shareable measurement.

- With the basin selected and dates absent, show the basin on the left and ask for dates on the right. After the researcher supplies dates, show usable local imagery, obtainable imagery and gaps by period. A partial answer updates only the supplied fields.
- From the selected basin onward, the same viewer link opens in a fresh browser. Run the analysis, reopen after a refresh, choose a result date, inspect a pixel and change its legend. A viewer can see published changes and inspect values. Only the editor can persist changes.
- Independent test — give one clear acquisition, one cloudy acquisition and a known pair of reflectances. The reader can identify the date, index value, units, cloud gap and source scenes.

### 2. Explain monthly surface temperature anomalies over Leh · P1

“Plot monthly land surface temperature anomalies over Leh” needs a reference climate and a series, exercising different choices from a spectral index.

- Given multiple interpretations of Leh, resolve the boundary with the researcher. Confirm target months, surface temperature product, day/night choice, reference years, aggregation and units when they cannot be determined. Reuse a compatible selected boundary or temperature layer.
- Given usable observations and a compatible reference, return monthly anomalies with a chart, underlying table and linked map. Selecting a month updates inspection, sample counts and reference details. A missing month appears as a gap with a reason.
- Independent test — provide a temperature fixture with a known same-month difference and one missing reference month. The chart, table and sampled map agree for the supported cell and period. Without a suitable reference, identify the missing evidence before offering a real anomaly result.

### 3. Compare historical snow and refine the analysis · P2

“Compare snow cover in this basin between 2000 and 2018” requires comparable time windows and coverage. Two years alone leave season and aggregation ambiguous.

- With equivalent seasonal windows confirmed, show available products in each period, resolution, quality and common observed area. Return gain, loss, stable classes, unknown area and area statistics with their denominator. Explain how the chosen snow definition affects those totals.
- With a requested sensor unavailable in 2000, show which period it cannot cover. Offer a documented comparable source or a change of period. With no comparable baseline, report the gap and stop before computing change.
- Independent test — start with a saved two-period result. “Use the same basin, change the dates, and show monthly values” retains the basin and compatible layers, asks for any missing new dates, recomputes coverage, and preserves the previous result.

### 4. Publish from a Python or Earth Engine session · P2

A researcher who already has a calculation can bring its outputs to colleagues through Atlas.

- Given a completed local Python calculation with a numeric raster and statistics, preview it, publish its selected layer and table, and reopen the share link after closing the notebook.
- Given a Google Earth Engine calculation, show the preview and source mode. A completed, verifiable numeric export supports durable publication and point inspection. An expired preview or a simulated run identifies the missing export or live source.
- Independent test — publish equivalent small outputs from each entry point and from chat. Readers can identify the source, sample the same value, select the associated table and open the stable viewer in all three cases.

### 5. Ask for snowfall expected in a basin · P3, research

“How much snowfall is expected in this area?” is a forecast. Resolve the issue time, lead, accumulation interval and whether the requested quantity is fresh depth or water equivalent.

- With confirmed observations, a model validated for that target and lead, and predictors available at issue time, return the amount with units, valid window, uncertainty and evaluation evidence.
- Independent test — remove the validated model or one required predictor. The answer names what is missing. An index map or exploratory model score cannot satisfy the forecast request.

### 6. Ask for flash-flood risk in a catchment · P3, research

A hydrologist requests the probability of exceeding an agreed flood threshold at a particular outlet and time.

- Confirm outlet, event definition and horizon. Given independently validated flood predictors, observations, model and probability calibration, display the event probability with uncertainty and the supporting catchment.
- Independent test — make a validated snowfall model available but omit the outlet's verified flood threshold or observations. The workbench identifies the flood-specific gap and withholds the probability.

### Edge cases

An invalid boundary edit preserves the last valid selection. Disjoint coverage, unreadable assets, missing quality bands, provider outages and entirely masked pixels produce distinguishable outcomes. Interrupted or repeated requests retain committed work. Asking “what is NDSI?” returns an explanation. A request outside the supported methods receives a reason and an available next choice. Private conversation text and editor access stay outside the public view.

## Requirements

### Functional requirements

| ID | Release obligation | Acceptance evidence |
| --- | --- | --- |
| FR-01 | Distinguish questions, analysis, comparisons and forecasts. Present the intended method, inputs, output types and unresolved choices. | Stories 1–3 and 5–6 route to their own outcome; an unsupported question starts zero runs. |
| FR-02 | Keep the interactive map on the left and conversation, input requests and detailed progress on the right. Support drawing, vertex editing, uploading a GeoJSON or shapefile boundary, and reusing a saved or active AOI. | Each of the four input methods produces the same normalized test boundary. Invalid edits leave dates intact. |
| FR-03 | Reuse relevant project and conversation inputs, including date windows and numeric layers. Allow explicit overrides, show their source, invalidate dependent selections and preserve earlier published results. | Story 3 follow-up changes only the affected draft and its dependent results. |
| FR-04 | For each required measurement show local usable, downloadable, partial or unavailable coverage and unknown coverage during an outage. Show sources, units, dates and quality limitations. Acquire only missing required assets. | Mixed local/remote and incomplete-band cases show the missing band, period and affected coverage. |
| FR-05 | Run a supported method or compatible sequence with visible stage, completed units, total when known, and recoverable failure. Restore progress after reload, support retry and avoid duplicate execution. | Duplicate submit and interruption scenarios finish with one published result for the same inputs. |
| FR-06 | Preserve scientific values and provenance. Provide dated map layers, numeric point inspection, charts, tables, units and per-layer or per-period legends as the method requires. | Stories 1–4 pass known-value tests. Editing a legend preserves pixel values and statistics. |
| FR-07 | Provide a stable live read-only link from AOI selection through processing and publication. Enforce view access on the server. Support existing shared URLs and workflow entry points. | Separate viewer and editor sessions pass read/write and backward compatibility checks. |
| FR-08 | Give conversation, local Python and Earth Engine results the same preview, publication and sharing controls. Record origin, export status and scientific inputs. | Story 4 succeeds after the producer session ends; preview-only outputs are identified. |
| FR-09 | Publish comparable historical results only with matched support or an explicit, accepted harmonization method. Report baseline, denominators and unknown coverage. | Story 3 supports both matched and unavailable baselines. |
| FR-10 | Require target-specific evidence and inputs for forecasts. Record issue and valid times, lead, model version, validation domain, baseline skill and uncertainty. | Stories 5 and 6 exercise both eligible and withheld outputs independently. |

### Key entities

A **workspace** contains the researcher's active AOI, layers and conversation. A **request** records selected values, unresolved questions and the revision they apply to. A **workflow** declares the measurements and method that can answer it. A **coverage assessment** relates those requirements to available observations. A **run** records inputs, progress and processing evidence. A **publication** binds numeric outputs, views and a stable reader link. A **validation record** ties a forecast to observed targets and a permitted domain of use.

## Success Criteria

- **SC-01** On the five supplied requests and the explanatory and unsupported controls, every scripted case reaches the expected method, question or unsupported outcome. Previously supplied compatible fields are requested zero additional times.
- **SC-02** Two distinct analytical workflows each complete the conversation → AOI → coverage → job → inspectable map → viewer journey. For one controlled interruption and two simultaneous identical submissions per workflow, each produces one logical result and recovers its status after refresh.
- **SC-03** In every deterministic fixture, all unmasked sampled values and summary rows match the specified reference within its tolerance. All missing observations carry a reason. Recoloring a map causes zero changes to scientific values.
- **SC-04** For AOI-only, running, completed and failed states, the original viewer URL opens and discloses only the scoped view. Every attempted write from a viewer is denied server-side. Existing shared maps remain readable on their original URLs.
- **SC-05** Three publication origins pass the same readback checks for layer, point, units, lineage and accompanying tabular data. Each simulated or transient-only input is clearly identified before publication.
- **SC-06** Each forecast case with a missing target, validated model, qualified observation or available-at-issue input reports the specific gap. Each eligible research forecast presents uncertainty and its held-out evaluation against a named baseline.

## Assumptions and delivery boundaries

The current working tree contains conversational spectral-index maps, a separate scientific raster workspace and a notebook with local/EE modes. The [repository audit](repository-audit.md) identifies the working boundaries. The first release builds common orchestration, discovery, results, sharing and multi-period analysis. Existing [NDSI planning work](../001-ndsi-map-workflow/plan.md) supplies product-specific science and examples.

The preferred first pair is NDSI and monthly LST anomaly. Real LST delivery depends on numeric surface temperature, quality data and a compatible reference covering Leh. If that evidence is missing, a basin elevation map and elevation statistics from a DEM provide the second real analytical workflow. The LST story remains a release goal with a missing-baseline outcome and fixture coverage. Forecast models, learned language or graph components, observation agreements and skill validation belong to thesis research. A research forecast may be withheld indefinitely if observations or skill are insufficient.
