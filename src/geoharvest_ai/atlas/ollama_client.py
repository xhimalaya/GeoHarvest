"""Local Ollama structured JSON-schema client & deterministic grounded fallback for Atlas."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import httpx

from geoharvest_ai.atlas.schemas import (
    AtlasIntentType,
    LLMMode,
    ParsedAtlasQuery,
    normalize_subregions,
)
from geoharvest_ai.contracts.schemas import TargetVariable

_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_LEAD_RE = re.compile(
    r"\b(?:lead(?:\s*(?:time|months?))?\s*[=:]?\s*(\d)|(\d)\s*[- ]?month(?:s)?\s*(?:lead|ahead))\b",
    re.IGNORECASE,
)
_FLOAT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")

_FIELD_PARAM_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("air_temp_c", ("air temp", "temperature", "aws temp", "t2m", "air_temp_c")),
    ("lst_c", ("lst", "land surface temp", "surface temp", "skin temp")),
    ("snow_cover_pct", ("snow cover", "snow_cover", "scf")),
    ("snow_depth_cm", ("snow depth", "snow_depth")),
    ("wind_ms", ("wind", "wind speed", "wind_ms")),
    ("rh_pct", ("humidity", "rh", "rh_pct")),
    ("precip_mm", ("precip", "rainfall", "rain", "snowfall")),
    ("solar_rad_wm2", ("solar", "radiation", "irradiance")),
)


def deterministic_parse_query(
    question: str,
    *,
    default_issuance_date: date | None = None,
) -> ParsedAtlasQuery:
    """Pure-Python deterministic intent and slot extractor used when Ollama is offline."""
    q = question.strip()
    low = q.lower()

    # 1. Intent classification
    intent: AtlasIntentType
    if any(
        kw in low
        for kw in (
            "compare",
            "vs ",
            "versus",
            "discrepancy",
            "aws",
            "station reading",
            "field data",
            "field observation",
            "ground sensor",
            "ground observation",
        )
    ):
        intent = "field_vs_cube_comparison"
    elif any(
        kw in low
        for kw in (
            "causal",
            "driver",
            "drivers",
            "pcmci",
            "teleconnection",
            "why ",
            "cause",
            "influence",
            "western disturbance",
        )
    ):
        intent = "causal_driver_analysis"
    elif any(
        kw in low
        for kw in (
            "status",
            "observatory",
            "retrain",
            "schedule",
            "accuracy scoreboard",
            "data sources",
            "health",
        )
    ):
        intent = "system_observatory_status"
    else:
        intent = "seasonal_forecast"

    # 2. Sub-regions & station hints
    found_subregions: list[str] = []
    station_id: str | None = None
    for key, canon in (
        ("leh", "Leh"),
        ("nubra", "Nubra"),
        ("zanskar", "Zanskar"),
        ("changthang", "Changthang"),
    ):
        if key in low:
            found_subregions.append(canon)
            if station_id is None and intent == "field_vs_cube_comparison":
                station_id = canon

    subregions = normalize_subregions(found_subregions)

    # 3. Target variable
    target_variable: TargetVariable = "snow_cover_anomaly"
    if any(
        kw in low
        for kw in ("lst", "land surface temp", "surface temperature", "thermal", "warming")
    ):
        target_variable = "lst_anomaly"

    # 4. Lead months (1..6)
    lead_months = 1
    m_lead = _LEAD_RE.search(q)
    if m_lead:
        digit = m_lead.group(1) or m_lead.group(2)
        if digit:
            lead_months = max(1, min(6, int(digit)))

    # 5. Issuance date
    issuance_dt = default_issuance_date
    m_date = _DATE_RE.search(q)
    if m_date:
        try:
            issuance_dt = date.fromisoformat(m_date.group(1))
        except ValueError:
            pass

    # 6. Field comparison parameter hint
    parameter: str | None = None
    if intent == "field_vs_cube_comparison":
        for canon_param, aliases in _FIELD_PARAM_HINTS:
            if any(alias in low for alias in aliases):
                parameter = canon_param
                break

    # Optional explicit dataset id (e.g. fld_abc1234567)
    m_ds = re.search(r"\b(fld_[a-zA-Z0-9]+)\b", q)
    field_dataset_id = m_ds.group(1) if m_ds else None

    return ParsedAtlasQuery(
        intent=intent,
        subregions=subregions,
        target_variable=target_variable,
        lead_months=lead_months,
        issuance_date=issuance_dt,
        field_dataset_id=field_dataset_id,
        station_id=station_id,
        parameter=parameter,
        raw_question=q,
    )


def deterministic_synthesize_explanation(context: Mapping[str, Any]) -> str:
    """Generate a strictly grounded scientific narrative from computed outputs."""
    parsed = context.get("parsed_query") or {}
    intent = str(parsed.get("intent") or "seasonal_forecast")
    forecasts: list[dict[str, Any]] = list(context.get("forecasts") or [])
    comparison: dict[str, Any] | None = context.get("comparison_result")
    drivers: list[dict[str, Any]] = list(context.get("causal_drivers") or [])
    citations: list[dict[str, Any]] = list(context.get("citations") or [])
    observatory_status: dict[str, Any] | None = context.get("observatory_status")

    parts: list[str] = []

    if intent == "seasonal_forecast" and forecasts:
        target = str(parsed.get("target_variable") or "snow_cover_anomaly")
        lead = int(parsed.get("lead_months") or 1)
        sub_str = ", ".join(parsed.get("subregions") or [])
        lead_row = forecasts[0]
        mean_pred = sum(float(f["combined_pred"]) for f in forecasts) / len(forecasts)
        lo90 = min(float(f["lower_90"]) for f in forecasts)
        hi90 = max(float(f["upper_90"]) for f in forecasts)
        weights = lead_row.get("expert_weights") or {}
        top_experts = sorted(weights.items(), key=lambda kv: float(kv[1]), reverse=True)[:3]
        exp_str = ", ".join(f"{k}={float(v):.2f}" for k, v in top_experts)
        parts.append(
            f"Calibrated {target} forecast for {sub_str} (lead {lead}m, "
            f"issuance {lead_row.get('issuance_date')}, target {lead_row.get('target_date')}): "
            f"mean combined_pred={mean_pred:+.3f} sigma across {len(forecasts)} elevation band(s), "
            f"with primary unit {lead_row['unit_id']} at {float(lead_row['combined_pred']):+.3f} "
            f"(80% CI [{float(lead_row['lower_80']):+.3f}, {float(lead_row['upper_80']):+.3f}], "
            f"90% CI [{float(lead_row['lower_90']):+.3f}, {float(lead_row['upper_90']):+.3f}]; "
            f"overall 90% envelope [{lo90:+.3f}, {hi90:+.3f}]). "
            f"Top weighted pathways: {exp_str}."
        )
        flagged = [f for f in forecasts if f.get("physics_flags") or f.get("guardrail_clamped")]
        if flagged:
            parts.append(
                f"Physical ontology guardrails flagged {len(flagged)} unit(s) "
                f"(clamped={sum(1 for f in flagged if f.get('guardrail_clamped'))})."
            )
    elif intent == "field_vs_cube_comparison" and comparison:
        bias = comparison.get("bias")
        rmse = comparison.get("rmse")
        mae = comparison.get("mae")
        corr = comparison.get("correlation")
        bias_s = f"{float(bias):+.3f}" if bias is not None else "N/A"
        rmse_s = f"{float(rmse):.3f}" if rmse is not None else "N/A"
        mae_s = f"{float(mae):.3f}" if mae is not None else "N/A"
        corr_s = f"{float(corr):.3f}" if corr is not None else "N/A"
        parts.append(
            f"Field-vs-cube comparison for station {comparison.get('station_id') or 'dataset'} "
            f"({comparison.get('parameter')} in {comparison.get('unit')}) matched to "
            f"{comparison.get('matched_unit_id')} ({comparison.get('matched_subregion')}, "
            f"{comparison.get('matched_elevation_band_m')} m) over "
            f"{comparison.get('n_paired_months', 0)} paired month(s): "
            f"bias={bias_s}, RMSE={rmse_s}, MAE={mae_s}, r={corr_s}. "
            f"Spatial support note: {comparison.get('support_note')}."
        )
    elif intent == "causal_driver_analysis" and drivers:
        top_drv = drivers[:4]
        drv_str = "; ".join(
            f"{d.get('source')} -> {d.get('target')} (lag={d.get('lag_months')}m, "
            f"sign={d.get('sign') or d.get('expected_sign')})"
            for d in top_drv
        )
        parts.append(
            f"Ontology-constrained causal driver analysis for "
            f"{', '.join(parsed.get('subregions') or [])} "
            f"({parsed.get('target_variable')}): {drv_str}."
        )
    elif intent == "system_observatory_status" and observatory_status:
        parts.append(
            f"AI Observatory status: {observatory_status.get('source_count', 0)} configured "
            f"data source(s), {observatory_status.get('field_dataset_count', 0)} persisted field "
            f"dataset(s), {observatory_status.get('retrain_run_count', 0)} retraining run(s), "
            f"and {observatory_status.get('verified_predictions', 0)} verified / "
            f"{observatory_status.get('pending_predictions', 0)} pending forecast record(s)."
        )
    else:
        parts.append(
            f"Completed Atlas workflow for intent '{intent}' across "
            f"{', '.join(parsed.get('subregions') or ['Ladakh'])}."
        )

    if citations:
        cites = "; ".join(
            f"{c.get('title')} ({c.get('citation')})"
            if c.get("citation")
            else str(c.get("title"))
            for c in citations[:3]
        )
        parts.append(f"Grounded references: {cites}.")

    return " ".join(parts)


def verify_explanation_grounding(
    explanation: str,
    *,
    forecasts: Sequence[Mapping[str, Any]] = (),
    comparison_result: Mapping[str, Any] | None = None,
    causal_drivers: Sequence[Mapping[str, Any]] = (),
) -> bool:
    """Deterministically verify that the explanation aligns with computed figures."""
    text = explanation.strip()
    if not text:
        return False

    extracted_nums: list[float] = []
    for raw in _FLOAT_RE.findall(text):
        try:
            extracted_nums.append(float(raw))
        except ValueError:
            continue

    if forecasts:
        computed_targets: list[float] = []
        lo_bound = float("inf")
        hi_bound = float("-inf")
        for row in forecasts:
            cp = float(row["combined_pred"])
            l90 = float(row["lower_90"])
            u90 = float(row["upper_90"])
            computed_targets.extend([cp, l90, u90, float(row["lower_80"]), float(row["upper_80"])])
            lo_bound = min(lo_bound, l90)
            hi_bound = max(hi_bound, u90)
        mean_pred = sum(float(r["combined_pred"]) for r in forecasts) / len(forecasts)
        computed_targets.append(mean_pred)

        # Require at least one computed numeric value to appear within rounding tolerance
        matched_any = any(
            abs(n - ref) <= 0.05 for n in extracted_nums for ref in computed_targets
        )
        if not matched_any:
            return False

        # Reject explicit contradiction of combined_pred (e.g. "combined_pred=99.5")
        for m in re.finditer(r"combined_pred\s*[=:]\s*([-+]?\d+(?:\.\d+)?)", text, re.IGNORECASE):
            claimed = float(m.group(1))
            if not any(abs(claimed - float(r["combined_pred"])) <= 0.05 for r in forecasts) and (
                abs(claimed - mean_pred) > 0.05
            ):
                return False
        return True

    if comparison_result:
        metrics: list[float] = []
        for key in ("bias", "rmse", "mae", "correlation"):
            val = comparison_result.get(key)
            if isinstance(val, (int, float)):
                metrics.append(float(val))
        if metrics:
            return any(abs(n - ref) <= 0.05 for n in extracted_nums for ref in metrics)
        unit_id = str(comparison_result.get("matched_unit_id") or "")
        return bool(unit_id) and (unit_id.lower() in text.lower())

    if causal_drivers:
        return any(
            str(d.get("source", "")).lower() in text.lower()
            or str(d.get("target", "")).lower() in text.lower()
            for d in causal_drivers
        )

    return len(text) >= 12


class OllamaStructuredClient:
    """Local Ollama client using native JSON-schema ``format`` with optional offline fallback."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout_s: float = 30.0,
        http_client: httpx.Client | None = None,
        fallback_when_offline: bool = True,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434"
        ).rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL") or "qwen3:8b"
        self.timeout_s = float(timeout_s)
        self._http_client = http_client
        self.fallback_when_offline = bool(fallback_when_offline)

    def _post_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/api/chat"
        if self._http_client is not None:
            resp = self._http_client.post(url, json=payload, timeout=self.timeout_s)
            resp.raise_for_status()
            return dict(resp.json())
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            return dict(resp.json())

    def list_models(self) -> list[str]:
        """Probe Ollama ``/api/tags`` and return available local model tags."""
        url = f"{self.base_url}/api/tags"
        try:
            if self._http_client is not None:
                resp = self._http_client.get(url, timeout=min(5.0, self.timeout_s))
            else:
                with httpx.Client(timeout=min(5.0, self.timeout_s)) as client:
                    resp = client.get(url)
            resp.raise_for_status()
            body = resp.json()
            models = body.get("models") or []
            return [str(m.get("name") or "") for m in models if isinstance(m, dict) and m.get("name")]
        except Exception:
            return []

    def is_reachable(self) -> bool:
        """Return True if the local Ollama HTTP server responds to ``/api/tags``."""
        url = f"{self.base_url}/api/tags"
        try:
            if self._http_client is not None:
                resp = self._http_client.get(url, timeout=min(3.0, self.timeout_s))
            else:
                with httpx.Client(timeout=min(3.0, self.timeout_s)) as client:
                    resp = client.get(url)
            return resp.status_code == 200
        except Exception:
            return False

    def parse_query(
        self,
        question: str,
        *,
        default_issuance_date: date | None = None,
    ) -> tuple[ParsedAtlasQuery, LLMMode]:
        """Extract a strictly validated ``ParsedAtlasQuery`` via Ollama JSON-schema mode."""
        schema = ParsedAtlasQuery.model_json_schema()
        system_prompt = (
            "You are GeoHarvest Atlas, a cryosphere & climate science query parser for Ladakh "
            "(Leh, Nubra, Zanskar, Changthang). Extract the user's question strictly into the "
            "provided JSON schema. Allowed intents: seasonal_forecast, field_vs_cube_comparison, "
            "causal_driver_analysis, system_observatory_status. Target variables: "
            "snow_cover_anomaly or lst_anomaly. Set raw_question to the exact user prompt."
        )
        payload = {
            "model": self.model,
            "stream": False,
            "format": schema,
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": question},
            ],
        }
        try:
            data = self._post_chat(payload)
            content = str((data.get("message") or {}).get("content") or "").strip()
            parsed_raw = json.loads(content)
            if not isinstance(parsed_raw, dict):
                raise ValueError("Ollama structured output was not a JSON object")
            parsed_raw.setdefault("raw_question", question)
            if parsed_raw.get("issuance_date") is None and default_issuance_date is not None:
                parsed_raw["issuance_date"] = default_issuance_date.isoformat()
            return ParsedAtlasQuery.model_validate(parsed_raw), "ollama"
        except Exception:
            if not self.fallback_when_offline:
                raise
            return (
                deterministic_parse_query(question, default_issuance_date=default_issuance_date),
                "deterministic_fallback",
            )

    def synthesize_explanation(self, context: Mapping[str, Any]) -> tuple[str, LLMMode]:
        """Synthesize a grounded scientific explanation citing exact computed outputs."""
        system_prompt = (
            "You are GeoHarvest Atlas, a rigorous Third Pole cryosphere scientist. Write a "
            "concise, scientifically grounded explanation using ONLY the exact computed figures, "
            "intervals, expert weights, causal drivers, spatial-support caveats, and citations "
            "in the JSON context. Never invent or alter numerical values."
        )
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0.1},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(context, default=str)},
            ],
        }
        try:
            data = self._post_chat(payload)
            text = str((data.get("message") or {}).get("content") or "").strip()
            if not text:
                raise ValueError("Empty explanation from Ollama")
            return text, "ollama"
        except Exception:
            if not self.fallback_when_offline:
                raise
            return deterministic_synthesize_explanation(context), "deterministic_fallback"


__all__ = [
    "OllamaStructuredClient",
    "deterministic_parse_query",
    "deterministic_synthesize_explanation",
    "verify_explanation_grounding",
]
