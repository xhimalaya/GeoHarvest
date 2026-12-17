---
description: "Core hardware, architecture, and anti-leakage invariants for GeoHarvest AI seasonal anomaly forecasting."
---

# GeoHarvest AI — Core Engineering & Scientific Invariants

This repository hosts both the existing **GeoHarvest v0.2.0** geospatial platform (`backend/`, `frontend/`, `research/`) and the **GeoHarvest AI** multi-modal seasonal anomaly forecasting engine (`src/geoharvest_ai/`). All work on `src/geoharvest_ai/`, `configs/`, `artifacts/`, `deploy/`, and Phase 0–6 deliverables MUST obey the invariants below.

---

## 1. Workstation Hardware Budget
- **Target Workstation:** Dell Precision 3680, **64 GB system RAM**, **NVIDIA RTX A1000 (8 GB VRAM)**.
- **Strict Mutual Exclusion in VRAM:** NEVER hold Ollama (LLM weights) and PyTorch CUDA models in VRAM simultaneously. All GPU handoffs MUST go through an explicit `gpu_lease` eviction mechanism (`keep_alive: 0` unload for Ollama; `torch.cuda.empty_cache()` + `gc.collect()` for PyTorch).
- **CPU-First Analytical Stack:** Run Xarray/Dask cube operations, Tigramite PCMCI+ causal discovery, NetworkX graph operations, and LightGBM/XGBoost models on CPU utilizing the 64 GB system RAM.
- **GPU Precision & Fallback:** Cap PyTorch GPU models (e.g., Physics-Constrained GNN) to **FP16/BF16 mixed precision under 4 GB peak VRAM**, with automatic CPU fallback whenever CUDA is unavailable or VRAM is constrained.

## 2. Lean Stack Invariants (Phases 1–5)
- **Banned Dependencies (Phases 1–5):** Strictly FORBID adding `neo4j`, `pymilvus`, `milvus`, or Kubernetes manifests during Phases 1–5.
- **Approved Local Scientific Stack (Phases 1–5):** Use **Zarr v3 + Xarray**, **NetworkX + YAML** physical ontology, **Parquet**, and local **MLflow** tracking.
- **Two-Paper Separation Rule:**
  - **Phases 1–5 (Paper 1 — Headless Climate Science Engine):** Keep `src/geoharvest_ai/{contracts,data,neurons,knowledge,causal,experts,hindcast,meta,evaluation}/` strictly decoupled from web servers, vector/graph databases, LLMs, and container orchestration.
  - **Phase 6 (GeoHarvest Atlas Shell):** Reserve PostgreSQL (PostGIS + PGVector), FastAPI microservices, LangGraph, Ollama Qwen orchestration, and Docker/Kubernetes pod templates strictly for Phase 6 (`src/geoharvest_ai/atlas/` and `deploy/`).

## 3. Pod-Ready Stateless Contracts
- Every parameter processor (**neuron** in `src/geoharvest_ai/neurons/`) and competing scientific **expert** (in `src/geoharvest_ai/experts/`) MUST be stateless across calls and exchange strictly typed **Pydantic v2** schemas defined in `src/geoharvest_ai/contracts/`.
- No hidden global mutable state or cross-layer database coupling is permitted inside scientific modules, ensuring any neuron, expert, or meta-learner can be wrapped in a FastAPI microservice or Kubernetes pod in Phase 6 without refactoring.

## 4. Scientific & Anti-Leakage Laws
1. **Target Cadence & Geography:** Target cadence is **monthly/seasonal anomalies** across Ladakh sub-regions (`Leh`, `Nubra`, `Zanskar`, `Changthang`) and elevation bands, architected to scale cleanly to pan-Third Pole river basins.
2. **Strict Temporal Isolation:** Enforce strict temporal isolation across every fitted component — climatology baselines, scalers, Tigramite PCMCI+ causal graphs, competing scientific experts, meta-learners, and conformal calibrators MUST fit strictly on timestamps earlier than or equal to the forecast issuance date ($t \le t_{\text{issue}}$). Follow the fixed rolling-origin split: **1981–2000** burn-in, **2001–2020** out-of-fold (OOF) meta-training, and **2021–2025** untouched blind test.
3. **Isolation Forest Scope Law:** **Isolation Forest** is strictly restricted to upstream raw sensor/station quality control (QC). NEVER use Isolation Forest or anomaly clipping to suppress downstream extreme forecast anomalies.
4. **Spatial Support Matching Law:** NEVER validate or calibrate a zonal satellite/reanalysis anomaly directly against a single unaggregated point Automatic Weather Station (AWS) sensor without explicit spatial-support and elevation-band aggregation/matching.

## 5. Testing & Git Discipline
- All GeoHarvest AI source code lives in `src/geoharvest_ai/`; tests live in `tests/`.
- Every build phase MUST include fast, deterministic synthetic fixture tests so `pytest -q` executes offline in seconds without requiring CUDA hardware or large satellite downloads.
- Never commit or stage large binary/scientific data artifacts (`.zarr/`, `.parquet`, `.nc`, `.tif`, `.tiff`, `mlruns/`, or generated `artifacts/*`).
- Run the `.agents/skills/phase-gate-verify/SKILL.md` audit at the end of every phase before committing.
