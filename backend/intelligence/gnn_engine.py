"""PyTorch Physics-Guided Message-Passing Graph Neural Network (with NumPy fallback).

Propagates multi-parameter environmental effects across the active causal subgraph
`G_S = (V_S, E_S)` for every pixel `(H, W)` of a requested OGC WMS tile:
  - Node features per pixel `(F = 6)`:
      [0] Normalized physical value in [0, 1]
      [1] Signed regime activation in [-1, 1] (e.g. freezing air, sub-zero LST, vapour saturation, upslope lift)
      [2] Local spatial gradient magnitude ||grad(z)|| (fronts, ridges, thermal boundaries)
      [3] Upstream OGC WMS radiometric/luminance signal in [0, 1]
      [4] Ollama / user prior importance weight (scaled)
      [5] Source coverage confidence in [0, 1]
  - Directed edge features `(D_e = 4)`:
      [0] Signed physical polarity (+1 enhancing / -1 inhibiting)
      [1] Causal hop proximity
      [2] Coupled source*target Ollama prior weight
      [3] WMS-to-physical cross-modal coupling indicator
  - Couples 2-hop Graph Attention message passing with deterministic conservation
    equations from `research/third_pole/physics/` so outputs are physically valid,
    differentiable/trainable in PyTorch, and decomposed into per-node effect maps.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from research.third_pole.physics.atmospheric import (
    moisture_transport_vector,
    terrain_uplift_from_slope_aspect,
    wind_components_from_speed_dir,
)
from research.third_pole.physics.cryosphere import surface_energy_snowmelt_rate
from research.third_pole.physics.hydrology import surface_overland_runoff
from research.third_pole.physics.precipitation import snowfall_phase_probability
from research.third_pole.physics.thermodynamics import (
    psychrometric_wet_bulb_temperature,
    specific_humidity_from_rh,
)

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    TORCH_AVAILABLE = True
except ImportError:  # pragma: no cover
    torch = None  # type: ignore
    nn = object  # type: ignore
    F = None  # type: ignore
    TORCH_AVAILABLE = False

logger = logging.getLogger("geoharvest.intelligence.gnn")

NODE_FEAT_DIM = 6
EDGE_FEAT_DIM = 4
HIDDEN_DIM = 16


def _spatial_gradient_norm(arr_2d: np.ndarray) -> np.ndarray:
    """Compute normalized local spatial gradient magnitude in [0, 1] across a 2D tile."""
    if arr_2d.shape[0] < 2 or arr_2d.shape[1] < 2:
        return np.zeros_like(arr_2d, dtype=np.float32)
    gy, gx = np.gradient(arr_2d.astype(np.float32))
    mag = np.hypot(gx, gy)
    p95 = float(np.percentile(mag, 95)) if mag.size > 0 else 1.0
    scale = max(p95, 1e-4)
    return np.clip(mag / scale, 0.0, 1.0).astype(np.float32)


def _regime_activation(param_id: str, raw: np.ndarray) -> np.ndarray:
    """Map raw physical units into signed regime activation [-1, +1] aligned with cryosphere/hydrology physics."""
    x = raw.astype(np.float32)
    if param_id in ("P_TEMP2M", "P_WETBULB"):
        # Positive when sub-freezing (< 0.5 C), negative when warm
        return np.tanh((0.5 - x) / 5.5).astype(np.float32)
    if param_id == "P_LST":
        # Positive when ground is frozen (LST <= 0 C), negative when warm ground melts snow
        return np.tanh((0.0 - x) / 6.5).astype(np.float32)
    if param_id == "P_RH2M":
        return np.tanh((x - 55.0) / 22.0).astype(np.float32)
    if param_id == "P_WIND10M":
        return np.tanh((x - 3.5) / 6.0).astype(np.float32)
    if param_id == "P_PRESS":
        return np.tanh((750.0 - x) / 160.0).astype(np.float32)
    if param_id == "P_DEM":
        return np.tanh((x - 3200.0) / 1400.0).astype(np.float32)
    if param_id == "P_PRECIP":
        return np.tanh((x - 2.0) / 8.0).astype(np.float32)
    if param_id == "P_CLOUD":
        return np.tanh((x - 45.0) / 28.0).astype(np.float32)
    if param_id == "P_SWDOWN":
        return np.tanh((x - 180.0) / 140.0).astype(np.float32)
    if param_id == "P_SNOWCOV":
        return np.tanh((x - 30.0) / 30.0).astype(np.float32)
    if param_id == "P_SOILMOIST":
        return np.tanh((x - 0.22) / 0.14).astype(np.float32)
    if param_id == "P_MFLUX":
        return np.tanh(x / 0.35).astype(np.float32)
    return np.tanh(x).astype(np.float32)


if TORCH_AVAILABLE:

    class _CausalAttentionLayer(nn.Module):
        """Single physics-gated directed message-passing layer over (P_pixels, N_nodes, H_dim)."""

        def __init__(self, hidden_dim: int = HIDDEN_DIM, edge_dim: int = EDGE_FEAT_DIM) -> None:
            super().__init__()
            self.hidden_dim = hidden_dim
            self.w_self = nn.Linear(hidden_dim, hidden_dim)
            self.w_msg = nn.Linear(hidden_dim + edge_dim, hidden_dim)
            self.w_q = nn.Linear(hidden_dim, hidden_dim, bias=False)
            self.w_k = nn.Linear(hidden_dim, hidden_dim, bias=False)
            self.w_e = nn.Linear(edge_dim, hidden_dim, bias=False)
            self.attn_vec = nn.Linear(hidden_dim, 1, bias=False)
            self.norm = nn.LayerNorm(hidden_dim)

        def forward(
            self,
            h: "torch.Tensor",           # [P, N, H]
            src_idx: "torch.Tensor",     # [E]
            dst_idx: "torch.Tensor",     # [E]
            edge_attr: "torch.Tensor",   # [E, D_e]
        ) -> Tuple["torch.Tensor", "torch.Tensor"]:
            p_count, n_nodes, h_dim = h.shape
            if src_idx.numel() == 0:
                out = self.norm(h + F.silu(self.w_self(h)))
                return out, torch.zeros((p_count, 0), dtype=h.dtype, device=h.device)

            h_src = h[:, src_idx, :]  # [P, E, H]
            h_dst = h[:, dst_idx, :]  # [P, E, H]
            e_exp = edge_attr.unsqueeze(0).expand(p_count, -1, -1)  # [P, E, D_e]

            # Edge-conditioned query-key attention score
            q = self.w_q(h_dst)
            k = self.w_k(h_src)
            eb = self.w_e(e_exp)
            raw_logits = self.attn_vec(torch.tanh(q + k + eb)).squeeze(-1)  # [P, E]
            # Boost attention with Ollama prior weight product stored in edge_attr[:, 2]
            prior_boost = torch.clamp(edge_attr[:, 2], min=0.15).log().unsqueeze(0)
            logits = raw_logits + prior_boost

            # Destination-wise softmax across incoming causal edges
            attn_weights = torch.zeros_like(logits)
            for d_node in torch.unique(dst_idx):
                mask = dst_idx == d_node
                attn_weights[:, mask] = torch.softmax(logits[:, mask], dim=-1)

            # Signed physical message
            polarity = edge_attr[:, 0].view(1, -1, 1)  # [1, E, 1]
            msg_in = torch.cat([h_src, e_exp], dim=-1)
            messages = torch.tanh(self.w_msg(msg_in)) * torch.abs(polarity) * attn_weights.unsqueeze(-1)

            agg = torch.zeros_like(h)
            idx_expand = dst_idx.view(1, -1, 1).expand(p_count, -1, h_dim)
            agg.scatter_add_(1, idx_expand, messages)

            updated = self.norm(h + F.silu(self.w_self(h) + agg))
            return updated, attn_weights


    class _TorchParameterGNN(nn.Module):
        """2-hop Physics-Guided Parameter-Effect GNN implemented in PyTorch."""

        def __init__(self) -> None:
            super().__init__()
            self.node_encoder = nn.Linear(NODE_FEAT_DIM, HIDDEN_DIM)
            self.conv1 = _CausalAttentionLayer(HIDDEN_DIM, EDGE_FEAT_DIM)
            self.conv2 = _CausalAttentionLayer(HIDDEN_DIM, EDGE_FEAT_DIM)
            self.readout = nn.Sequential(
                nn.Linear(HIDDEN_DIM, HIDDEN_DIM // 2),
                nn.SiLU(),
                nn.Linear(HIDDEN_DIM // 2, 1),
            )
            self._init_physics_informed_weights()

        def _init_physics_informed_weights(self) -> None:
            """Deterministic physics-aligned initialization so zero-shot inference is stable and reproducible."""
            gen = torch.Generator()
            gen.manual_seed(20261208)
            with torch.no_grad():
                for module in self.modules():
                    if isinstance(module, nn.Linear):
                        nn.init.xavier_uniform_(module.weight, gain=0.65, generator=gen)
                        if module.bias is not None:
                            nn.init.zeros_(module.bias)
                # Anchor channel 0 (normalized field), channel 1 (regime activation), channel 3 (WMS texture),
                # and channel 4 (Ollama weight) positively into hidden representation
                self.node_encoder.weight[:, 0].fill_(0.55)
                self.node_encoder.weight[:, 1].fill_(0.70)
                self.node_encoder.weight[:, 2].fill_(0.25)
                self.node_encoder.weight[:, 3].fill_(0.40)
                self.node_encoder.weight[:, 4].fill_(0.50)
                self.readout[-1].weight.fill_(0.28)

        def forward(
            self,
            x: "torch.Tensor",          # [P, N, 6]
            src_idx: "torch.Tensor",    # [E]
            dst_idx: "torch.Tensor",    # [E]
            edge_attr: "torch.Tensor",  # [E, 4]
        ) -> Tuple["torch.Tensor", "torch.Tensor", "torch.Tensor"]:
            h0 = F.silu(self.node_encoder(x))
            h1, attn1 = self.conv1(h0, src_idx, dst_idx, edge_attr)
            h2, attn2 = self.conv2(h1, src_idx, dst_idx, edge_attr)
            modulation = torch.tanh(self.readout(h2)).squeeze(-1)  # [P, N] in [-1, 1]
            mean_attn = 0.5 * (attn1 + attn2) if attn1.numel() > 0 else attn1
            return modulation, h2, mean_attn


class PhysicsGuidedParameterGNN:
    """High-level Physics-Guided Spatiotemporal GNN executor with PyTorch runtime & NumPy fallback."""

    def __init__(self, checkpoint_path: Optional[Path] = None) -> None:
        self.checkpoint_path = checkpoint_path
        self._torch_model: Optional[Any] = None
        if TORCH_AVAILABLE:
            self._torch_model = _TorchParameterGNN()
            self._torch_model.eval()
            if checkpoint_path and checkpoint_path.is_file():
                try:
                    state = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
                    self._torch_model.load_state_dict(state)
                except Exception as exc:
                    logger.warning("Could not load GNN checkpoint %s: %s", checkpoint_path, exc)

    @property
    def backend_name(self) -> str:
        return "pytorch" if (TORCH_AVAILABLE and self._torch_model is not None) else "numpy_fallback"

    def _run_message_passing(
        self,
        node_features: np.ndarray,  # [P, N, 6]
        edge_index: List[Tuple[int, int]],
        edge_features: np.ndarray,  # [E, 4]
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Return `(node_modulation [P, N], edge_attention [P, E])` via PyTorch or NumPy fallback."""
        p_count, n_nodes, _ = node_features.shape
        e_count = len(edge_index)

        if TORCH_AVAILABLE and self._torch_model is not None:
            with torch.no_grad():
                x_t = torch.from_numpy(node_features.astype(np.float32))
                if e_count > 0:
                    src_t = torch.tensor([s for s, _ in edge_index], dtype=torch.long)
                    dst_t = torch.tensor([d for _, d in edge_index], dtype=torch.long)
                    e_t = torch.from_numpy(edge_features.astype(np.float32))
                else:
                    src_t = torch.zeros((0,), dtype=torch.long)
                    dst_t = torch.zeros((0,), dtype=torch.long)
                    e_t = torch.zeros((0, EDGE_FEAT_DIM), dtype=torch.float32)
                mod_t, _, attn_t = self._torch_model(x_t, src_t, dst_t, e_t)
                return mod_t.cpu().numpy(), attn_t.cpu().numpy()

        # Deterministic NumPy 2-hop message-passing fallback
        state = (
            0.45 * node_features[:, :, 0]
            + 0.55 * node_features[:, :, 1]
            + 0.20 * node_features[:, :, 2]
            + 0.30 * node_features[:, :, 3]
        ) * node_features[:, :, 4]
        attn = np.zeros((p_count, e_count), dtype=np.float32)
        if e_count > 0:
            dst_groups: Dict[int, List[int]] = {}
            for idx, (_, d) in enumerate(edge_index):
                dst_groups.setdefault(d, []).append(idx)
            for _ in range(2):
                agg = np.zeros_like(state)
                for d, e_idxs in dst_groups.items():
                    scores = np.stack(
                        [
                            np.abs(state[:, edge_index[ei][0]]) * max(0.15, float(edge_features[ei, 2]))
                            for ei in e_idxs
                        ],
                        axis=-1,
                    )
                    denom = np.sum(scores, axis=-1, keepdims=True) + 1e-6
                    w = scores / denom
                    for local_i, ei in enumerate(e_idxs):
                        s = edge_index[ei][0]
                        attn[:, ei] = w[:, local_i]
                        agg[:, d] += w[:, local_i] * state[:, s] * np.sign(edge_features[ei, 0]) * 0.45
                state = np.tanh(0.70 * state + agg)
        return np.tanh(state).astype(np.float32), attn

    def evaluate_tile(
        self,
        target_parameter_id: str,
        selected_nodes: List[Dict[str, Any]],
        causal_edges: List[Dict[str, Any]],
        physical_grids: Dict[str, np.ndarray],
        wms_signals: Dict[str, np.ndarray],
        auxiliary_grids: Dict[str, np.ndarray],
    ) -> Dict[str, Any]:
        """Run Hybrid WMS + Physical GNN inference across an `(H, W)` spatial tile.

        Returns:
            - `prediction`: 2D float32 array `(H, W)` in physical units of `target_parameter_id`
            - `node_effects`: Dict[param_id, 2D float32 array `(H, W)`] representing each node's spatial effect
            - `attributions`: Dict[param_id, float] percentage contribution summing to 100.0
            - `diagnostics`: Summary statistics & physical regime fields (`p_snow_prob`, `wet_bulb_c`, `w_terrain_ms`)
        """
        sample_grid = next(iter(physical_grids.values()))
        height, width = sample_grid.shape
        p_count = height * width

        node_ids = [n["parameter_id"] for n in selected_nodes]
        if target_parameter_id not in node_ids:
            node_ids.append(target_parameter_id)
        id_to_idx = {pid: idx for idx, pid in enumerate(node_ids)}
        node_meta = {n["parameter_id"]: n for n in selected_nodes}
        n_nodes = len(node_ids)

        # 1. Assemble [P, N, 6] node feature tensor
        x_feat = np.zeros((p_count, n_nodes, NODE_FEAT_DIM), dtype=np.float32)
        norm_fields_2d: Dict[str, np.ndarray] = {}
        regime_fields_2d: Dict[str, np.ndarray] = {}
        weights_map: Dict[str, float] = {}

        for pid, idx in id_to_idx.items():
            meta = node_meta.get(pid) or {}
            raw = physical_grids.get(pid)
            if raw is None:
                raw = np.zeros((height, width), dtype=np.float32)
            vmin = float(meta.get("valid_min", float(np.nanmin(raw))))
            vmax = float(meta.get("valid_max", float(np.nanmax(raw)) + 1.0))
            span = max(vmax - vmin, 1e-5)

            norm_2d = np.clip((raw - vmin) / span, 0.0, 1.0).astype(np.float32)
            # Fuse high-frequency upstream OGC WMS spatial texture into normalized representation
            wms_2d = wms_signals.get(pid)
            has_wms = wms_2d is not None
            if wms_2d is None:
                wms_2d = norm_2d
            else:
                norm_2d = np.clip(0.72 * norm_2d + 0.28 * wms_2d, 0.0, 1.0).astype(np.float32)

            reg_2d = _regime_activation(pid, raw)
            grad_2d = _spatial_gradient_norm(norm_2d)
            w_prior = float(meta.get("weight", 1.0))
            weights_map[pid] = w_prior
            conf = 1.0 if has_wms else 0.85

            norm_fields_2d[pid] = norm_2d
            regime_fields_2d[pid] = reg_2d

            x_feat[:, idx, 0] = norm_2d.ravel()
            x_feat[:, idx, 1] = reg_2d.ravel()
            x_feat[:, idx, 2] = grad_2d.ravel()
            x_feat[:, idx, 3] = wms_2d.ravel()
            x_feat[:, idx, 4] = w_prior
            x_feat[:, idx, 5] = conf

        # 2. Assemble directed causal edges [E, 4]
        edge_index: List[Tuple[int, int]] = []
        edge_rows: List[List[float]] = []
        for e in causal_edges:
            s_id, d_id = e["source_param_id"], e["target_param_id"]
            if s_id in id_to_idx and d_id in id_to_idx:
                edge_index.append((id_to_idx[s_id], id_to_idx[d_id]))
                pol = float(e.get("polarity", 0.7))
                hop = float(node_meta.get(s_id, {}).get("causal_hop", 1))
                hop_prox = 1.0 / max(1.0, hop)
                w_prod = weights_map.get(s_id, 1.0) * weights_map.get(d_id, 1.0)
                cross_wms = 1.0 if (s_id in wms_signals or d_id in wms_signals) else 0.5
                edge_rows.append([pol, hop_prox, w_prod, cross_wms])

        edge_features = (
            np.asarray(edge_rows, dtype=np.float32)
            if edge_rows
            else np.zeros((0, EDGE_FEAT_DIM), dtype=np.float32)
        )

        # 3. Execute 2-hop GNN message passing
        modulation_flat, attn_flat = self._run_message_passing(x_feat, edge_index, edge_features)
        target_idx = id_to_idx[target_parameter_id]
        gnn_target_mod = modulation_flat[:, target_idx].reshape(height, width)

        # 4. Physics-Guided Readout Coupling (Conservation & Phase Equations + GNN Spatial Modulation)
        t_a = physical_grids.get("P_TEMP2M", np.full((height, width), -2.0, dtype=np.float32))
        rh = physical_grids.get("P_RH2M", np.full((height, width), 65.0, dtype=np.float32))
        lst = physical_grids.get("P_LST", t_a - 1.0)
        press = physical_grids.get("P_PRESS", np.full((height, width), 620.0, dtype=np.float32))
        wind_spd = physical_grids.get("P_WIND10M", np.full((height, width), 5.0, dtype=np.float32))
        wind_dir = auxiliary_grids.get("wind_direction_deg", np.full((height, width), 240.0, dtype=np.float32))
        slope_deg = auxiliary_grids.get("slope_deg", np.full((height, width), 12.0, dtype=np.float32))
        aspect_deg = auxiliary_grids.get("aspect_deg", np.full((height, width), 225.0, dtype=np.float32))
        precip_mm = physical_grids.get("P_PRECIP", np.full((height, width), 6.0, dtype=np.float32))
        cloud_pct = physical_grids.get("P_CLOUD", np.full((height, width), 60.0, dtype=np.float32))
        sw_down = physical_grids.get("P_SWDOWN", np.full((height, width), 210.0, dtype=np.float32))
        snow_cov = physical_grids.get("P_SNOWCOV", np.full((height, width), 45.0, dtype=np.float32))
        soil_moist = physical_grids.get("P_SOILMOIST", np.full((height, width), 0.25, dtype=np.float32))

        # Weight-sensitive driver scaling (if user/Ollama increases or mutes a node weight, reflect its physical sensitivity)
        def _w(pid: str) -> float:
            return weights_map.get(pid, 0.0 if pid not in id_to_idx else 1.0)

        t_wet = psychrometric_wet_bulb_temperature(t_a, rh, press).astype(np.float32)
        p_snow = snowfall_phase_probability(t_a, np.clip(rh * (0.7 + 0.3 * _w("P_RH2M")), 0.0, 100.0), press, wet_bulb_c=t_wet).astype(np.float32)
        w_terr = terrain_uplift_from_slope_aspect(wind_spd * (0.6 + 0.4 * _w("P_WIND10M")), wind_dir, slope_deg, aspect_deg).astype(np.float32)
        q_spec = specific_humidity_from_rh(t_a, rh, press, over_ice_below_freezing=True).astype(np.float32)
        u_ms, v_ms = wind_components_from_speed_dir(wind_spd, wind_dir)
        _, _, fq_mag = moisture_transport_vector(u_ms, v_ms, q_spec, t_a, press)

        # WMS spatial detail fusion factor from active WMS tiles (LST thermal cold pools, DEM ridges, MODIS snowline)
        wms_lst_tex = wms_signals.get("P_LST", norm_fields_2d.get("P_LST", np.full((height, width), 0.5, dtype=np.float32)))
        wms_dem_tex = wms_signals.get("P_DEM", norm_fields_2d.get("P_DEM", np.full((height, width), 0.5, dtype=np.float32)))

        if target_parameter_id == "P_SNOWFALL":
            # Orographic condensation multiplier: moist upslope lift amplifies precipitation; downslope foehn suppresses
            orographic_mult = np.clip(
                1.0 + 0.55 * _w("P_MFLUX") * np.tanh(w_terr / 0.45) + 0.22 * _w("P_DEM") * (wms_dem_tex - 0.45),
                0.25,
                2.35,
            )
            # Ground-contact thermal retention from MODIS LST (sub-zero LST retains 100%; LST > +2.5 C melts on contact)
            eff_lst = lst + 2.5 * (wms_lst_tex - 0.5)
            lst_retention = 1.0 / (1.0 + np.exp((eff_lst - 1.4) / max(0.8, 1.6 / max(_w("P_LST"), 0.25))))
            # Cold-dendrite snow-to-liquid ratio (cm of snow per mm liquid water equivalent: 0.9 to 1.65 cm/mm)
            slr_cm_per_mm = np.clip(1.0 + 0.055 * np.maximum(0.0, -t_a) * (0.6 + 0.4 * _w("P_TEMP2M")), 0.85, 1.75)
            # Cloud & antecedent albedo retention factor
            cloud_albedo_factor = np.clip(
                0.82 + 0.18 * (cloud_pct / 100.0) * min(_w("P_CLOUD"), 1.4) + 0.10 * (snow_cov / 100.0) * min(_w("P_SNOWCOV"), 1.4),
                0.65,
                1.25,
            )
            eff_precip = np.maximum(0.0, precip_mm * (0.55 + 0.45 * _w("P_PRECIP")))
            phys_snow_cm = eff_precip * p_snow * orographic_mult * lst_retention * slr_cm_per_mm * cloud_albedo_factor
            # GNN multi-node spatial message-passing modulation (bounded residual multiplicative coupling)
            gnn_factor = np.clip(1.0 + 0.28 * gnn_target_mod, 0.65, 1.45)
            prediction = np.maximum(0.0, phys_snow_cm * gnn_factor).astype(np.float32)

        elif target_parameter_id == "P_SNOWMELT":
            albedo = np.clip(0.82 - 0.35 * (1.0 - snow_cov / 100.0), 0.25, 0.88)
            lw_down = 210.0 + 0.85 * cloud_pct + 3.2 * t_a
            lw_up = 315.6 + 2.5 * np.minimum(0.0, lst)
            sensible = -4.5 * np.maximum(0.0, t_a) * (1.0 + 0.12 * wind_spd) * _w("P_TEMP2M")
            ground_flux = -3.0 * np.maximum(0.0, lst) * _w("P_LST")
            melt_dict = surface_energy_snowmelt_rate(
                sw_down_wm2=sw_down * (0.6 + 0.4 * _w("P_SWDOWN")),
                albedo_snow=albedo,
                lw_down_wm2=lw_down,
                lw_up_wm2=lw_up,
                h_sensible_wm2=sensible,
                g_ground_wm2=ground_flux,
                snow_temp_c=np.minimum(0.0, 0.5 * (t_a + lst)),
            )
            # Daily snowmelt (assume ~8 effective daytime radiative melt hours) gated by available snow cover
            avail_gate = np.clip(snow_cov / 20.0, 0.05, 1.0)
            phys_melt_day = melt_dict["snowmelt_mm_h"] * 8.0 * avail_gate
            prediction = np.maximum(0.0, phys_melt_day * np.clip(1.0 + 0.25 * gnn_target_mod, 0.65, 1.45)).astype(np.float32)

        elif target_parameter_id == "P_FLASHFLOOD":
            p_liq_day = np.maximum(0.0, precip_mm * (1.0 - p_snow) * (0.6 + 0.4 * _w("P_PRECIP")))
            melt_day = np.maximum(0.0, 0.35 * np.maximum(0.0, t_a) + 0.015 * sw_down) * (snow_cov / 100.0)
            frozen_flag = (lst < -0.5).astype(np.float32) * min(_w("P_LST"), 1.5)
            sat_frac = np.clip((soil_moist / 0.48) * (0.65 + 0.35 * _w("P_SOILMOIST")), 0.0, 1.0)
            runoff_dict = surface_overland_runoff(
                liquid_rain_mm_h=p_liq_day / 6.0,  # Peak 6-hour convective burst concentration
                snowmelt_mm_h=melt_day / 8.0,
                soil_saturation_frac=sat_frac,
                k_sat_mm_h=12.0,
                slope_deg=slope_deg * (0.65 + 0.35 * _w("P_DEM")),
                frozen_ground_flag=np.clip(frozen_flag, 0.0, 1.0),
            )
            phys_runoff_day = runoff_dict["q_surf_mm_h"] * 6.0 * np.clip(1.0 + 0.35 * np.maximum(0.0, w_terr), 0.8, 1.8)
            prediction = np.maximum(0.0, phys_runoff_day * np.clip(1.0 + 0.28 * gnn_target_mod, 0.65, 1.45)).astype(np.float32)

        else:
            # Generic physical node + GNN multi-hop modulation
            base_raw = physical_grids.get(target_parameter_id, np.zeros((height, width), dtype=np.float32))
            span = max(float(np.nanmax(base_raw) - np.nanmin(base_raw)), 1.0)
            prediction = (base_raw + 0.15 * span * gnn_target_mod).astype(np.float32)

        # 5. Compute Per-Node Spatial Effect Grids & Normalized Percentage Attributions
        node_effects: Dict[str, np.ndarray] = {}
        raw_importance: Dict[str, float] = {}

        # Build incoming attention lookup toward target (direct 1-hop + mediated 2-hop)
        edge_mean_attn: Dict[Tuple[int, int], float] = {}
        for ei, (s_i, d_i) in enumerate(edge_index):
            edge_mean_attn[(s_i, d_i)] = float(np.mean(attn_flat[:, ei])) if attn_flat.size > 0 else 0.25

        for pid, idx in id_to_idx.items():
            if pid == target_parameter_id:
                node_effects[pid] = prediction
                continue
            # Combine GNN hidden activation, regime magnitude, Ollama weight, and causal path attention to target
            direct_a = edge_mean_attn.get((idx, target_idx), 0.0)
            two_hop_a = sum(
                edge_mean_attn.get((idx, mid_i), 0.0) * edge_mean_attn.get((mid_i, target_idx), 0.0)
                for mid_i in range(n_nodes)
            )
            path_gain = max(0.12, direct_a + 0.75 * two_hop_a)
            mod_2d = modulation_flat[:, idx].reshape(height, width)
            effect_2d = (
                weights_map.get(pid, 1.0)
                * path_gain
                * (0.60 * regime_fields_2d[pid] + 0.40 * mod_2d)
            ).astype(np.float32)
            node_effects[pid] = physical_grids.get(pid, effect_2d).astype(np.float32)
            raw_importance[pid] = float(np.mean(np.abs(effect_2d))) + 0.05 * weights_map.get(pid, 1.0) * path_gain

        tot_imp = sum(raw_importance.values()) or 1.0
        attributions = {
            pid: round(100.0 * val / tot_imp, 1)
            for pid, val in sorted(raw_importance.items(), key=lambda kv: kv[1], reverse=True)
        }

        return {
            "prediction": prediction,
            "node_effects": node_effects,
            "attributions": attributions,
            "gnn_engine": self.backend_name,
            "diagnostics": {
                "mean": round(float(np.nanmean(prediction)), 3),
                "max": round(float(np.nanmax(prediction)), 3),
                "min": round(float(np.nanmin(prediction)), 3),
                "mean_snow_phase_prob": round(float(np.nanmean(p_snow)), 3),
                "mean_wet_bulb_c": round(float(np.nanmean(t_wet)), 2),
                "mean_terrain_uplift_ms": round(float(np.nanmean(w_terr)), 3),
                "mean_moisture_flux_kg_m2_s": round(float(np.nanmean(fq_mag)), 4),
            },
        }


physics_parameter_gnn = PhysicsGuidedParameterGNN()
