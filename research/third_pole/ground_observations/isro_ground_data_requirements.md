# Ground Data & Sensor Metadata Requirements Specification for ISRO / SAC & Partner Networks (`O1-T06`)

> **Research Project:** *Physics-Guided Multi-Modal Spatiotemporal Forecasting of Environmental Anomalies and Extreme Events Across the Earth's Third Pole*  
> **Candidate:** Himalaya Mandal (M.Sc. Remote Sensing & GIS, Dept. of Space Sciences, University of Ladakh)  
> **Target Integration:** GeoHarvest Research Engine & LAMA–VEDAS (SAC, ISRO)

---

## 1. Scientific Justification for Ground Observations
Satellite precipitation (GPM IMERG) and atmospheric reanalyses (ERA5 / ERA5-Land at `9–31 km`) suffer from severe orographic undercatch, valley-floor warm/cold biases, and rain-shadow smoothing across Ladakh's `2,600–5,800 m` elevation gradients. Approximately **5 years of hourly in-situ observations** are required strictly to:
1. Test **Hypothesis H2** (*Ground observations improve local accuracy of numerical weather forecasts in Ladakh*).
2. Establish physically verified ground-truth labels (**Section 2.3**) separating true solid snowfall (`P072`) from wind-drifted snow depth (`P087 -> P025`), and separating flash floods (`P031, P034`) from routine afternoon snowmelt waves.
3. Perform **Objective 6 (`O6`)** ground truth validation and conformal uncertainty calibration.

---

## 2. Requested Automatic Weather Station (AWS) Parameters (ISRO / SAC & Partner Stations)

| Registry ID | Parameter | Preferred Unit | Desired Cadence | Mandatory Sensor & QC Metadata Required |
| :--- | :--- | :--- | :--- | :--- |
| **`P001`** | Air temperature (`2 m`) | `°C` | Hourly (or `15/30 min`) | Radiation shield type, sensor height AGL, missing-value sentinel |
| **`P002` / `P004`** | Relative humidity / Dew-point | `%` / `°C` | Hourly | Sensor saturation behavior below `0 °C` (water vs ice reference) |
| **`P006`** | Barometric station pressure | `hPa` | Hourly | Confirm **raw station-level pressure** (NOT sea-level reduced pressure!) |
| **`P008` / `P009`** | Wind speed & direction (`10 m` or `2–3 m`) | `m/s`, `deg` | Hourly + gust max | Exact anemometer mast height AGL, true-north alignment, riming/icing flags |
| **`P022` / `P023`** | Precipitation intensity & accumulation | `mm` | Hourly (or `15/30 min`) | **CRITICAL:** Specify whether gauge is **heated/weighing** (captures winter snowfall SWE) or **unheated tipping-bucket** (valid only for warm-season liquid rain) |
| **`P025` / `P024`** | Snow depth / Snow pillow SWE (if installed) | `cm` / `mm` | Hourly | Ultrasonic distance-to-ground zero offset & snow-pillow antifreeze calibration |
| **`P035` / `P102` / `P103`** | Downwelling/reflected SW & LW radiation | `W/m²` | Hourly | Pyranometer/pyrgeometer dome heating/cleaning schedule |
| **`P029` / `P030`** | Soil moisture & soil temperature | `m³/m³`, `°C` | Hourly | Exact probe burial depths (`e.g., 5 cm, 15 cm, 30 cm`) & dielectric calibration |

---

## 3. Requested Hydrological / Stream Gauge Parameters

| Registry ID | Parameter | Preferred Unit | Desired Cadence | Mandatory Hydraulic & Datum Metadata Required |
| :--- | :--- | :--- | :--- | :--- |
| **`P032`** | Stream water level (stage) | `m` | Hourly (or `15 min` storm mode) | Gauge zero datum reference, datum shifts/resets after flood scour, local warning/danger stage |
| **`P093`** | Flow velocity | `m/s` | Hourly | Measurement principle (surface radar Doppler vs acoustic/float) & surface-to-mean velocity coefficient |
| **`P031`** | Volumetric stream discharge | `m³/s` | Hourly | **CRITICAL:** State whether directly measured (`A * v`) or rating-curve derived (`Q = a(h - h_0)^b`), plus rating curve validity bounds and cross-section survey dates |
| **`P033`** | Stream water temperature | `°C` | Hourly | Sensor submergence check & icing flags |

---

## 4. Mandatory Station Provenance & Governance Checklist
Before ingesting any institutional file into `tp_ground_stations` and `tp_station_channels`:
1. **Coordinates & Elevation:** Exact WGS84 `(latitude, longitude)` to `>= 4` decimal places, orthometric elevation (`m ASL`), and relocation history.
2. **Time Convention:** Explicit confirmation whether timestamps are **UTC** or **IST (`UTC+05:30`)**, and whether hourly stamps mark interval **start**, **center**, or **end** (vital for aligning against `00:00 UTC` ERA5 and half-hourly GPM IMERG!).
3. **Data Governance & Redistribution:** Confirm access tier (`institutional_restricted`), whether raw station coordinates may appear in thesis figures or must be coarsened/anonymized in WebGIS views, and citation/acknowledgement protocol.
