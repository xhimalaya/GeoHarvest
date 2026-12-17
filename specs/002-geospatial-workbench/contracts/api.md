# Workbench API and Atlas contracts

Proposed version 1 interfaces. Existing URLs stay usable through adapters described in the [repository audit](../repository-audit.md). The authenticated or deployment-protected editor surface and the public share surface have separate route policies. All examples below use illustrative public-safe IDs.

## Conversation and planning

Extend `POST /api/ai/chat/stream` additively with optional `workspace_context` (project, draft and expected revision, active AOI version, selected period and layer IDs, timezone). Resolve all referenced objects in the current workspace on the server. Legacy clients may omit the object. Keep current SSE text and completion handling, including legacy map IDs where applicable. A typed action event carries the following request projection. This example shows a recognized analysis awaiting dates.

```json
{
  "schema_version": 1,
  "request_id": "q12",
  "revision": 2,
  "intent": "analyze",
  "workflow": {"id": "ndsi", "version": "1"},
  "aoi": {"ref": "basin7@3", "origin": "active_selection"},
  "time": {"periods": [], "issue_time": null, "lead_hours": null, "valid_window": null},
  "parameters": {"composite": {"value": "daily", "origin": "workflow_default"}},
  "datasets": [{"role": "reflectance", "status": "candidate", "product": "sentinel-2-c1-l2a"}],
  "layer_refs": [],
  "outputs": ["dated_raster", "point"],
  "unresolved": [{"field": "time.periods", "reason": "missing", "prompt": "Which dates should I use?"}],
  "state": "needs_input",
  "publication": {"share_url": "/maps/view7"}
}
```

Use calendar windows with inclusive user-facing dates, normalized internally to half-open intervals with explicit timezone. Store labelled periods such as reference, comparison and target. Issue time and data availability time are UTC instants. A forecast needs target, unit, lead and accumulation/valid window. A registered method can require more selections (e.g. daytime product, baseline years, quality threshold). For ambiguous choices return typed alternatives with IDs and evidence. An unsupported request returns the unmet operation, product, model or type constraint. It creates no executable plan. Explanations stay in normal chat.

| Proposed editor interface | Payload and effect | Success or failure |
| --- | --- | --- |
| PATCH /api/workbench/requests/{id} | Expected revision and patch of typed slots or selected option. Null explicitly clears a slot. Omitted fields persist. | 200 new revision with unresolved fields. 409 stale revision returns current selection. 422 names invalid field. |
| POST /api/workbench/requests/{id}/coverage | Expected revision. Evaluate each parameter and period against local assets, providers and eligible observations. | 200 assessment, or 202 with scoped progress. Include origin, footprint fractions, missing bands/QA, candidate IDs and availability reasons. Stale assessment requires refresh. |
| POST /api/workbench/requests/{id}/runs | Revision, accepted assessment ID, chosen alternatives and Idempotency-Key. Freeze inputs and compile. | 202 run ref, status URL and publication. Replays return the same binding. 409 for outdated coverage, 422 for incompatible inputs, unavailable model or missing baseline. |
| GET /api/workbench/runs/{id} | Latest state, stage, sequence, attempt, completed/total units, warnings, recoverability, completed periods, editor actions, result refs. | Status is authoritative on reload or lost events. Unknown totals are null. Provider failures carry a retryable reason. |
| POST /api/workbench/runs/{id}/actions | Expected attempt and action (retry or cancel). Enforce editor authority and transition rules. | 202 accepted, 200 if already achieved, 409 if superseded. Retain verified outputs and attempts. |
| POST /api/workbench/previews | Producer type and owned run output, cell artifact handle or EE export handle; selected outputs, units, provenance. Resolve handles and validate each artifact server-side. | 201 preview manifest plus supported interactions. Preview-only layers explain missing numeric materialization or evidence. |
| POST /api/workbench/publications/{id}/versions | Expected revision and validated preview ID, selected layers, tables and charts. Apply the same validator to each producer. | 201 current published version at the stable share URL. Retried publish is idempotent. 422 with per-output reasons if unpublishable. |
| PATCH /api/workbench/publications/{id}/view | Expected revision, viewport, visible layers, selected period or style patch. | 200 new display revision. 409 on conflict. A style update leaves run identity and artifact digests intact. |

Chat runs feed their verified outputs to the preview adapter and auto-publish the result requested by the researcher. Explicitly selected notebook outputs use Preview and Publish. Editor grant is checked on drafts, runs, outputs, publication, and resource references. Error envelope is `{code, message, field?, retryable, details?}`. The public version uses an allowlist of safe details.

## Results and display

Each manifest carries a version, origin (`conversation`, `local_python`, `earth_engine`), actual runtime mode, input identities/checksums, method, versions, processing timestamp, attribution and quality/coverage record. A raster declares numeric asset, CRS, affine transform, dimensions, resolution, band names, units, NoData mask and periods. A table declares schema, row key, units, period and nullable values with reasons. A chart references a table with x/y columns, units, grouping and gap policy. A vector overlay declares CRS, geometry type and attribute schema. Describe which outputs support inspection, export and styling.

| Producer | Preview evidence | Publication requirement |
| --- | --- | --- |
| Chat | Request + job manifest with declared numeric raster(s) and table(s) | Verify committed outputs match the pinned run; bind published version to draft share ID. |
| Local Python | Select an artifact from the producing cell/session; preview a registered file or table with intended AOI, units and cell/input fingerprint | Copy or register immutable, verified bytes in managed storage, validate georeferencing and schema, persist accepted provenance. An unowned path or ambiguous list of recently changed files needs explicit resolution. |
| Earth Engine | Record server-attested live/simulated mode, selected image expression, asset IDs and preview layer; preview tile references may expire | Export the selected live image/table at declared grid, time, bands and units; track export or failure as a job, verify and register managed outputs. Simulated data and preview-only tiles cannot acquire a scientific publication status. |

Atlas requests a 256 × 256 RGBA PNG for an XYZ Web Mercator display tile. Read only the needed numeric window, reproject for display, map values through the declared legend and make masked pixels transparent. Cache by result version, layer, band/period, style digest and XYZ. Clip/out-of-extent tiles are transparent. A point lookup transforms lon/lat to the analysis grid and returns the native band sample, unit, period, QA and NoData/outside reason. Derive statistics and charts from the numeric result or table. Preserve original CRS and metadata in downloads. A dynamic WMS may be an ancillary overlay with attribution; it supplies no implicit numeric values.

## Shared reader

Keep `/maps/{shareId}` as the browser URL. Serve a restricted GET projection at `/api/workbench/shared/{shareId}`, with public subresources under that prefix for `layers/{layer}/tiles/{z}/{x}/{y}.png`, `layers/{layer}/point?lon=…&lat=…&period=…`, declared exports and tables. A share-scoped progress feed or conditional polling uses increasing public revisions. Scope every read to outputs in the publication, including on cache hits. Strip edit handles, job controls, input paths, private turns, notebook code, signed provider secrets and raw exception text. Each viewer may pan or select a date locally. Persisted style or selection changes require editor authority.

On deployments with shared links, expose only the reader route group and its frontend/static assets to unauthenticated viewers. Protect the workspace surface including generic job, conversation and WebSocket endpoints. Bind editor actions to the trusted workspace principal or a separately issued owner grant. Never infer ownership from a row ID previously sent to readers. A compatibility adapter for legacy shares uses the same public projection. If ownership cannot be resolved, retain the public read and require trusted workspace recovery of edit rights. Check authorization directly at the service boundary using two scoped clients before enabling the broader share interface.

## Workspace interaction

| Shared element | Inputs and actions | Visible contract |
| --- | --- | --- |
| AOI and time | Draw, modify, upload, reuse; select one or more role-labelled periods or a forecast time/lead | Map shows boundary and coverage. Conversation acknowledges source and requests only unresolved fields. |
| Progress | Stage + unit counts, attempt, stage evidence, recoverability | Right pane shows discovery, acquisition, processing and publication, partial periods, issues, retry/cancel when authorized. Reload reads persisted state first. |
| Layer and legend | Layer ID, visible flag, selected period, continuous/classified scale and period override | Left map and legend agree on product, period, unit, NoData and style version. Dates and scientific thresholds are distinct controls. |
| Charts and tables | Column schema, units, quality/support, selected row or period | Select a chart point/table row to activate the matching map period. Missing values render as gaps. |
| Point inspection | Layer/period and map click | Coordinates, native sample, units, QA and provenance are consistent in editor and viewer. |
| Share | Publication ID, current read URL and revision | Copy a link as soon as the AOI is accepted. A fresh reader follows updates and can inspect permitted data throughout the lifecycle. |

## M1 workspace access and recovery

The FastAPI deployment uses HTTP Basic authentication for one trusted editor workspace. Sign in as `workspace`. An operator can set `GEOHARVEST_EDITOR_PASSWORD` or retrieve the generated password from `credentials/workspace-password` inside the configured data directory. Creation is atomic and the file is owner-readable. Grant the operator access to this file through the host. Existing map IDs confer no editor authority. Set the environment value and restart the service to rotate the login. Use HTTPS when the service is accessed over a network.

FastAPI checks browser origin for editor requests and WebSockets. Reverse proxies should preserve the public Host and convey the HTTPS scheme through a trusted proxy configuration. The anonymous surface includes the health check, SPA assets, the shared page and its scoped GET projection, tiles, samples, tables and numeric exports. Share response bodies omit editor IDs, job controls and raw errors. At rollout, check the actual externally routed origin with separate browser profiles as described in the quickstart. The M1 test used two independent clients against a local FastAPI listener serving the built frontend.
