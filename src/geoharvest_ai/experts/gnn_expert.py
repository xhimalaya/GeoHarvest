"""Static (E03) and Physics-Constrained (E04/E08) PyTorch Geometric spatial-graph experts."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import xarray as xr
from torch_geometric.nn import GATv2Conv, GCNConv

from geoharvest_ai.causal.pcmci_runner import CausalDiscoveryArtifact
from geoharvest_ai.contracts.schemas import ExpertForecast, TargetVariable
from geoharvest_ai.experts.base import (
    MIN_PRED_STD,
    BaseExpert,
    month_to_season,
    resolve_source_availability,
)
from geoharvest_ai.experts.device import (
    get_amp_context,
    select_torch_device,
    torch_memory_guard,
)
from geoharvest_ai.experts.registry import register_expert
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import DataSourceConfig

_GRAPH_VARS: tuple[str, ...] = (
    "snow_cover_pct",
    "lst_c",
    "air_temp_c",
    "precip_mm",
    "solar_rad_wm2",
    "wind_ms",
    "rh_pct",
    "soil_moisture",
    "wd_index",
    "nao_index",
    "enso_index",
)
_LAGS: tuple[int, ...] = (0, 1, 2)

_DEFAULT_PHYSICS_SIGN_RULES: dict[TargetVariable, tuple[tuple[str, str], ...]] = {
    "snow_cover_anomaly": (
        ("air_temp_c", "negative"),
        ("solar_rad_wm2", "negative"),
        ("precip_mm", "positive"),
        ("wd_index", "positive"),
    ),
    "lst_anomaly": (
        ("air_temp_c", "positive"),
        ("solar_rad_wm2", "positive"),
        ("snow_cover_pct", "negative"),
        ("soil_moisture", "negative"),
    ),
}

_DEFAULT_VALID_RANGES: dict[TargetVariable, tuple[float, float]] = {
    "snow_cover_anomaly": (0.0, 100.0),
    "lst_anomaly": (-75.0, 70.0),
}


def build_spatial_unit_graph(
    unit_ids: list[str],
    unit_meta: dict[str, dict[str, Any]],
    *,
    cross_knn: int = 2,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Build static spatial graph over units: within-subregion elevation adjacency + cross k-NN."""
    n_nodes = len(unit_ids)
    edge_map: dict[tuple[int, int], float] = {}

    def _add_undirected(i: int, j: int) -> None:
        if i == j:
            return
        mi = unit_meta[unit_ids[i]]
        mj = unit_meta[unit_ids[j]]
        d_lat = float(mi["centroid_lat"]) - float(mj["centroid_lat"])
        d_lon = float(mi["centroid_lon"]) - float(mj["centroid_lon"])
        d_geo = math.hypot(d_lat, d_lon)
        d_elev = abs(float(mi["elev_mid_km"]) - float(mj["elev_mid_km"]))
        weight = 1.0 / (1.0 + d_geo + 0.5 * d_elev)
        edge_map[(i, j)] = weight
        edge_map[(j, i)] = weight

    # 1. Within-subregion elevation-band adjacency
    by_sub: dict[str, list[int]] = {}
    for idx, uid in enumerate(unit_ids):
        by_sub.setdefault(str(unit_meta[uid]["subregion"]), []).append(idx)

    for indices in by_sub.values():
        ordered = sorted(indices, key=lambda idx: float(unit_meta[unit_ids[idx]]["elev_mid_km"]))
        for k in range(len(ordered) - 1):
            _add_undirected(ordered[k], ordered[k + 1])

    # 2. Cross-subregion geographic centroid k-NN
    for i in range(n_nodes):
        sub_i = str(unit_meta[unit_ids[i]]["subregion"])
        candidates: list[tuple[float, int]] = []
        for j in range(n_nodes):
            if str(unit_meta[unit_ids[j]]["subregion"]) == sub_i:
                continue
            mi = unit_meta[unit_ids[i]]
            mj = unit_meta[unit_ids[j]]
            dist = math.hypot(
                float(mi["centroid_lat"]) - float(mj["centroid_lat"]),
                float(mi["centroid_lon"]) - float(mj["centroid_lon"]),
            )
            candidates.append((dist, j))
        candidates.sort(key=lambda item: (item[0], item[1]))
        for _, neighbor_idx in candidates[:cross_knn]:
            _add_undirected(i, neighbor_idx)

    # Ensure every node has a self-loop fallback if single-unit dataset
    if not edge_map:
        for i in range(n_nodes):
            edge_map[(i, i)] = 1.0

    sorted_edges = sorted(edge_map.items(), key=lambda kv: kv[0])
    src_list = [e[0][0] for e in sorted_edges]
    dst_list = [e[0][1] for e in sorted_edges]
    weights = [e[1] for e in sorted_edges]

    edge_index = torch.tensor([src_list, dst_list], dtype=torch.long)
    edge_weight = torch.tensor(weights, dtype=torch.float32)
    return edge_index, edge_weight


def _with_self_loops(edge_index: torch.Tensor, n_nodes: int) -> torch.Tensor:
    """Return ``edge_index`` augmented with explicit self-loops for all ``n_nodes`` nodes."""
    mask = edge_index[0] != edge_index[1]
    clean_ei = edge_index[:, mask]
    loops = torch.arange(n_nodes, dtype=torch.long, device=edge_index.device)
    loop_ei = torch.stack([loops, loops], dim=0)
    return torch.cat([clean_ei, loop_ei], dim=1)


def _batch_graph_edges(
    edge_index: torch.Tensor,
    edge_weight: torch.Tensor,
    n_nodes: int,
    batch_size: int,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Replicate a static ``n_nodes`` graph into a disjoint block-diagonal batch of size ``B``."""
    offsets = torch.arange(batch_size, dtype=torch.long, device=edge_index.device) * n_nodes
    batched_src = (edge_index[0].unsqueeze(0) + offsets.unsqueeze(1)).reshape(-1)
    batched_dst = (edge_index[1].unsqueeze(0) + offsets.unsqueeze(1)).reshape(-1)
    batched_index = torch.stack([batched_src, batched_dst], dim=0)
    batched_weight = edge_weight.repeat(batch_size)
    return batched_index, batched_weight


def _batch_edge_index_only(
    edge_index: torch.Tensor,
    n_nodes: int,
    batch_size: int,
) -> torch.Tensor:
    """Replicate ``edge_index`` into a disjoint block-diagonal batch of size ``B``."""
    offsets = torch.arange(batch_size, dtype=torch.long, device=edge_index.device) * n_nodes
    batched_src = (edge_index[0].unsqueeze(0) + offsets.unsqueeze(1)).reshape(-1)
    batched_dst = (edge_index[1].unsqueeze(0) + offsets.unsqueeze(1)).reshape(-1)
    return torch.stack([batched_src, batched_dst], dim=0)


class _StaticGCNModule(nn.Module):
    """2-layer pure-PyTorch GCNConv module predicting Gaussian ``(mean, std)`` per node."""

    def __init__(self, in_dim: int, hidden_dim: int = 32) -> None:
        super().__init__()
        self.proj = nn.Linear(in_dim, hidden_dim)
        self.conv1 = GCNConv(hidden_dim, hidden_dim)
        self.conv2 = GCNConv(hidden_dim, hidden_dim)
        self.head_mean = nn.Linear(hidden_dim, 1)
        self.head_std = nn.Linear(hidden_dim, 1)

    def forward(
        self, x: torch.Tensor, edge_index: torch.Tensor, edge_weight: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        h = F.relu(self.proj(x))
        h = F.relu(self.conv1(h, edge_index, edge_weight=edge_weight))
        h = F.relu(self.conv2(h, edge_index, edge_weight=edge_weight))
        mean = self.head_mean(h).squeeze(-1)
        std = F.softplus(self.head_std(h).squeeze(-1)) + 0.05
        return mean, std


class _PhysicsGATv2Module(nn.Module):
    """2-layer pure-PyTorch GATv2Conv module with residual skip for differentiable physics loss."""

    def __init__(self, in_dim: int, hidden_dim: int = 32, heads: int = 2) -> None:
        super().__init__()
        head_dim = max(8, hidden_dim // heads)
        out_dim = head_dim * heads
        self.proj = nn.Linear(in_dim, out_dim)
        self.conv1 = GATv2Conv(out_dim, head_dim, heads=heads, concat=True, add_self_loops=False)
        self.conv2 = GATv2Conv(out_dim, head_dim, heads=heads, concat=True, add_self_loops=False)
        self.skip = nn.Linear(in_dim, out_dim)
        self.head_mean = nn.Linear(out_dim, 1)
        self.head_std = nn.Linear(out_dim, 1)

    def forward(
        self, x: torch.Tensor, edge_index: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        h0 = F.silu(self.proj(x))
        h1 = F.silu(self.conv1(h0, edge_index))
        h2 = F.silu(self.conv2(h1, edge_index) + self.skip(x))
        mean = self.head_mean(h2).squeeze(-1)
        std = F.softplus(self.head_std(h2).squeeze(-1)) + 0.05
        return mean, std


def _gaussian_nll(y_true: torch.Tensor, mean: torch.Tensor, std: torch.Tensor) -> torch.Tensor:
    var = std * std + 1e-6
    return 0.5 * (torch.log(var) + (y_true - mean) ** 2 / var).mean()


class _BaseGraphExpert(BaseExpert):
    """Shared feature-tensor assembly, VRAM-guarded training, and stateless graph prediction."""

    required_variables = _GRAPH_VARS

    def __init__(
        self,
        *,
        hidden_dim: int = 32,
        epochs: int = 30,
        lr: float = 0.01,
        batch_size: int = 128,
        prefer_gpu: bool = True,
        max_vram_gb: float = 4.0,
        seed: int = 42,
    ) -> None:
        super().__init__(seed=seed)
        self._hidden_dim = int(hidden_dim)
        self._epochs = int(epochs)
        self._lr = float(lr)
        self._batch_size = int(batch_size)
        self._prefer_gpu = bool(prefer_gpu)
        self._max_vram_gb = float(max_vram_gb)

        self._fitted_unit_ids: list[str] = []
        self._edge_index_cpu: torch.Tensor | None = None
        self._edge_weight_cpu: torch.Tensor | None = None
        self._module: nn.Module | None = None
        self._lag0_col_index: dict[str, int] = {}
        self._causal_boost: dict[tuple[str, str, str, int], float] = {}
        self.last_training_diagnostics: dict[str, Any] = {}

    def _build_node_feature_tensor(
        self,
        feat_anoms: dict[str, np.ndarray],
        t_idx: int,
        unit_ids: list[str],
        unit_meta: dict[str, dict[str, Any]],
        target_month: int,
        use_causal_boost: bool,
    ) -> np.ndarray:
        """Build node feature matrix of shape ``(U, F)`` for a single issuance timestamp."""
        sin_m, cos_m = self._month_sin_cos(target_month)
        tgt_season = month_to_season(target_month)
        n_units = len(unit_ids)
        rows: list[list[float]] = []

        for u_idx, uid in enumerate(unit_ids):
            umeta = unit_meta[uid]
            sub = str(umeta["subregion"])
            elev_c = float(umeta["elev_mid_km"]) - 4.5
            row: list[float] = []
            for var_name in _GRAPH_VARS:
                arr = feat_anoms[var_name]
                for lag in _LAGS:
                    val = self._lag_value(arr, t_idx, u_idx, lag)
                    if use_causal_boost:
                        boost = self._causal_boost.get((sub, tgt_season, var_name, lag), 1.0)
                        val *= boost
                    row.append(val)
            row.extend([elev_c, sin_m, cos_m])
            row.extend(self._subregion_onehot(sub))
            rows.append(row)

        assert len(rows) == n_units
        return np.asarray(rows, dtype=np.float32)

    @staticmethod
    def _compute_lag0_column_indices() -> dict[str, int]:
        col_map: dict[str, int] = {}
        col = 0
        for var_name in _GRAPH_VARS:
            col_map[var_name] = col
            col += len(_LAGS)
        return col_map


@register_expert
class StaticGNNExpert(_BaseGraphExpert):
    """2-layer GCNConv spatial-graph baseline (Experiment E03)."""

    name = "static_gnn"
    pathway_type = "static_gnn"

    def fit(
        self,
        ds_train: xr.Dataset,
        *,
        target_var: TargetVariable,
        lead_months: int,
        fit_end_date: date | str,
        causal_artifact: CausalDiscoveryArtifact | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> StaticGNNExpert:
        """Train 2-layer GCNConv on static spatial graph strictly on ``t <= fit_end_date``."""
        _ = (causal_artifact, kg, data_sources)
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=_GRAPH_VARS,
        )
        self._fitted_unit_ids = list(prep.unit_ids)
        self._lag0_col_index = self._compute_lag0_column_indices()
        edge_index, edge_weight = build_spatial_unit_graph(prep.unit_ids, prep.unit_meta)
        self._edge_index_cpu = edge_index
        self._edge_weight_cpu = edge_weight

        x_list: list[np.ndarray] = []
        y_list: list[np.ndarray] = []
        for t_src, t_tgt in prep.supervised_pairs:
            y_row = prep.target_anom[t_tgt, :].astype(np.float32)
            if not bool(np.all(np.isfinite(y_row))):
                continue
            tgt_month = int(prep.times[t_tgt].month)
            x_list.append(
                self._build_node_feature_tensor(
                    prep.feature_anoms, t_src, prep.unit_ids, prep.unit_meta, tgt_month, False
                )
            )
            y_list.append(y_row)

        x_all = torch.from_numpy(np.stack(x_list, axis=0))  # (N_samples, U, F)
        y_all = torch.from_numpy(np.stack(y_list, axis=0))  # (N_samples, U)
        n_samples, n_nodes, in_dim = x_all.shape

        torch.manual_seed(self._seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(self._seed)

        device = select_torch_device(self._prefer_gpu)
        module = _StaticGCNModule(in_dim=in_dim, hidden_dim=self._hidden_dim).to(device)
        optimizer = torch.optim.Adam(module.parameters(), lr=self._lr, weight_decay=1e-4)

        ei_dev = edge_index.to(device)
        ew_dev = edge_weight.to(device)
        precomputed_batches: list[tuple[int, int, torch.Tensor, torch.Tensor]] = []
        for start in range(0, n_samples, self._batch_size):
            end = min(n_samples, start + self._batch_size)
            b_ei, b_ew = _batch_graph_edges(ei_dev, ew_dev, n_nodes, end - start)
            precomputed_batches.append((start, end, b_ei, b_ew))
        final_nll = 0.0

        with torch_memory_guard(device, max_vram_gb=self._max_vram_gb) as vram_report:
            module.train()
            for _ in range(self._epochs):
                epoch_loss = 0.0
                for start, end, b_ei, b_ew in precomputed_batches:
                    b_sz = end - start
                    xb = x_all[start:end].reshape(b_sz * n_nodes, in_dim).to(device)
                    yb = y_all[start:end].reshape(b_sz * n_nodes).to(device)

                    optimizer.zero_grad(set_to_none=True)
                    with get_amp_context(device):
                        mean_p, std_p = module(xb, b_ei, b_ew)
                        loss = _gaussian_nll(yb, mean_p, std_p)
                    loss.backward()
                    optimizer.step()
                    epoch_loss += float(loss.detach().cpu().item())
                final_nll = epoch_loss / max(1, len(precomputed_batches))

            module.eval()
            self._module = module.to(torch.device("cpu"))

        self.last_training_diagnostics = {
            "final_nll_loss": round(final_nll, 6),
            "final_physics_penalty": 0.0,
            "epochs": self._epochs,
            "device": vram_report.device,
            "peak_vram_mb": vram_report.peak_vram_mb,
        }
        self._is_fitted = True
        return self

    def predict(
        self,
        ds_context: xr.Dataset,
        *,
        issuance_date: date | str,
        lead_months: int,
        unit_ids: Sequence[str] | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> list[ExpertForecast]:
        """Emit stateless GCNConv spatial-graph forecasts strictly at ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, requested_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert isinstance(self._module, _StaticGCNModule)
        assert self._edge_index_cpu is not None and self._edge_weight_cpu is not None

        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        feat_anoms = {
            v: (
                np.zeros((ds_hist.sizes["time"], len(self._fitted_unit_ids)), dtype=np.float64)
                if v in pre_launch_vars
                else self._standardize_variable_using_fitted_clim(ds_hist, v, self._fitted_unit_ids)
            )
            for v in _GRAPH_VARS
        }
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)
        x_np = self._build_node_feature_tensor(
            feat_anoms, issue_idx, self._fitted_unit_ids, unit_meta_ctx, target_date.month, False
        )

        with torch.no_grad():
            mean_t, std_t = self._module(
                torch.from_numpy(x_np), self._edge_index_cpu, self._edge_weight_cpu
            )
            means = mean_t.cpu().numpy()
            stds = std_t.cpu().numpy()

        idx_by_uid = {uid: i for i, uid in enumerate(self._fitted_unit_ids)}
        base_flags = [f"source_pre_launch:{v}" for v in _GRAPH_VARS if v in pre_launch_vars]

        forecasts: list[ExpertForecast] = []
        for uid in requested_units:
            pos = idx_by_uid[uid]
            modalities = ["spatial_graph_topology"]
            unit_flags = list(base_flags)
            if any(
                (v not in pre_launch_vars) and math.isfinite(float(feat_anoms[v][issue_idx, pos]))
                for v in ("air_temp_c", "precip_mm", "wind_ms", "rh_pct", "soil_moisture")
            ):
                modalities.append("era5_multimodal")
            if ("solar_rad_wm2" not in pre_launch_vars) and math.isfinite(
                float(feat_anoms["solar_rad_wm2"][issue_idx, pos])
            ):
                modalities.append("radiative_solar")
            elif "solar_rad_wm2" not in pre_launch_vars:
                unit_flags.append("missing_modality:radiative_solar")
            if ("wd_index" not in pre_launch_vars) and math.isfinite(
                float(feat_anoms["wd_index"][issue_idx, pos])
            ):
                modalities.append("wd_synoptic")
            elif "wd_index" not in pre_launch_vars:
                unit_flags.append("missing_modality:wd_synoptic")
            if any(
                (v not in pre_launch_vars) and math.isfinite(float(feat_anoms[v][issue_idx, pos]))
                for v in ("wd_index", "nao_index", "enso_index")
            ):
                modalities.append("synoptic_teleconnections")

            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=float(means[pos]),
                    pred_std=max(MIN_PRED_STD, float(stds[pos])),
                    available_modalities=modalities,
                    kg=kg,
                    extra_flags=unit_flags,
                )
            )
        return forecasts


@register_expert
class PhysicsConstrainedGraphExpert(_BaseGraphExpert):
    """2-layer GATv2Conv graph expert with differentiable ontology sign & range penalties."""

    name = "physics_gnn"
    pathway_type = "physics_gnn"

    def __init__(
        self,
        *,
        hidden_dim: int = 32,
        heads: int = 2,
        epochs: int = 30,
        lr: float = 0.01,
        batch_size: int = 128,
        lambda_sign: float = 0.25,
        lambda_range: float = 0.10,
        prefer_gpu: bool = True,
        max_vram_gb: float = 4.0,
        seed: int = 42,
    ) -> None:
        super().__init__(
            hidden_dim=hidden_dim,
            epochs=epochs,
            lr=lr,
            batch_size=batch_size,
            prefer_gpu=prefer_gpu,
            max_vram_gb=max_vram_gb,
            seed=seed,
        )
        self._heads = int(heads)
        self._lambda_sign = float(lambda_sign)
        self._lambda_range = float(lambda_range)

    def _resolve_physics_rules(
        self,
        kg: PhysicalKnowledgeGraph | None,
    ) -> tuple[list[tuple[int, str]], tuple[float, float]]:
        """Resolve ontology sign-gradient rules and physical valid_range for the target."""
        sign_rules: list[tuple[int, str]] = []
        if kg is not None:
            for var_name in _GRAPH_VARS:
                edge = kg.get_edge(var_name, self._target_phys_var)
                if edge is not None and edge.expected_sign in ("positive", "negative"):
                    sign_rules.append((self._lag0_col_index[var_name], edge.expected_sign))
            valid_range = kg.get_node(self._target_phys_var).valid_range
        else:
            for var_name, expected in _DEFAULT_PHYSICS_SIGN_RULES[self._target_var]:
                sign_rules.append((self._lag0_col_index[var_name], expected))
            valid_range = _DEFAULT_VALID_RANGES[self._target_var]
        return sign_rules, valid_range

    def fit(
        self,
        ds_train: xr.Dataset,
        *,
        target_var: TargetVariable,
        lead_months: int,
        fit_end_date: date | str,
        causal_artifact: CausalDiscoveryArtifact | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> PhysicsConstrainedGraphExpert:
        """Train GATv2Conv with differentiable ontology sign-gradient and range penalties."""
        _ = data_sources
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=_GRAPH_VARS,
        )
        self._fitted_unit_ids = list(prep.unit_ids)
        self._lag0_col_index = self._compute_lag0_column_indices()

        # Enrich temporal lag salience from Phase 2 PCMCI+ artifact when supplied
        boost_map: dict[tuple[str, str, str, int], float] = {}
        if causal_artifact is not None:
            for regime in causal_artifact.regimes:
                for edge in regime.edges:
                    if edge.target == self._target_phys_var and edge.source in _GRAPH_VARS:
                        lag_off = max(0, min(2, edge.lag_months - 1))
                        key = (regime.subregion, regime.season, edge.source, lag_off)
                        boost_map[key] = max(
                            boost_map.get(key, 1.0), 1.0 + abs(float(edge.effect_strength))
                        )
        self._causal_boost = boost_map

        edge_index, edge_weight = build_spatial_unit_graph(prep.unit_ids, prep.unit_meta)
        edge_index_self = _with_self_loops(edge_index, len(prep.unit_ids))
        self._edge_index_cpu = edge_index_self
        self._edge_weight_cpu = edge_weight

        sign_rules, (valid_low, valid_high) = self._resolve_physics_rules(kg)

        x_list: list[np.ndarray] = []
        y_list: list[np.ndarray] = []
        cmean_list: list[np.ndarray] = []
        cstd_list: list[np.ndarray] = []

        for t_src, t_tgt in prep.supervised_pairs:
            y_row = prep.target_anom[t_tgt, :].astype(np.float32)
            if not bool(np.all(np.isfinite(y_row))):
                continue
            tgt_month = int(prep.times[t_tgt].month)
            x_list.append(
                self._build_node_feature_tensor(
                    prep.feature_anoms, t_src, prep.unit_ids, prep.unit_meta, tgt_month, True
                )
            )
            y_list.append(y_row)
            cmean_list.append(
                np.asarray(
                    [prep.target_clim_mean[(uid, tgt_month)] for uid in prep.unit_ids],
                    dtype=np.float32,
                )
            )
            cstd_list.append(
                np.asarray(
                    [prep.target_clim_std[(uid, tgt_month)] for uid in prep.unit_ids],
                    dtype=np.float32,
                )
            )

        x_all = torch.from_numpy(np.stack(x_list, axis=0))
        y_all = torch.from_numpy(np.stack(y_list, axis=0))
        cmean_all = torch.from_numpy(np.stack(cmean_list, axis=0))
        cstd_all = torch.from_numpy(np.stack(cstd_list, axis=0))
        n_samples, n_nodes, in_dim = x_all.shape

        torch.manual_seed(self._seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(self._seed)

        device = select_torch_device(self._prefer_gpu)
        module = _PhysicsGATv2Module(
            in_dim=in_dim, hidden_dim=self._hidden_dim, heads=self._heads
        ).to(device)
        optimizer = torch.optim.Adam(module.parameters(), lr=self._lr, weight_decay=1e-4)

        ei_dev = edge_index_self.to(device)
        precomputed_batches: list[tuple[int, int, torch.Tensor]] = []
        for start in range(0, n_samples, self._batch_size):
            end = min(n_samples, start + self._batch_size)
            b_ei = _batch_edge_index_only(ei_dev, n_nodes, end - start)
            precomputed_batches.append((start, end, b_ei))

        final_nll = 0.0
        final_sign_pen = 0.0
        final_range_pen = 0.0
        initial_phys_pen: float | None = None

        with torch_memory_guard(device, max_vram_gb=self._max_vram_gb) as vram_report:
            module.train()
            for epoch_idx in range(self._epochs):
                nll_acc = 0.0
                sign_acc = 0.0
                range_acc = 0.0

                for start, end, b_ei in precomputed_batches:
                    b_sz = end - start
                    xb = (
                        x_all[start:end]
                        .reshape(b_sz * n_nodes, in_dim)
                        .to(device)
                        .detach()
                        .requires_grad_(True)
                    )
                    yb = y_all[start:end].reshape(b_sz * n_nodes).to(device)
                    mb = cmean_all[start:end].reshape(b_sz * n_nodes).to(device)
                    sb = cstd_all[start:end].reshape(b_sz * n_nodes).to(device)

                    optimizer.zero_grad(set_to_none=True)
                    with get_amp_context(device):
                        mean_p, std_p = module(xb, b_ei)
                        nll_loss = _gaussian_nll(yb, mean_p, std_p)

                        # 1. Differentiable sign-consistency autograd penalty
                        sign_pen = torch.zeros((), device=device, dtype=torch.float32)
                        if sign_rules:
                            grads = torch.autograd.grad(
                                mean_p.sum(), xb, create_graph=True, retain_graph=True
                            )[0]
                            for col_idx, expected_sign in sign_rules:
                                col_grad = grads[:, col_idx]
                                if expected_sign == "negative":
                                    sign_pen = sign_pen + F.relu(col_grad).mean()
                                else:
                                    sign_pen = sign_pen + F.relu(-col_grad).mean()
                            sign_pen = sign_pen / float(len(sign_rules))

                        # 2. Differentiable physical valid_range boundary penalty
                        phys_hat = mb + mean_p * sb
                        range_pen = (
                            F.relu(valid_low - phys_hat) + F.relu(phys_hat - valid_high)
                        ).mean()

                        total_loss = (
                            nll_loss
                            + self._lambda_sign * sign_pen
                            + self._lambda_range * range_pen
                        )

                    total_loss.backward()
                    optimizer.step()

                    nll_acc += float(nll_loss.detach().cpu().item())
                    sign_acc += float(sign_pen.detach().cpu().item())
                    range_acc += float(range_pen.detach().cpu().item())

                n_batches = max(1, len(precomputed_batches))
                final_nll = nll_acc / n_batches
                final_sign_pen = sign_acc / n_batches
                final_range_pen = range_acc / n_batches
                if epoch_idx == 0:
                    initial_phys_pen = (
                        self._lambda_sign * final_sign_pen + self._lambda_range * final_range_pen
                    )

            module.eval()
            self._module = module.to(torch.device("cpu"))

        total_phys_pen = self._lambda_sign * final_sign_pen + self._lambda_range * final_range_pen
        self.last_training_diagnostics = {
            "final_nll_loss": round(final_nll, 6),
            "initial_physics_penalty": round(
                initial_phys_pen if initial_phys_pen is not None else total_phys_pen, 6
            ),
            "final_sign_penalty": round(final_sign_pen, 6),
            "final_range_penalty": round(final_range_pen, 6),
            "final_physics_penalty": round(total_phys_pen, 6),
            "n_sign_rules": len(sign_rules),
            "epochs": self._epochs,
            "device": vram_report.device,
            "peak_vram_mb": vram_report.peak_vram_mb,
        }
        self._is_fitted = True
        return self

    def predict(
        self,
        ds_context: xr.Dataset,
        *,
        issuance_date: date | str,
        lead_months: int,
        unit_ids: Sequence[str] | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> list[ExpertForecast]:
        """Emit stateless GATv2Conv physics-constrained forecasts strictly at ``t <= t0``."""
        ds_hist, issue_idx, resolved_date, target_date, requested_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert isinstance(self._module, _PhysicsGATv2Module)
        assert self._edge_index_cpu is not None

        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        feat_anoms = {
            v: (
                np.zeros((ds_hist.sizes["time"], len(self._fitted_unit_ids)), dtype=np.float64)
                if v in pre_launch_vars
                else self._standardize_variable_using_fitted_clim(ds_hist, v, self._fitted_unit_ids)
            )
            for v in _GRAPH_VARS
        }
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)
        x_np = self._build_node_feature_tensor(
            feat_anoms, issue_idx, self._fitted_unit_ids, unit_meta_ctx, target_date.month, True
        )

        with torch.no_grad():
            mean_t, std_t = self._module(torch.from_numpy(x_np), self._edge_index_cpu)
            means = mean_t.cpu().numpy()
            stds = std_t.cpu().numpy()

        idx_by_uid = {uid: i for i, uid in enumerate(self._fitted_unit_ids)}
        base_flags = [f"source_pre_launch:{v}" for v in _GRAPH_VARS if v in pre_launch_vars]

        forecasts: list[ExpertForecast] = []
        for uid in requested_units:
            pos = idx_by_uid[uid]
            modalities = ["physics_constrained_graph", "causal_salience_attention"]
            unit_flags = list(base_flags)
            if any(
                (v not in pre_launch_vars) and math.isfinite(float(feat_anoms[v][issue_idx, pos]))
                for v in ("air_temp_c", "precip_mm", "wind_ms", "rh_pct", "soil_moisture")
            ):
                modalities.append("era5_multimodal")
            if ("solar_rad_wm2" not in pre_launch_vars) and math.isfinite(
                float(feat_anoms["solar_rad_wm2"][issue_idx, pos])
            ):
                modalities.append("radiative_solar")
            elif "solar_rad_wm2" not in pre_launch_vars:
                unit_flags.append("missing_modality:radiative_solar")
            if ("wd_index" not in pre_launch_vars) and math.isfinite(
                float(feat_anoms["wd_index"][issue_idx, pos])
            ):
                modalities.append("wd_synoptic")
            elif "wd_index" not in pre_launch_vars:
                unit_flags.append("missing_modality:wd_synoptic")
            if any(
                (v not in pre_launch_vars) and math.isfinite(float(feat_anoms[v][issue_idx, pos]))
                for v in ("wd_index", "nao_index", "enso_index")
            ):
                modalities.append("synoptic_teleconnections")

            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=float(means[pos]),
                    pred_std=max(MIN_PRED_STD, float(stds[pos])),
                    available_modalities=modalities,
                    kg=kg,
                    extra_flags=unit_flags,
                )
            )
        return forecasts


__all__ = [
    "PhysicsConstrainedGraphExpert",
    "StaticGNNExpert",
    "build_spatial_unit_graph",
]
