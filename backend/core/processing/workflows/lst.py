"""Daytime Landsat 8 C2 L2SP numbers and same-calendar-month reference."""
import numpy as np


def decode_temperature(dn, qa_pixel, st_qa, max_uncertainty_k=2.0):
    """Decode unscaled numeric input. ST_QA is in hundredths of a kelvin."""
    dn, qa_pixel, st_qa = np.broadcast_arrays(dn, qa_pixel, st_qa)
    good = (dn > 0) & np.isfinite(dn) & np.isfinite(qa_pixel) & (st_qa >= 0) & (st_qa * 0.01 <= max_uncertainty_k)
    flags = np.where(np.isfinite(qa_pixel), qa_pixel, 1).astype(np.uint16)
    good &= (flags & 0b10011111) == 0
    return np.where(good, dn * 0.00341802 + 149, np.nan)


def _mean(values, minimum):
    count = np.isfinite(values).sum(axis=0)
    total = np.where(np.isfinite(values), values, 0).sum(axis=0, dtype=np.float64)
    return np.divide(total, count, out=np.full(count.shape, np.nan), where=count >= minimum), count


def monthly_anomaly(dates, daily_k, target, reference_years, *, min_target_days, min_reference_years,
                    min_reference_days=1):
    """Daily observations are already mosaicked, calibrated and aligned to one grid."""
    values = np.asarray(daily_k, dtype=np.float64)
    if len(dates) != len(values) or len(set(dates)) != len(dates):
        raise ValueError("Supply one aligned observation per distinct date.")
    years = sorted(set(reference_years))
    if not years or min(min_reference_days, min_target_days, min_reference_years) < 1 or target[0] in years:
        raise ValueError("Choose a distinct reference period and positive minimum support.")

    def month(year, minimum):
        rows = [i for i, d in enumerate(dates) if (d.year, d.month) == (year, target[1])]
        return _mean(values[rows], minimum)

    observed, days = month(target[0], min_target_days)
    baseline, valid_years = _mean(np.stack([month(y, min_reference_days)[0] for y in years]), min_reference_years)
    return {"anomaly": observed - baseline, "baseline": baseline, "valid_days": days,
            "valid_reference_years": valid_years, "unit": "K"}
