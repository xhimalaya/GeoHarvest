"""Retraining scheduler enforcing strict anti-leakage cutoff and champion-challenger gating."""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import logging
import math
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout

from geoharvest_ai.ops.schemas import (
    DataSourceConfig,
    RetrainRunRecord,
    RetrainRunStatus,
    RetrainScheduleConfig,
    RetrainScheduleCreate,
    RetrainScheduleUpdate,
    RetrainTrigger,
)
from geoharvest_ai.ops.store import ObservatoryStore

DownloadDispatcher = Callable[[list[DataSourceConfig], date], dict[str, str]]
TrainingRunner = Callable[
    [date, dict[str, str], list[str], list[int]],
    tuple[dict[str, float], dict[str, float]],
]


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _match_cron_field(expr: str, value: int, min_val: int, max_val: int) -> bool:
    """Evaluate a single 5-field cron token (supports '*', '*/step', 'a', 'a-b', 'a,b')."""
    for part in expr.split(","):
        token = part.strip()
        if token == "*":
            return True
        if token.startswith("*/"):
            step = int(token[2:])
            if step <= 0:
                raise ValueError(f"Invalid cron step: {token!r}")
            if (value - min_val) % step == 0:
                return True
            continue
        if "-" in token:
            lo_s, hi_s = token.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if not (min_val <= lo <= hi <= max_val):
                raise ValueError(f"Invalid cron range: {token!r}")
            if lo <= value <= hi:
                return True
            continue
        exact = int(token)
        if not (min_val <= exact <= max_val):
            raise ValueError(f"Cron value out of range: {token!r}")
        if value == exact:
            return True
    return False


def compute_next_run_at(
    interval_type: str,
    interval_value: str,
    *,
    after: datetime | None = None,
) -> datetime:
    """Compute the next UTC execution timestamp strictly after ``after``."""
    ref = (after or _utc_now()).astimezone(UTC).replace(second=0, microsecond=0)

    if interval_type == "interval_days":
        days = int(interval_value.strip())
        if days < 1:
            raise ValueError(f"interval_days must be >= 1, got {days}")
        return ref + timedelta(days=days)

    if interval_type == "monthly_day":
        target_day = int(interval_value.strip())
        if not (1 <= target_day <= 28):
            raise ValueError(f"monthly_day must be in 1..28 for calendar safety, got {target_day}")
        candidate_this_month = ref.replace(day=target_day, hour=2, minute=0)
        if candidate_this_month > ref:
            return candidate_this_month
        year = ref.year + (1 if ref.month == 12 else 0)
        month = 1 if ref.month == 12 else ref.month + 1
        last_dom = calendar.monthrange(year, month)[1]
        return datetime(year, month, min(target_day, last_dom), 2, 0, tzinfo=UTC)

    if interval_type == "cron":
        fields = interval_value.strip().split()
        if len(fields) != 5:
            raise ValueError(f"cron expression must have exactly 5 fields, got {interval_value!r}")
        min_f, hour_f, dom_f, month_f, dow_f = fields
        # Advance minute-by-minute up to 366 days to find the next exact match deterministically
        cursor = ref + timedelta(minutes=1)
        horizon = ref + timedelta(days=366)
        while cursor <= horizon:
            # Cron Sunday=0..Saturday=6; Python Monday=0..Sunday=6
            cron_dow = (cursor.weekday() + 1) % 7
            if (
                _match_cron_field(month_f, cursor.month, 1, 12)
                and _match_cron_field(dom_f, cursor.day, 1, 31)
                and _match_cron_field(dow_f, cron_dow, 0, 6)
                and _match_cron_field(hour_f, cursor.hour, 0, 23)
                and _match_cron_field(min_f, cursor.minute, 0, 59)
            ):
                return cursor
            # Fast-skip entire days when date fields don't match
            if not (
                _match_cron_field(month_f, cursor.month, 1, 12)
                and _match_cron_field(dom_f, cursor.day, 1, 31)
                and _match_cron_field(dow_f, cron_dow, 0, 6)
            ):
                cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0)
            else:
                cursor += timedelta(minutes=1)
        raise ValueError(f"No matching cron timestamp found within 366 days for {interval_value!r}")

    raise ValueError(f"Unsupported interval_type: {interval_type!r}")


def evaluate_champion_challenger(
    champion_metrics: dict[str, float],
    candidate_metrics: dict[str, float],
    *,
    auto_promote: bool = True,
    max_rmse_regression_pct: float = 0.0,
) -> tuple[RetrainRunStatus, str]:
    """Compare candidate vs. champion RMSE/CRPS and emit promotion decision."""
    champ_rmse = champion_metrics.get("rmse")
    cand_rmse = candidate_metrics.get("rmse")
    champ_crps = champion_metrics.get("crps")
    cand_crps = candidate_metrics.get("crps")

    if not all(
        math.isfinite(value) and value >= 0
        for metrics in (champion_metrics, candidate_metrics)
        for value in metrics.values()
    ):
        return "rejected", "Invalid non-finite or negative performance metric."
    if cand_rmse is None:
        return "rejected", "Candidate run did not report RMSE."

    if champ_rmse is None:
        if auto_promote:
            return "promoted", "Promoted initial candidate (no prior champion baseline)."
        return "rejected", "Auto-promotion disabled; candidate held for manual approval."

    rmse_ceiling = champ_rmse * (1.0 + max_rmse_regression_pct / 100.0)
    if cand_rmse > rmse_ceiling + 1e-12:
        return (
            "rejected",
            f"Rejected: candidate RMSE ({cand_rmse:.4f}) regressed beyond allowed ceiling "
            f"({rmse_ceiling:.4f}, champion={champ_rmse:.4f}).",
        )

    if champ_crps is not None and cand_crps is not None:
        crps_ceiling = champ_crps * (1.0 + max_rmse_regression_pct / 100.0)
        if cand_crps > crps_ceiling + 1e-12:
            return (
                "rejected",
                f"Rejected: candidate CRPS ({cand_crps:.4f}) regressed beyond allowed ceiling "
                f"({crps_ceiling:.4f}, champion={champ_crps:.4f}).",
            )

    improved_rmse = cand_rmse < champ_rmse - 1e-12
    improved_crps = (
        champ_crps is not None and cand_crps is not None and cand_crps < champ_crps - 1e-12
    )
    if not (improved_rmse or improved_crps):
        return (
            "rejected",
            f"Rejected: candidate did not improve over champion (RMSE {cand_rmse:.4f} vs "
            f"{champ_rmse:.4f}).",
        )

    if not auto_promote:
        return (
            "rejected",
            f"Candidate passed gate (RMSE {cand_rmse:.4f} vs champion {champ_rmse:.4f}) "
            "but auto_promote_on_improvement is disabled.",
        )

    return (
        "promoted",
        f"Promoted: candidate improved/satisfied gate (RMSE {cand_rmse:.4f} vs champion "
        f"{champ_rmse:.4f}).",
    )


class RetrainScheduler:
    """Evaluates due schedules, dispatches native downloads, and enforces anti-leakage cutoffs."""

    def __init__(
        self,
        store: ObservatoryStore,
        *,
        download_dispatcher: DownloadDispatcher | None = None,
        training_runner: TrainingRunner | None = None,
        cube_path: Path | None = None,
        feed_resolver: Callable[[dict[str, str]], dict[str, Path]] | None = None,
    ) -> None:
        self._store = store
        self._download_dispatcher = download_dispatcher
        self._training_runner = training_runner
        self._cube_path = cube_path
        self._feed_resolver = feed_resolver
        self._lock = FileLock(str(store.db_path) + ".training.lock", timeout=0)
        self._bg_task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None

    def create_schedule(
        self, payload: RetrainScheduleCreate, *, now: datetime | None = None
    ) -> RetrainScheduleConfig:
        """Create a schedule and initialize its ``next_run_at`` timestamp."""
        next_run = compute_next_run_at(
            payload.interval_type, payload.interval_value, after=now or _utc_now()
        )
        return self._store.create_schedule(payload, next_run_at=next_run)

    def update_schedule(
        self,
        schedule_id: str,
        payload: RetrainScheduleUpdate,
        *,
        now: datetime | None = None,
    ) -> RetrainScheduleConfig:
        """Update a schedule and recompute ``next_run_at`` if cadence fields changed."""
        existing = self._store.get_schedule(schedule_id)
        interval_type = payload.interval_type or existing.interval_type
        interval_value = payload.interval_value or existing.interval_value
        recompute = (
            interval_type != existing.interval_type
            or interval_value != existing.interval_value
            or (payload.enabled is True and existing.next_run_at is None)
        )
        next_run = (
            compute_next_run_at(interval_type, interval_value, after=now or _utc_now())
            if recompute
            else None
        )
        return self._store.update_schedule(schedule_id, payload, next_run_at=next_run)

    def get_due_schedules(self, now: datetime | None = None) -> list[RetrainScheduleConfig]:
        """Return all enabled schedules whose ``next_run_at <= now``."""
        ref = (now or _utc_now()).astimezone(UTC)
        due: list[RetrainScheduleConfig] = []
        for sched in self._store.list_schedules():
            if not sched.enabled or sched.next_run_at is None:
                continue
            if sched.next_run_at.astimezone(UTC) <= ref:
                due.append(sched)
        return due

    def trigger_run(self, **kwargs: Any) -> RetrainRunRecord:
        """Serialize promotions across manual calls, scheduler loops and workers."""
        try:
            with self._lock:
                return self._execute(**kwargs)
        except Timeout as exc:
            raise ValueError("A retraining run is already active") from exc

    def _execute(
        self,
        *,
        schedule_id: str | None = None,
        trigger: RetrainTrigger = "manual",
        data_cutoff_date: date | None = None,
        now: datetime | None = None,
        sync_sources: bool | None = None,
        auto_promote: bool | None = None,
        max_rmse_regression_pct: float | None = None,
        targets: list[str] | None = None,
        leads: list[int] | None = None,
    ) -> RetrainRunRecord:
        """Execute a retraining run enforcing strict ``data_cutoff_date <= run_timestamp``."""
        run_ts = (now or _utc_now()).astimezone(UTC)
        cutoff = data_cutoff_date or run_ts.date()

        # STRICT ANTI-LEAKAGE: never permit a retraining cutoff later than the run date
        if cutoff > run_ts.date():
            raise ValueError(
                f"Anti-leakage violation: data_cutoff_date ({cutoff.isoformat()}) cannot exceed "
                f"run timestamp date ({run_ts.date().isoformat()})"
            )

        schedule: RetrainScheduleConfig | None = (
            self._store.get_schedule(schedule_id) if schedule_id is not None else None
        )
        do_sync = (
            sync_sources
            if sync_sources is not None
            else (schedule.sync_sources_before_retrain if schedule else False)
        )
        do_promote = (
            auto_promote
            if auto_promote is not None
            else (schedule.auto_promote_on_improvement if schedule else True)
        )
        max_reg = (
            max_rmse_regression_pct
            if max_rmse_regression_pct is not None
            else (schedule.max_rmse_regression_pct if schedule else 0.0)
        )
        target_vars: list[str] = (
            [str(v) for v in schedule.target_variables]
            if schedule
            else (targets or ["snow_cover_anomaly", "lst_anomaly"])
        )
        lead_months = list(schedule.lead_months) if schedule else (leads or [1, 2, 3])

        target_vars = sorted(set(target_vars))
        lead_months = sorted(set(lead_months))
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        record = RetrainRunRecord(
            run_id=run_id,
            schedule_id=schedule_id,
            trigger=trigger,
            status="queued",
            data_cutoff_date=cutoff,
            started_at=run_ts,
        )
        self._store.save_retrain_run(record)

        dataset_versions: dict[str, str] = {}
        model = None
        try:
            enabled_sources = self._store.list_sources(include_disabled=False)
            if self._training_runner is None and (
                self._cube_path is None or not self._cube_path.is_dir()
            ):
                raise ValueError(
                    "Configure GEOHARVEST_AI_CUBE_PATH with a prepared monthly Zarr v3 cube."
                )
            if do_sync:
                if self._download_dispatcher is None:
                    raise ValueError("Source synchronization is unavailable")
                record = record.model_copy(update={"status": "downloading_data"})
                self._store.save_retrain_run(record)
                dataset_versions = dict(self._download_dispatcher(enabled_sources, cutoff))
                if not dataset_versions:
                    raise ValueError(
                        "No enabled monthly feeds to sync. Configure a feed or disable sync."
                    )

            record = record.model_copy(
                update={"status": "training", "dataset_versions_used": dataset_versions}
            )
            self._store.save_retrain_run(record)

            if self._training_runner is not None:
                champion_metrics, candidate_metrics = self._training_runner(
                    cutoff, dataset_versions, target_vars, lead_months
                )
            else:
                from geoharvest_ai.ops.training import train_from_cube

                feeds = (
                    self._feed_resolver(dataset_versions) if do_sync and self._feed_resolver else {}
                )
                if set(feeds) != set(dataset_versions):
                    raise ValueError(
                        "Cannot train until all requested source versions are available"
                    )
                result = train_from_cube(
                    self._store,
                    self._cube_path,
                    run_id,
                    cutoff,
                    target_vars,
                    lead_months,
                    dataset_versions,
                    enabled_sources,
                    feeds,
                )
                champion_metrics, candidate_metrics, model = (
                    result.champion,
                    result.candidate,
                    result.model,
                )

            if not all(
                math.isfinite(value) and value >= 0
                for metrics in (champion_metrics, candidate_metrics)
                for value in metrics.values()
            ):
                raise ValueError("Training produced invalid scores")
            record = record.model_copy(
                update={
                    "status": "evaluating",
                    "dataset_versions_used": dataset_versions,
                    "champion_metrics": champion_metrics,
                    "candidate_metrics": candidate_metrics,
                }
            )
            self._store.save_retrain_run(record)

            final_status, decision = evaluate_champion_challenger(
                champion_metrics,
                candidate_metrics,
                auto_promote=do_promote,
                max_rmse_regression_pct=max_reg,
            )
            if model:
                if model["synthetic"]:
                    final_status = "rejected"
                    decision = "Synthetic evaluation only. Promotion disabled."
                decision = f"E06 vs {model['baseline']} through {model['last_target']}. {decision}"
            record = record.model_copy(
                update={
                    "status": final_status,
                    "promotion_decision": decision,
                    "finished_at": _utc_now(),
                }
            )
            self._store.save_retrain_run(record, model=model)
        except Exception as exc:
            record = record.model_copy(
                update={
                    "status": "failed",
                    "promotion_decision": None,
                    "error_message": str(exc),
                    "finished_at": _utc_now(),
                }
            )
            self._store.save_retrain_run(record)

        if schedule is not None:
            try:
                schedule = self._store.get_schedule(schedule.schedule_id)
            except KeyError:
                return record
            next_run = None
            if trigger == "scheduled" and schedule.next_run_at and schedule.next_run_at <= run_ts:
                next_run = compute_next_run_at(
                    schedule.interval_type, schedule.interval_value, after=run_ts
                )
            self._store.update_schedule(
                schedule.schedule_id,
                RetrainScheduleUpdate(),
                next_run_at=next_run,
                last_run_at=run_ts,
            )

        return record

    def run_due_schedules(self, now: datetime | None = None) -> list[RetrainRunRecord]:
        """Run every schedule currently due as of ``now``."""
        ref = (now or _utc_now()).astimezone(UTC)
        runs: list[RetrainRunRecord] = []
        try:
            with self._lock:
                for sched in self.get_due_schedules(ref):
                    runs.append(
                        self._execute(
                            schedule_id=sched.schedule_id,
                            trigger="scheduled",
                            data_cutoff_date=ref.date(),
                            now=ref,
                        )
                    )
        except Timeout:
            logging.getLogger(__name__).info("Training active, retrying due schedules next poll")
        return runs

    async def _background_loop(self, poll_interval_seconds: int) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self.run_due_schedules)
            except Exception:
                logging.getLogger(__name__).exception("Scheduled retraining failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=poll_interval_seconds)

    def start_background_loop(self, *, poll_interval_seconds: int = 300) -> None:
        """Start the non-blocking FastAPI lifespan scheduler loop."""
        if self._bg_task is not None and not self._bg_task.done():
            return
        with contextlib.suppress(Timeout), self._lock:
            self._store.interrupt_stale_runs()
        self._stop_event = asyncio.Event()
        self._bg_task = asyncio.create_task(self._background_loop(poll_interval_seconds))

    async def stop_background_loop(self) -> None:
        """Gracefully stop the background scheduler loop on FastAPI shutdown."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._bg_task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._bg_task
            self._bg_task = None


__all__ = [
    "DownloadDispatcher",
    "RetrainScheduler",
    "TrainingRunner",
    "compute_next_run_at",
    "evaluate_champion_challenger",
]
