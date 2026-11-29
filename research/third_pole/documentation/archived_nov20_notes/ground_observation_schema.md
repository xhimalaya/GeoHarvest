# Ground observation schema

Proposed design for the Hydrology & Ground Observations module

The first intake supports station metadata and, in M2, provider-delivered daily hydrology CSVs. The same source, station, channel and batch model can later accept AWS and higher-frequency readings. Keep each delivered file unmodified and make it possible to trace each imported value, review decision and derived result to a source row.

## Station and channel registry

| Record | Proposed fields and constraints |
| --- | --- |
| `research_stations` | Internal `station_id`, `source_id`, original `provider_station_id` unique within the source, `station_name`, type (stream or AWS), `operational_status`, `installation_date`, `waterbody_name`, `stream_class`, location precision/verification state and metadata evidence. Unknown dates, classes and coordinates remain null. |
| Station position and deployment | Preserve original coordinate values and horizontal CRS, elevation in metres with vertical datum and precision where supplied, and normalized WGS84 latitude/longitude. Validate a complete coordinate pair, numeric ranges and date consistency. Record IANA timezone when confirmed, deployment effective interval and a geometry version. The initial station record can hold the current metadata. Add immutable deployment revisions before accepting observation batches so imports survive relocations or metadata corrections. Retain previous basin assignments and their evidence. |
| `research_station_channels` | Station and original provider channel key, label and original unit, canonical parameter when confirmed, sampling frequency, native aggregation and time-label convention, observation method, instrument serial/model where permitted, calibration, maintenance and QA metadata. A declared channel can have an unresolved quantity. Bind each observation to the applicable channel and deployment revision. |
| Catchment association (M5) | Station/deployment, catchment ID and boundary version, effective interval, original point and snapped outlet, snap distance, upstream area, DEM or boundary source, method and review state. Catchment IDs remain unset pending evidence. |

Station coordinates, installation details, water-level benchmarks, station identities and upstream areas require provider confirmation or documented field evidence. An administrative AOI, nearby station or map marker alone cannot establish a catchment assignment. Preserve uncertainty for a gauge near a confluence or mapped divide.

| Canonical hydrology parameter | Example standardized unit | Interpretation required at intake |
| --- | --- | --- |
| `water_level` | m | Stage relative to an identified gauge datum, or water-surface elevation in an explicit vertical reference. Retain datum ID/version, reference type and effective period. A reading with an unspecified datum can be retained subject to QC, with cross-datum and cross-station comparisons blocked until verified. |
| `water_temperature` | °C | Water temperature, including sensor placement and aggregation. Keep original unit, resolution and calibration information. |
| `flow_velocity` | m/s | Speed or signed velocity, with measurement direction and point versus cross-section summary documented. |
| `discharge` | m³/s | Volumetric flow rate. Distinguish directly supplied observations from estimates based on a rating curve or velocity–area method. Store method, uncertainty and curve version/effective interval if applicable. A generic “flow” column stays unresolved until the source confirms the quantity and units. |

A unit conversion applies within one physical quantity. Converting velocity to discharge requires independent cross-section or rating information and an explicit derivation. Rating-curve discharge may be suitable for verification after review of lineage and uncertainty. A provider's derived measurements retain that method in the same way.

## Observation, batch and provenance records

| Record or field group | Proposed contract |
| --- | --- |
| Raw file / `research_ingestion_batches` | Source, original filename, content SHA-256, byte count, raw storage reference, provider delivery/revision and availability evidence, received time and access classification. Track mapping/parser version, encoding/delimiter, status, timestamps and row counts. A content identity can have several intake attempts or a versioned reprocessing run. Retain the raw bytes even if the import fails validation. |
| Observation identity | Stable source-scoped logical key covering station/channel, valid-time support and aggregation, distinguishing instrument variants by channel. Each source revision has an immutable record tied to the batch, row/field reference and original provider record ID when available. Record duplicate evidence separately from the logical observation. |
| Original measurement | Preserve raw date/time label, original parameter and unit labels, value text and parsed nullable numeric value, provider aggregation and QA tokens, raw file and row. Retain the original missing-value sentinel as text while exposing a null numeric value. Capture original timestamp offset or local clock convention when supplied. |
| Time support | Store `observation_date` when the source supplies a daily label, reporting timezone, interval start/end in UTC for aggregates using half-open intervals, or an instant for spot measurements. Record reporting-day boundaries, expected samples/coverage if known, and whether the statistic is a daily mean, minimum, maximum, total, spot value or unknown. Unknown window or timezone goes to review before joining. Store provider release/availability time separately from `ingestion_timestamp`. |
| Quality and corrections | Store normalized status (`valid`, `suspect`, `missing`, `rejected`), provider flag, reason codes, QC rule/version, reviewed status and optional uncertainty. A corrected observation has its own revision ID, supersession link, reason and evidence. Preserve the original revision. |
| Standardized and derived storage | Produce a separate SQL projection or versioned Parquet export with canonical unit/value, conversion and QC versions, eligible observation revision IDs, interval metadata and coverage. Large series can be exported in product/station/year partitions after profiling. Aggregates, gap-filled series, anomalies, derived discharge, and validation pairings each carry an operation and input references. |

Store SQLite timestamps with an explicit UTC convention that survives round trips and carry the original local string and zone separately. Record the provider's release time where supported and flag unknown availability. A local date-only record with a verified provider reporting window can be normalized to that window. A date-only field with an unknown convention stays in review. Keep confirmed sub-daily observations on their original time support when available. Daily series can measure daily responses and trends, while short flash-flood peaks require sufficiently frequent observations.

## CSV ingestion and QC

1. Archive the incoming file under a checksum-based object key in the authorized AWS or hydrology path. Preserve original name and delivery metadata in the batch record. Write through a temporary file and publish atomically after hashing. Reconcile an interrupted file/database commit by checking the hash, ownership and batch status.
2. Use an explicit versioned provider mapping for headers, station IDs, channels, date parsing, units, missing values and quality codes. Reject a structurally unreadable file as a failed batch. For a readable file, quarantine rows with unresolved station/channel identity, parse errors or invalid required fields, preserving file and row references and the reason.
3. Validate type and finite numbers, units and dimensional compatibility, datum applicability, time support, duplicates and provider flags. Use variable and station-specific physical/plausibility, spike, drift and flatline checks when supported. Preserve a valid zero, below-datum stage and other method-consistent signed readings. Suspect values remain inspectable. Exclude rejected rows from analysis and require an explicit QC policy for suspect values.
4. Publish accepted revisions, row outcomes and batch counts in a database transaction. Use unique keys to enforce idempotence on retries and concurrent imports of the same file and mapping. Identical observations delivered in multiple files retain both evidence links. Route conflicting observations for the same logical key to review. A verified provider correction or remapping publishes a new revision and records the reason. A mixed batch reports accepted, missing, suspect and rejected counts with row-level traceability.
5. Provide metadata and observation access through a thesis-local service using scoped endpoints. Enforce provider restrictions on raw files, coordinates, search and derived exports. Apply those same restrictions to any later ATLAS or map integration. Restrict raw paths at the host level and exclude them from general file browsing and catalogue publication. Keep credentials and sensitive payloads out of logs and test fixtures.

## Verification before analysis

- Reopen the archived provider file and compare a small, permissioned sample with parsed rows, units, timestamps, aggregation and missing sentinels. Record reviewer, source revision and discrepancies.
- Confirm the gauge location, deployment and datum or benchmark, and confirm whether flow is velocity or discharge. Obtain curve/method records where relevant. Compare a provider daily statistic with a hand aggregate of higher-frequency readings when available.
- Evaluate daily precipitation, temperature, modeled snowmelt or runoff and upstream snow-cover changes against paired station windows and lags. Retain valid data fractions and uncertainty. Compare gridded runoff depth with catchment-scale discharge only through documented unit/area integration and a routing or lag assumption where needed.

M1 tests registry metadata with synthetic records. M2 exercises the schema with labelled synthetic files before institutional delivery. See the [roadmap](implementation_roadmap.md) for required acceptance cases.
