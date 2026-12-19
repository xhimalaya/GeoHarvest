# AI Observatory retraining

Open **AI Observatory → Training**. Choose snow cover, land surface temperature or both, then choose one or more monthly leads. **Start training** uses those choices and the sync and promotion options. Open **Set up a recurring run** to save a schedule. **Save Schedule** creates a recurring job. A schedule's **Run Now** uses its saved settings and keeps its next recurring time.

## Download selected data

Open **AI Observatory → Data** and choose the download area. Check sources individually or use **Select all**. With a filter applied, **Select visible** changes only the matching rows. Previously selected rows stay selected. Review the count, set **From** and **To**, and press **Download selected** once.

The dates default to January 1 through today. Each selected source gets its own job and generated version in **Downloads**. A source that could not be queued stays selected for retry if still eligible. Check the job status for provider errors after queueing.

- Earth Engine collections require a live connection and produce one median composite per source over the available interval, including both dates.
- Monthly CSV feeds keep records whose time falls inside the interval. Static data and fixed download links return whole files.
- Sources without a working download method need configuration. Catalog metadata alone does not supply observations.

## Inputs

- Live runs read a canonical Zarr v3 monthly cube from `data/cubes/ladakh.zarr` or `GEOHARVEST_AI_CUBE_PATH`. Configure overrides in the server environment or the repository's `.env` and restart the backend. The cube must follow [the cube schema](../src/geoharvest_ai/data/cube.py), with unique elevation-band unit IDs, monthly timestamps and the required coordinates and variables. Supply the 1981–2020 history for the complete research window. Use observations available at each forecast issue.
- **Run demo** appears when the Phase 4 lab cube exists. It uses the selected targets and leads, skips sync and disables promotion. A demo is marked rejected because the promotion gate is closed. Click a completed run ID to see model weights and scores.
- Optional sync applies enabled **prepared monthly CSV** sources to a per-run copy of the cube. Place each file at `data/feeds/<source_id>.csv` or override the directory with `GEOHARVEST_AI_FEED_DIR`. A feed with a preconfigured download URL uses the native download service. Mark the source as a monthly feed, set the cadence to monthly and select **Sync enabled monthly CSV feeds**. A run fails if sync is requested without eligible sources or a selected feed fails. Ordinary raw provider exports remain separate.
- Each CSV must include `time`, `unit_id` and numeric values in canonical physical units. Map canonical variable names to CSV column names in the source editor. The following example uses an illustrative unit ID. Replace it with the exact cube coordinate.

```csv
time,unit_id,snow_cover_pct
2014-01-01,example_band,53.0
```

Prepare temporal aggregation, spatial matching, elevation-band aggregation and release-date alignment upstream. Do not supply point observations or multi-month composite images as band observations. Duplicate or unmatched coordinates, overlapping feed values and sources flagged for further aggregation stop training. A feed updates existing coordinates only. It does not extend or overwrite the base cube. Disabling a source stops future syncs and does not erase historical measurements already present in the cube.

## Validation and promotion

The CPU runner refits five existing experts on rolling origins with 1981–2000 burn-in. It fits one E06 regularized stack per target and lead using verified out-of-fold targets before 2016. It scores the candidate and existing weights on the same forecasts issued from 2016 through the earlier of the cutoff and December 2020. The 2021–2025 blind test is excluded. This is historical model selection. New observations after 2020 cannot change the research fit.

The first comparison uses E05 equal weights. Later comparisons use the latest promoted weights for the exact target and lead set. The gate compares the mean per-task RMSE and CRPS. At least one metric must improve and neither may exceed the permitted regression. Promotion records the winning stacking weights in the Observatory registry. It does not deploy an Atlas service.

The API exposes run history at `GET /api/v1/observatory/retrain/runs` and fitted models at `GET /api/v1/observatory/retrain/runs/{run_id}/model`. Runs retain a cube snapshot, OOF Parquet and metrics under `runs/<run_id>/` beside the Observatory database. Model JSON and promotion decisions are saved in the same SQLite transaction. Earlier simulated scores have no fitted model and never qualify as a champion.

The backend checks enabled schedules every five minutes while running. Monthly schedules use 02:00 UTC on days 1–28. Cron expressions use UTC. Only one run can train per Observatory database. Interrupted runs are marked failed on scheduler startup. Check the run history before retrying.

## Offline verification

```sh
CUDA_VISIBLE_DEVICES="" .venv/bin/pytest -q tests/test_phase25_observatory.py tests/test_phase25_training.py tests/test_phase5.py
```

## Neuron Graph

Open **AI Observatory → Overview**. Select a model score to see its log. **Options** changes the measurement source and lets you pause updates. Select **Neuron graph** for all layers. Select an algorithm to highlight its direct connections, inspect its method and filter the log. Select a target and lead before comparing measurements. The graph shows possible connections. A node displays a measurement only when the selected source recorded one.

The active tab polls every two seconds. Pause freezes automatic refresh. Switching sources or using Refresh requests a fresh reading. A fold or model can take longer than two seconds to finish.

| Measurement source | When scores appear |
|---|---|
| Follow latest run or select a recent run | Five scientific experts publish scores after each rolling fold. E05, E06 and any previous champion publish validation scores after fitting. The final expert rows include E06 weights. The trend excludes these overlapping summaries. With no runs, the default view shows saved lab results. |
| Lab · expert folds | Run `.venv/bin/python scripts/verify_phase04_lab.py` to see the five experts and E01–E04 as folds finish. The window identifies the split. |
| Lab · E01–E09 scores | Run `.venv/bin/python scripts/verify_phase05_lab.py` to see each completed experiment, including E09 interval coverage and physical checks. |
| Saved lab benchmarks | Previously published Phase 4 and 5 holdout tables and audit diagnostics. These may come from separate synthetic experiments. |
| Verified ledger | Monthly errors by target, lead and model version once observations have been verified. Pending forecasts are excluded. |

Lab views read the default `artifacts/phase04_audit` and `artifacts/phase05_audit` folders. Each audit starts a fresh `neuron_events.jsonl` log in its output directory. Custom output paths stay separate. Lab measurements never participate in promotion.

Lower RMSE, MAE and CRPS indicate smaller errors. Higher ACC indicates stronger anomaly correlation. CRPS requires a predictive distribution. Missing measurements appear as dashes. Feature nodes report available input counts at issuance. QC flags, physical violations and graph links are diagnostics. None of these counts measures forecast accuracy.

The read-only endpoint is `GET /api/v1/observatory/neurons`. Use `source=latest`, a run ID from the latest 100 runs, `phase04`, `phase05`, `lab` or `ledger`. For training runs, pass the previous `selected` as `cursor_run` and the last event sequence as `after`. Replace events when `reset` is true. Otherwise append the returned batch of up to 2,000 events.
