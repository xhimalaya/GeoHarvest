# GeoHarvest AI — Architecture Decisions & Master Plan

**Project:** GeoHarvest AI — Multi-Modal Seasonal Anomaly Forecasting Across the Earth's Third Pole  
**Target Domain:** Monthly/seasonal hydrometeorological and cryospheric anomalies across Ladakh sub-regions (`Leh`, `Nubra`, `Zanskar`, `Changthang`) stratified by elevation bands, designed to scale to pan-Third Pole river basins.  
**Workstation Budget:** Dell Precision 3680 — 64 GB RAM, NVIDIA RTX A1000 (8 GB VRAM).

---

## 1. Three-Level Intelligence Hierarchy

GeoHarvest AI separates physical structure, scientific computation, and adaptive meta-learning into three strictly typed, stateless layers:

```mermaid
flowchart TD
    L1["Level 1: Structural Intelligence\nZarr v3 + Xarray Cubes | Upstream Isolation Forest QC\nNetworkX + YAML Physical Ontology | Tigramite PCMCI+ Causal Graph"]
    L2["Level 2: Computational Intelligence\nStateless Parameter Neurons -> 5 Competing Scientific Pathways + Physics-Constrained GNN"]
    L3["Level 3: Meta-Intelligence\nRolling-Origin OOF Hindcasts | Issuance-Time FFORMA Meta-Weighting\nDynamic Graph Ensemble | Ground-Obs Feedback Replay | Conformal Calibration"]
    L4["Phase 6 Shell: GeoHarvest Atlas\nFastAPI Microservices | PostGIS + PGVector | LangGraph + Ollama Qwen (gpu_lease) | Pods"]

    L1 --> L2 --> L3 --> L4
```

### Level 1 — Structural Intelligence (`data/`, `knowledge/`, `causal/`)
- **Multi-Modal Spatiotemporal Cubes (`data/`):** Cloud-optimized local **Zarr v3 + Xarray** cubes indexed by `(time, region_id, elevation_band, variable)` with explicit physical units and missingness/cloud-fraction masks.
- **Upstream Sensor QC (`data/`):** **Isolation Forest** is applied strictly upstream to raw ground station / AWS sensor streams to quarantine malfunctioning gauges—never downstream to suppress real extreme climate anomalies.
- **Spatial Support Matching (`data/`):** Zonal satellite/reanalysis anomalies are never validated directly against single unaggregated point AWS sensors; explicit spatial-support and elevation-band aggregation/matching is enforced.
- **Physical Ontology (`knowledge/`):** Domain-grounded cryosphere–atmosphere–hydrology prior graph stored in declarative **YAML** and loaded into **NetworkX** (encoding elevation lapse-rate coupling, snow-albedo feedback, moisture-transport corridors, and basin connectivity).
- **Rolling-Origin Causal Discovery (`causal/`):** **Tigramite PCMCI+** run strictly on $t \le t_{\text{issue}}$ windows (CPU + 64 GB RAM) to infer lagged teleconnection and cross-variable causal parents constrained by the physical ontology.

### Level 2 — Computational Intelligence (`neurons/`, `experts/`)
Stateless parameter processors (**neurons** in `neurons/`) transform cube slices into typed Pydantic v2 feature contracts consumed by **5 competing scientific pathways** plus the **Physics-Constrained GNN**:

| Pathway / Model | Module Role | Physical & Algorithmic Mechanism | Compute Target |
| :--- | :--- | :--- | :--- |
| **1. Climatology Pathway** | Reference baseline | Expanding-window seasonal climatology, damped persistence, and trend-adjusted anomaly reference (`t <= t_issue`). | CPU (64 GB RAM) |
| **2. Thermodynamic Pathway** | Local energy/cryosphere balance | Lapse-rate temperature–elevation coupling, snow-cover / albedo energy balance, freezing-level and melt-anomaly physics. | CPU (64 GB RAM) |
| **3. Atmospheric Pathway** | Synoptic & teleconnection dynamics | Western Disturbances, 500/200 hPa geopotential/jet indices, moisture flux anomalies via regularized tabular learners (LightGBM/XGBoost/Ridge). | CPU (64 GB RAM) |
| **4. Satellite Pathway (Cloud-Aware Modality Dropout)** | Earth-observation surface state | Multi-sensor optical/thermal/microwave anomalies (NDSI/SCA, LST, albedo, soil moisture) with **cloud-aware modality dropout** so occluded optical bands degrade gracefully instead of injecting biased imputations. | CPU / FP16 GPU (< 4 GB VRAM) |
| **5. Dynamical SEAS5 Pathway** | Numerical seasonal prediction | Bias-corrected, elevation-calibrated ECMWF SEAS5 seasonal reforecast/forecast ensemble anomalies. | CPU (64 GB RAM) |
| **6. Physics-Constrained GNN** | Coupled spatiotemporal-causal neural model | Message-passing graph neural network over `(region, elevation_band)` nodes guided by the NetworkX physical ontology and rolling PCMCI+ causal edges; trained in FP16/BF16 under 4 GB VRAM with automatic CPU fallback. | RTX A1000 FP16/BF16 (< 4 GB VRAM) + CPU fallback |

### Level 3 — Meta-Intelligence (`hindcast/`, `meta/`, `evaluation/`)
- **Expanding-Window Rolling-Origin OOF Hindcast Engine (`hindcast/`):**
  - `1981–2000`: Burn-in window (initial climatology, scalers, and causal graph warm-up).
  - `2001–2020`: Out-of-fold (OOF) rolling-origin meta-training period.
  - `2021–2025`: Untouched blind holdout test set for final benchmark reporting.
- **Issuance-Time Context-Aware Meta-Weighting (`meta/`):** FFORMA-style meta-learner weighting the competing scientific pathways using ONLY issuance-time observables (season, sub-region, elevation band, cloud-modality availability, recent verified skill, synoptic regime).
- **Physics-Constrained Dynamic Graph Ensemble (`meta/`):** Combines pathway forecasts with dynamic causal-graph consistency constraints across sub-regions and elevation bands.
- **Historical Ground-Observation Feedback Replay & Conformal Calibration (`meta/`):** Replays spatially support-matched historical ground observations to update error priors online (strictly $t \le t_{\text{issue}}$) and produces distribution-free calibrated prediction intervals via split/adaptive conformal prediction.

---

## 2. Exact E01–E09 Ablation Benchmark Matrix

Every experiment is evaluated identically on the frozen **2021–2025 blind test window** (with OOF training strictly on **2001–2020** and burn-in on **1981–2000**) across Ladakh sub-regions (`Leh`, `Nubra`, `Zanskar`, `Changthang`) and elevation bands:

| Exp ID | System / Benchmark Variant | Hierarchy Tier | Ablation Hypothesis Tested |
| :--- | :--- | :--- | :--- |
| **E01** | **Random Forest** | Flat ML Baseline | Non-linear tabular baseline without boosting, graph structure, or multi-pathway decomposition. |
| **E02** | **XGBoost** | Flat ML Baseline | Strong gradient-boosted tabular baseline without explicit spatial-causal graph or meta-ensembling. |
| **E03** | **Static GNN** | Single Graph Model | Value of static geographic/elevation-band graph topology alone (no dynamic causal rewiring or physics constraints). |
| **E04** | **Dynamic / Physics-Constrained GNN** | Level 2 Physics GNN | Incremental skill gain from rolling PCMCI+ causal edges + physical ontology constraints over Static GNN (E03). |
| **E05** | **Equal-Weight Ensemble** | Naive Multi-Pathway Fusion | Value of combining the 5 competing scientific pathways + Physics-Constrained GNN with uniform weights. |
| **E06** | **Regularized Statistical Stacking** | Static Meta-Learner | Gain from global regularized linear/convex stacking weights fit on 2001–2020 OOF hindcasts vs. uniform weights (E05). |
| **E07** | **Context-Aware FFORMA Meta-Weighting** | Level 3 Context Meta-Learner | Gain from issuance-time state-dependent weighting (season, elevation band, cloud/modality availability) vs. static stacking (E06). |
| **E08** | **Physics-Constrained Dynamic Graph Ensemble** | Level 3 Graph Meta-Ensemble | Gain from enforcing cross-region/elevation-band physical and causal graph coherence on ensemble fusion vs. independent FFORMA (E07). |
| **E09** | **Full Architecture + Historical Ground-Observation Feedback Replay + Conformal Calibration** | Full Level 1–3 System | End-to-end gain in probabilistic calibration (CRPS, PICP/MPIW coverage, extreme-event tail reliability) from support-matched ground-observation feedback replay and conformal calibration. |

---

## 3. Six-Phase Build Roadmap (Phases 0–6)

| Phase | Scope & Deliverables | Target Modules | Gate Verification |
| :--- | :--- | :--- | :--- |
| **Phase 0** | Workspace foundation, `AGENTS.md`, flat `.agents/rules/*.md`, `phase-gate-verify` skill, ADR master plan, clean `src/geoharvest_ai/` package skeleton, tooling config, bootstrap tests. | `AGENTS.md`, `.agents/`, `docs/`, `src/geoharvest_ai/`, `tests/test_phase0_bootstrap.py` | Rule frontmatter, importability, banned-dep scan, `ruff` + `pytest` pass. |
| **Phase 1** | Strict Pydantic v2 forecast/cube contracts, synthetic & real Zarr v3 + Xarray cube ingestion, elevation-band stratification, spatial support matching, upstream Isolation Forest sensor QC. | `contracts/`, `data/` | Schema round-trip tests, temporal anti-leakage mutation test, spatial support check. |
| **Phase 2** | Stateless parameter processors ("neurons"), YAML + NetworkX Third Pole physical ontology, rolling-origin Tigramite PCMCI+ causal discovery engine. | `neurons/`, `knowledge/`, `causal/` | Statelessness & determinism tests, rolling PCMCI+ future-mutation invariance test. |
| **Phase 3** | Five competing scientific pathways (Climatology, Thermodynamic, Atmospheric, Satellite w/ cloud-aware modality dropout, Dynamical SEAS5) + Static/Physics-Constrained GNN + `gpu_lease` VRAM manager. | `experts/` | CPU-safe synthetic smoke tests, cloud-dropout tests, `gpu_lease` eviction test, < 4 GB FP16 VRAM check. |
| **Phase 4** | Expanding-window rolling-origin OOF hindcast orchestrator (`1981–2000` / `2001–2020` / `2021–2025`), local Parquet + MLflow experiment tracking, E01–E08 benchmark execution harness. | `hindcast/`, `evaluation/` | Full rolling-origin anti-leakage mutation test, blind 2021–2025 holdout lock check. |
| **Phase 5** | Issuance-time FFORMA meta-weighting, Physics-Constrained Dynamic Graph Ensemble, support-matched historical ground-observation feedback replay, conformal calibration (E09), publication diagnostics. | `meta/`, `evaluation/` | Issuance-time-only meta-feature test, conformal coverage verification, E01–E09 ablation table generation. |
| **Phase 6** | **GeoHarvest Atlas** operational shell: FastAPI microservices wrapping stateless contracts, PostgreSQL (PostGIS + PGVector), LangGraph + Ollama Qwen agentic orchestration (`gpu_lease`), Docker/Kubernetes pod templates, integration with existing GeoHarvest platform. | `atlas/`, `deploy/` | Pod contract tests, VRAM eviction integration test (Ollama <-> PyTorch), end-to-end API & container checks. |

---

## 4. Two-Paper Separation Rule

To guarantee scientific reproducibility and prevent infrastructure sprawl from contaminating climate science experiments, the repository strictly enforces the **Two-Paper Separation Rule**:

1. **Paper 1 — Headless Climate Science Engine (Phases 1–5):**
   - Lives exclusively in `src/geoharvest_ai/{contracts,data,neurons,knowledge,causal,experts,hindcast,meta,evaluation}/`.
   - Uses ONLY the lean local scientific stack: **Zarr v3 + Xarray**, **NetworkX + YAML**, **Parquet**, **MLflow**, **Tigramite**, **LightGBM/XGBoost**, and **PyTorch (FP16/BF16)**.
   - Strictly forbids `neo4j`, `pymilvus`, `milvus`, Kubernetes manifests, web routers, or LLM orchestration inside Phases 1–5 modules.
   - Runs completely headless and offline from CLI/pytest to reproduce all E01–E09 results deterministically.

2. **Paper 2 / Operational Shell — GeoHarvest Atlas (Phase 6):**
   - Lives strictly in `src/geoharvest_ai/atlas/` and `deploy/` (bridging cleanly into the existing GeoHarvest v0.2.0 `backend/` + `frontend/` platform).
   - Wraps the frozen, stateless Pydantic v2 contracts from Paper 1 into FastAPI microservices, PostGIS + PGVector persistence, LangGraph + Ollama Qwen narrative/decision agents (arbitrated via `gpu_lease`), and Docker/Kubernetes pod templates.
   - Zero changes to scientific model internals are required when moving from headless Paper 1 evaluation to Phase 6 pod deployment.

---

## 5. Key Architecture Decision Records (ADRs)

### ADR-001: Lean Local Scientific Stack in Phases 1–5
- **Decision:** Use Zarr v3 + Xarray, NetworkX + YAML, Parquet, and local MLflow during Phases 1–5; ban `neo4j`, `pymilvus`, `milvus`, and Kubernetes manifests until Phase 6 (and never adopt Neo4j/Milvus when NetworkX + YAML and Phase 6 PostGIS/PGVector cover all needs).
- **Rationale:** Eliminates heavy multi-service operational overhead on the single 64 GB RAM / 8 GB VRAM workstation and keeps Paper 1 experiments fast, portable, and deterministic.

### ADR-002: RTX A1000 8 GB VRAM Budget & `gpu_lease` Arbitration
- **Decision:** Keep analytical/tabular/causal pipelines on CPU (64 GB RAM), restrict PyTorch GPU training/inference to FP16/BF16 under 4 GB VRAM with automatic CPU fallback, and enforce strict mutual exclusion between Ollama and PyTorch via `gpu_lease`.
- **Rationale:** Prevents CUDA OOM crashes on the 8 GB RTX A1000 while enabling both neural graph modeling and local Qwen reasoning on the same workstation.

### ADR-003: Fixed Rolling-Origin Split & Bit-for-Bit Anti-Leakage Testing
- **Decision:** Lock `1981–2000` (burn-in), `2001–2020` (OOF meta-training), and `2021–2025` (blind test), and mandate automated future-mutation invariance tests on every temporal component.
- **Rationale:** Eliminates subtle climatology, scaler, causal-graph, and meta-learner look-ahead bias that invalidates seasonal climate forecasting benchmarks.

### ADR-004: Upstream Isolation Forest QC & Spatial Support Matching
- **Decision:** Confine Isolation Forest strictly to raw upstream sensor QC and enforce explicit spatial-support aggregation before comparing zonal satellite/reanalysis anomalies against AWS stations.
- **Rationale:** Prevents silently filtering out genuine high-impact cryospheric/hydrometeorological extremes (e.g., anomalous winter snowfall or melt pulses) and avoids point-vs-pixel validation artifacts in complex Ladakh topography.

### ADR-005: Side-by-Side Coexistence with GeoHarvest v0.2.0
- **Decision:** Host `src/geoharvest_ai/` cleanly alongside the existing `backend/`, `frontend/`, and `research/` modules inside the `GeoHarvest` repository, sharing a unified `pyproject.toml` and `.venv` while maintaining strict import isolation (`src/geoharvest_ai/` never imports `backend.*` during Phases 1–5).
- **Rationale:** Preserves all existing GeoHarvest v0.2.0 platform capabilities while providing a clean, decoupled Paper 1 scientific engine ready to plug into GeoHarvest Atlas in Phase 6.
