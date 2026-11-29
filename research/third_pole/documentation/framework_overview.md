# Final MSc Thesis Research Framework — Master Specification

## 1. Research Titles
- **Synopsis Title:** *Multi-Modal Seasonal Anomaly Forecasting Across the Earth's Third Pole*
- **Refined Direction Title (Subject to Mentor Approval):** *Physics-Guided Multi-Modal Spatiotemporal Forecasting of Environmental Anomalies and Extreme Events Across the Earth's Third Pole*

## 2. Core Research Specification
| Dimension | Specification |
| :--- | :--- |
| **Initial Study Area** | UT Ladakh (Leh & Kargil districts and upstream escarpment/glacial catchments) |
| **Future Expansion** | Upper Indus Basin and Earth's Third Pole |
| **Historical Analysis Span** | `1990–present` (subject to sensor/reanalysis archive availability) |
| **Historical Ground Observations** | `~5 years` at `~hourly` temporal resolution |
| **Environmental Parameter Universe** | `120` curated physical parameters across `10` families (`Priority 40` initial core) |
| **Initial Target Hazards** | **Snowfall** (ordinary & heavy) and **Flash Floods** (extensible to GLOFs, cloudbursts, landslides, heat/cold waves) |
| **Forecasting Horizon** | **Hourly to 6 months** (short-range exact event timing/intensity; `1–6` month seasonal anomalies & hazard probabilities) |
| **Core Algorithm** | Physics-Guided Spatiotemporal Neural Network + Multi-Agent Environmental Intelligence System |
| **Implementation Platform** | **GeoHarvest** (`research/third_pole/` + PostGIS/SQLite + FastAPI) |
| **Primary Scientific Goal** | Minimize discrepancy between forecasted events and ground observations while answering **What, When, Where, How Intense, Why, and How Reliable** |

## 3. Six Scientific Objectives (`O1`–`O6`)
- **`O1`:** Historical environmental event analysis and physical parameter dependency identification (*Active Phase*)
- **`O2`:** Multi-modal data acquisition, harmonisation, and ground-data integration
- **`O3`:** Spatiotemporal analysis and identification of environmental precursors and lead times
- **`O4`:** Development of a physics-guided spatiotemporal neural network (testing both soft & hard physical constraints)
- **`O5`:** Development of a real-time, dynamically updating forecasting system
- **`O6`:** Ground validation, uncertainty estimation, and comparative assessment against operational models

## 4. Objective 1 Research Questions (`RQ01`–`RQ08`) & Testable Hypotheses (`H1`–`H6`)

### Research Questions
- **`RQ01`:** What environmental conditions lead to snowfall and flash floods in Ladakh?
- **`RQ02`:** Which parameters are necessary, favourable, or unfavourable for an event?
- **`RQ03`:** How do multiple parameters interact with one another?
- **`RQ04`:** How early can environmental precursors be detected (`180d` down to `1h`)?
- **`RQ05`:** Why do similar environmental conditions sometimes produce different outcomes (event vs. near-miss)?
- **`RQ06`:** How do elevation, terrain, and geographical location influence event development?
- **`RQ07`:** Why do existing forecasting models (e.g., archived TIGGE NWP) produce false alarms or miss events?
- **`RQ08`:** Which physical relationships (soft vs. hard constraints) can be incorporated into neural network training?

### Hypotheses to Test
- **`H1`:** Combining multiple interacting environmental parameters provides better predictive skill than analysing individual parameters independently.
- **`H2`:** Ground observations improve the local accuracy of numerical weather forecasts in Ladakh.
- **`H3`:** Environmental precursors exhibit identifiable temporal patterns before certain extreme events.
- **`H4`:** Terrain and atmospheric transport significantly influence the spatial occurrence of snowfall and precipitation.
- **`H5`:** Incorporating appropriate physical constraints improves model generalisation and forecast reliability.
- **`H6`:** Continuously incorporating real-time observations improves short-range forecasting performance.
