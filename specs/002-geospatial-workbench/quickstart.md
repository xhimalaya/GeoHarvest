# Verify the baseline and planned workbench

## Checks runnable on this checkout

From the repository root, use the project's Python environment with test and geospatial dependencies installed. These six existing tests exercise the starting points used in the plan. The EE test is deliberately offline. The thematic chat test seeds numeric outputs for publication; the separate render test exercises index calculation.

```bash
run_dir=$(mktemp -d)
export DATABASE_URL="sqlite:///$run_dir/fixtures.db"
export DATA_DIR="$run_dir/data" CATALOG_DIR="$run_dir/catalog" AOIS_DIR="$run_dir/aois"
export GEOHARVEST_GEOSERVER_ENABLED=false
.venv/bin/python -m pytest -p no:cacheprovider -q \
  tests/test_thematic_ndsi.py::test_chat_ndsi_creates_thematic_map_and_per_time_legends \
  tests/test_thematic_ndsi.py::test_render_day_computes_all_spectral_indices_and_samples_points \
  tests/test_raster_workflows.py::test_registry_extension_and_expression_validation \
  tests/test_earthengine_emulator.py::test_local_mode_prebuilt_aoi_helpers_and_projected_raster_clip \
  tests/test_earthengine_emulator.py::test_simulated_gee_mode_ee_geometric_offline \
  tests/test_third_pole_objective_01.py::test_postgis_ddl_and_leakage_guard
```

Observed on 12 December 2026 with isolated SQLite: **6 passed**, with dependency deprecation warnings. These tests cover spectral chat and display, fixture arithmetic, extension of the raster registry, notebook AOI handling and an existing research time-window guard. They do not certify the proposed shared workbench, live provider coverage, forecast skill or read-only authorization.

## Acceptance walkthrough after implementation

Use an isolated deployment with editor and public origins or equivalent enforced roles, a copied pre-migration database containing a legacy NDSI share and a generic raster job, two test publications, and the versioned numeric fixtures in the [registry contract](contracts/registry.md). Record requests, input/output digests, expected numeric results and server-observed authorization outcomes. For the real-data runs, record actual product IDs, QA counts and coverage alongside the fixture results.

1. **AOI and clarification.** Open Ask with the test basin selected. Ask for an NDSI map and provide dates in the next turn. Expect one question for dates, no repeated AOI request, a map on the left and dated progress on the right. Obtain the viewer URL now. Draw, vertex-edit, upload and reuse equivalent AOIs in separate drafts. Reject an invalid edit while retaining the last valid shape and dates.
2. **Coverage and run.** Include an incomplete local stack and expose the missing bands from a controlled provider. Verify partial local coverage and correctly attributed downloadable assets. Submit twice concurrently. Check one logical result binding per draft, verified acquired assets, stage counts and acquisition failure/retry. Interrupt after one date is checkpointed, restart, refresh the page and verify that confirmed output retains its digest.
3. **Numerical checks.** On the registered fixtures inspect the clear NDSI cell (0.5) and a masked cell. For LST expect +4 K for the supported April cell and a missing month when reference support is insufficient. For the DEM fallback expect a 150 m mean over three valid cells. Compare mask exactly and use the tolerances in the registry. Match point values to downloaded rasters and chart rows to tables. Change a legend and verify a different style revision, the same numeric digest and zero new processing jobs.
4. **Independent public reader.** Open the AOI-stage URL with no editor session. At draft, running, failed and published stages, assert the response includes only the authorized projection, that reader writes are denied by the server and that editor state is identical before and after. Cover selection, legend, job control, publication, events and unrelated outputs on a second map. Verify private workspace endpoints and raw job streams require workspace authority. Confirm the original legacy share URL reads from the hardened projection while an authorized editor can still update it. Check the deployed boundary before exposing the link to external readers.
5. **Second live workflow.** Use the same controls for actual NDSI and Leh LST when both have eligible sources. Record LST product/QA, target and reference years, minimum support and input digests. If the gate fails, capture the specific gap and demonstrate surface-height summary on the verified DSM instead. Real inputs must have inspectable provenance for both workflows. Record outstanding LST readiness separately.
6. **Historical and follow-up.** Run the 2000/2018 seasonal snow fixture and assert +30/−30 score points in the two comparable cells, 0.5 km² common area, and 0.25 km² excluded. The fixture classification yields 0.25 km² gained and lost each. Request an unavailable sensor for 2000 and expect an explicit choice. Update dates in the conversation and request monthly values. Verify retention of basin and compatible layers, recomputed coverage, linked views and access to the previous result.
7. **Producer parity.** Use a small georeferenced numeric grid with a known cell and a summary table. Publish from a registered chat operation, a local Python cell and a live EE expression. Inspect equivalent coordinates/grid, units, support and table values via Atlas and independent reader, including after notebook restart. Expired preview-only and simulated results must explain the missing durable evidence. Continued use of `/earthengine`, `/atlas/rasters?job=…`, `/ask` and historical `/maps/{shareId}` is a regression check.
8. **Forecast eligibility.** Exercise both forecast questions with a missing issue-time predictor and a missing approved model. Confirm a named gap and zero numeric forecast publications. A test eligibility card can check route handling with clearly marked fixtures. For a scientific claim require each hazard's own locked evaluation report, ground measurements, baseline comparison and calibration for the requested lead and domain. [Forecast protocol](research.md)

Capture results per milestone as verified, failed or awaiting data. Runtime evidence and deployment measurements belong to the implementation record. The planned routes, fixture expectations and live-data gates above are specifications for that future validation.

## M1 implementation and measured results · 13 December 2026

Ran the six baseline checks on an isolated SQLite database. The working checkout was on main, with local changes. The implementation verification used checkout e695e9d plus the working tree. GeoServer was disabled. Run the affected backend suites with a fresh database and temporary data roots.

```bash
run_dir=$(mktemp -d)
export DATABASE_URL="sqlite:///$run_dir/checks.db" GEOHARVEST_DATA_DIR="$run_dir/data"
export GEOHARVEST_AOIS_DIR="$run_dir/aois" GEOHARVEST_CATALOG_DIR="$run_dir/catalog"
export GEOHARVEST_GEOSERVER_ENABLED=false
.venv/bin/python -m pytest -q tests/test_workbench*.py tests/test_thematic_ndsi.py tests/test_raster_workflows.py tests/test_processing_workspace.py tests/test_earthengine_emulator.py tests/test_third_pole_objective_01.py
(cd frontend && npx --no-install vue-tsc --noEmit && npm run build)
```

**Real data.** In Ask, start a new conversation and enter “Create an NDSI map for this AOI.” Upload a GeoJSON rectangle bounded by 77.500–77.510° E and 34.100–34.110° N. Copy the share URL and open it in a fresh browser profile. Enter `2024-05-28` in chat. Repeat in a new conversation with “Summarize elevation for this basin” and Calculate DSM. These paths were exercised with headless Chrome against the built frontend and an isolated FastAPI service. Both jobs appeared in the Atlas raster workspace. In each run the original viewer URL went from draft to numeric output and retained the result on refresh. Separate HTTP clients checked tiles, point samples, downloads and editor-only job access.

| Verified result | NDSI | Surface height |
| --- | --- | --- |
| Source | S2B_T43SGT_20240528T053112_L2A, B03/B11/SCL | Copernicus_DSM_COG_10_N34_00_E077_00_DEM |
| Support | 2,561 of 2,561 AOI cell centres on a 20 m UTM 43N grid | 1,332 valid native-grid cells, EGM2008 |
| Sample at 77.505° E, 34.105° N | −0.30734816 | 3,370.75 m |
| Basin summary | Mean −0.26288921, range −0.35137820 to −0.10919282 | Mean 3,380.14229 m, range 3,310.41284 to 3,542.34229 m |
| Export SHA-256 | `a38ea646a5cc221f0ab79339302600c5c07263cc8319e1abd9aee8835e938ad7` | `9ceb73a61cec83b311e4f1513275fcc82e3e94bbcab9cc562f207dec58751e16` |

**Offline checks.** The NDSI fixture returned 0.5 for the clear pixel and NoData for the cloud and zero-denominator pixels. The monthly median was 0.2. One band window was already available before submission and retained its modification time. Editing a legend preserved the job ID and exported bytes. After a forced interruption on day two, a second attempt skipped the first verified day and preserved its checksum. Concurrent DSM submissions bound to one job. The DSM fixture gave count 3, mean 150 m and an unchanged masked fourth cell through the public API. The thermal reducer decoded DN 40000 to 285.7208 K, gave +4 K with two qualified reference years and masked the under-supported cell. A separate chat test checked that missing Leh reference data produces a gap response.

The pilot uses a single trusted workspace and one DSM tile. The live Leh LST gate remains open. Its fixture tests the reducer and quality rules. An externally hosted gateway, a production PostGIS upgrade and multi-user ownership were outside this local verification.
