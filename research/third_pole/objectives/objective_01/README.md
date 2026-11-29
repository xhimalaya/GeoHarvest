# Objective 1 Execution Tracker (`O1-T01` – `O1-T12`)

**Scientific Objective:** Investigate historical environmental events across Ladakh from `1990` onwards, identify the physical processes and environmental parameter interactions responsible for their occurrence, and establish the three foundational knowledge registries guiding the neural network.

| Task ID | Deliverable | Priority | Implementation Artifact / Module | Status |
| :--- | :--- | :---: | :--- | :---: |
| **`O1-T01`** | Historical environmental event catalogue (Flash floods, GLOFs, Snowfall, Non-event controls + measurable definitions) | First | `event_catalog/*.csv`, `event_catalog/event_definitions.yaml` | Seeded (v1) |
| **`O1-T02`** | Complete `120`-parameter registry (`Priority 40` + `80` extended across `10` families) | First | `parameter_registry/parameters.csv` | Complete (v1) |
| **`O1-T03`** | Physical parameter dependency graph (`103` directed causal edges + hazard subgraphs + RAG cards) | First | `parameter_registry/dependencies.csv`, `physics/dependency_graph.py` | Complete (v1) |
| **`O1-T04`** | Governing physical equations & vectorized calculation / soft-hard residual methods | High | `parameter_registry/equations.csv`, `physics/{thermodynamics,atmospheric,precipitation,cryosphere,hydrology}` | Complete (v1) |
| **`O1-T05`** | Public & institutional data-source inventory with strict issue-time leakage rules | High | `parameter_registry/data_sources.csv` | Complete (v1) |
| **`O1-T06`** | Ground data requirements specification for ISRO / SAC & stream sensor network | High | `ground_observations/isro_ground_data_requirements.md` | Drafted (v1) |
| **`O1-T07`** | Multi-scale historical event reconstruction schedule (`-180d` to `+72h`) & anti-leakage guard | High | `objectives/objective_01/temporal_windows.py` | Complete (v1) |
| **`O1-T08`** | 6 August 2010 Leh flash flood experiment specification & control pairing | High | `experiments/leh_flash_flood_2010/` | Ready for Data Run |
| **`O1-T09`** | Snowfall event case studies (Western Disturbance & pass vs. valley contrast) | High | `event_catalog/snowfall_events.csv` | Next Phase |
| **`O1-T10`** | Event vs. non-event comparative precursor analysis | High | `historical_analysis/` | Next Phase |
| **`O1-T11`** | Preliminary empirical parameter interaction quantification | High | `historical_analysis/` | Next Phase |
| **`O1-T12`** | Objective 1 comprehensive scientific report | Final | `documentation/` | Pending `O1-T08..T11` |
