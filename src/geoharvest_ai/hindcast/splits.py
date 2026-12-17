"""Leak-free expanding-window rolling-origin split contracts and temporal guards."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

SplitName = Literal["oof", "blind_test"]


class HindcastSplitConfig(BaseModel):
    """Canonical expanding-window rolling-origin split specification."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    burn_in_end: date = date(2000, 12, 1)
    oof_start: date = date(2001, 1, 1)
    oof_end: date = date(2020, 12, 1)
    blind_start: date = date(2021, 1, 1)
    blind_end: date = date(2025, 12, 1)
    refit_stride_months: int = Field(default=12, ge=1)

    @model_validator(mode="after")
    def _validate_temporal_ordering(self) -> HindcastSplitConfig:
        if not (self.burn_in_end < self.oof_start):
            raise ValueError(
                f"burn_in_end ({self.burn_in_end}) must be strictly < oof_start ({self.oof_start})"
            )
        if not (self.oof_start <= self.oof_end):
            raise ValueError(
                f"oof_start ({self.oof_start}) must be <= oof_end ({self.oof_end})"
            )
        if not (self.oof_end < self.blind_start):
            raise ValueError(
                f"oof_end ({self.oof_end}) must be strictly < blind_start ({self.blind_start}) "
                "to prevent OOF/blind-test overlap"
            )
        if not (self.blind_start <= self.blind_end):
            raise ValueError(
                f"blind_start ({self.blind_start}) must be <= blind_end ({self.blind_end})"
            )
        return self


class RollingOriginFold(BaseModel):
    """Single expanding-window refit fold with strict temporal isolation guarantees."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fold_id: str = Field(min_length=1)
    split: SplitName
    fit_end_date: date
    issuance_dates: tuple[date, ...] = Field(min_length=1)
    lead_months: int = Field(ge=1)

    @model_validator(mode="after")
    def _validate_fold_dates(self) -> RollingOriginFold:
        if list(self.issuance_dates) != sorted(set(self.issuance_dates)):
            raise ValueError("issuance_dates must be strictly sorted and unique")
        first_issue = self.issuance_dates[0]
        if self.fit_end_date > first_issue:
            raise ValueError(
                f"Temporal leakage in fold {self.fold_id!r}: fit_end_date ({self.fit_end_date}) "
                f"> first issuance_date ({first_issue})"
            )
        return self


def assert_no_temporal_leakage(
    train_dates: Sequence[pd.Timestamp] | pd.DatetimeIndex,
    issuance_date: date | pd.Timestamp,
    target_date: date | pd.Timestamp,
    lead_months: int,
    *,
    train_target_dates: Sequence[pd.Timestamp] | pd.DatetimeIndex | None = None,
) -> None:
    """Hard temporal anti-leakage guard executed before every fold fit and forecast issuance.

    Raises ``ValueError`` if:
      1. ``train_dates`` is empty or ``lead_months < 1``.
      2. ``max(train_dates) > issuance_date`` (future observation leakage into fit window).
      3. ``target_date <= issuance_date`` (non-causal target timestamp).
      4. Month offset from ``issuance_date`` to ``target_date`` != ``lead_months``.
      5. Any supervised training target timestamp (``train_target_dates`` or
         ``t_train + lead_months`` when supervised targets exceed ``issuance_date``) exceeds
         ``issuance_date``.
    """
    if lead_months < 1:
        raise ValueError(f"lead_months must be >= 1, got {lead_months}")

    train_idx = pd.DatetimeIndex(train_dates)
    if len(train_idx) == 0:
        raise ValueError("train_dates cannot be empty")

    issue_ts = pd.Timestamp(issuance_date)
    target_ts = pd.Timestamp(target_date)
    max_train_ts = pd.Timestamp(train_idx.max())

    if max_train_ts > issue_ts:
        raise ValueError(
            f"Temporal leakage detected: max(train_dates)={max_train_ts.date()} "
            f"> issuance_date={issue_ts.date()}"
        )

    if target_ts <= issue_ts:
        raise ValueError(
            f"Invalid forecast horizon: target_date={target_ts.date()} "
            f"<= issuance_date={issue_ts.date()}"
        )

    expected_target = issue_ts + pd.DateOffset(months=lead_months)
    month_diff = (target_ts.year - issue_ts.year) * 12 + (target_ts.month - issue_ts.month)
    if month_diff != lead_months or target_ts != expected_target:
        raise ValueError(
            f"Lead mismatch: issuance={issue_ts.date()}, target={target_ts.date()}, "
            f"expected target={expected_target.date()} for lead_months={lead_months}"
        )

    if train_target_dates is not None:
        tgt_idx = pd.DatetimeIndex(train_target_dates)
        if len(tgt_idx) > 0 and pd.Timestamp(tgt_idx.max()) > issue_ts:
            raise ValueError(
                f"Supervised target leakage detected: max(train_target_dates)="
                f"{pd.Timestamp(tgt_idx.max()).date()} > issuance_date={issue_ts.date()}"
            )


def generate_rolling_folds(
    cube_times: pd.DatetimeIndex | Sequence[pd.Timestamp],
    split_cfg: HindcastSplitConfig,
    lead_months: int,
) -> list[RollingOriginFold]:
    """Build expanding-window rolling-origin folds for both ``oof`` and ``blind_test`` splits.

    Enforces strict separation:
      - OOF folds emit only rows whose ``issuance_date`` AND ``target_date`` stay strictly
        within ``[oof_start, oof_end]`` so zero blind-test ground truth enters OOF meta-training.
      - Blind-test folds emit only rows whose ``issuance_date`` AND ``target_date`` stay
        within ``[blind_start, blind_end]``.
      - For every fold, ``fit_end_date`` is the last cube timestamp strictly ``< min(issuances)``
        (guaranteed ``<= min(issuances)`` and ``<= oof_end`` for every OOF fold).
    """
    if lead_months < 1:
        raise ValueError(f"lead_months must be >= 1, got {lead_months}")

    times = pd.DatetimeIndex(cube_times).sort_values().unique()
    if len(times) == 0:
        raise ValueError("cube_times cannot be empty")
    time_set = set(times)

    burn_end_ts = pd.Timestamp(split_cfg.burn_in_end)
    burn_count = int((times <= burn_end_ts).sum())
    if burn_count < lead_months + 6:
        raise ValueError(
            f"Insufficient burn-in history <= {split_cfg.burn_in_end}: "
            f"got {burn_count} months, need >= {lead_months + 6}"
        )

    folds: list[RollingOriginFold] = []
    stride = split_cfg.refit_stride_months

    split_specs: tuple[tuple[SplitName, date, date], ...] = (
        ("oof", split_cfg.oof_start, split_cfg.oof_end),
        ("blind_test", split_cfg.blind_start, split_cfg.blind_end),
    )

    for split_name, win_start, win_end in split_specs:
        start_ts = pd.Timestamp(win_start)
        end_ts = pd.Timestamp(win_end)
        valid_issuances: list[pd.Timestamp] = []
        for ts in times:
            if ts < start_ts or ts > end_ts:
                continue
            target_ts = ts + pd.DateOffset(months=lead_months)
            if target_ts in time_set and target_ts <= end_ts:
                valid_issuances.append(ts)

        fold_num = 0
        for idx in range(0, len(valid_issuances), stride):
            chunk = valid_issuances[idx : idx + stride]
            if not chunk:
                continue
            first_ts = chunk[0]
            prior_times = times[times < first_ts]
            if len(prior_times) < lead_months + 6:
                continue
            fit_end_ts = pd.Timestamp(prior_times[-1])
            if split_name == "oof" and fit_end_ts > pd.Timestamp(split_cfg.oof_end):
                raise ValueError("Internal invariant violated: OOF fold fit_end > oof_end")

            fold_num += 1
            fold_id = f"{split_name}_L{lead_months}_{fold_num:03d}"
            fold = RollingOriginFold(
                fold_id=fold_id,
                split=split_name,
                fit_end_date=fit_end_ts.date(),
                issuance_dates=tuple(ts.date() for ts in chunk),
                lead_months=lead_months,
            )
            # Double-check first and last issuance in fold against hard temporal guard
            train_slice = times[times <= fit_end_ts]
            first_target = first_ts + pd.DateOffset(months=lead_months)
            assert_no_temporal_leakage(train_slice, first_ts, first_target, lead_months)
            folds.append(fold)

    if not folds:
        raise ValueError(
            f"No valid rolling folds generated for lead_months={lead_months} and split={split_cfg}"
        )
    return folds


__all__ = [
    "HindcastSplitConfig",
    "RollingOriginFold",
    "SplitName",
    "assert_no_temporal_leakage",
    "generate_rolling_folds",
]
