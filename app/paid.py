"""Paid GPU budget guard.

Paid means a remote ComfyUI backend (your own rented GPU), not a per-use
content-filtered API. Budgets are a local soft guard; the provider invoice is
the source of truth.
"""
from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

from . import db
from .logging_setup import event

DEFAULT_MONTHLY_USD = 10.0
DEFAULT_JOB_CAP_USD = 1.0
DEFAULT_JOB_ESTIMATE_USD = 0.50

_lock = threading.Lock()


class PaidError(ValueError):
    pass


def _number(value: Any, default: float) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


def budget() -> tuple[float, float]:
    monthly = _number(
        db.get_setting("paid_monthly_usd", str(DEFAULT_MONTHLY_USD)),
        DEFAULT_MONTHLY_USD,
    )
    cap = _number(
        db.get_setting("paid_job_cap_usd", str(DEFAULT_JOB_CAP_USD)),
        DEFAULT_JOB_CAP_USD,
    )
    return monthly, cap


def _month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def status() -> dict[str, Any]:
    monthly, cap = budget()
    summary = db.paid_summary(_month())
    spent = summary["settled_usd"]
    reserved = summary["reserved_usd"]
    used = round(spent + reserved, 4)
    return {
        "month": _month(),
        "monthly_usd": round(monthly, 2),
        "job_cap_usd": round(cap, 2),
        "spent_usd": spent,
        "reserved_usd": reserved,
        "used_usd": used,
        "remaining_usd": round(max(0.0, monthly - used), 4),
        "recent": db.paid_recent(10),
    }


def check_nsfw(enabled: bool, *, profile_allowed: bool, backend_allowed: bool) -> None:
    if enabled and not (profile_allowed and backend_allowed):
        raise PaidError(
            "This paid backend is marked SFW-only. Choose an NSFW-capable "
            "self-hosted backend or turn off NSFW mode."
        )


def estimate_for(profile: Any, backend: Any) -> float:
    value = getattr(profile, "estimate_usd", None)
    if value is None:
        value = getattr(backend, "estimate_usd", None)
    estimate = _number(value, 0.0)
    if estimate <= 0:
        hourly = _number(getattr(backend, "hourly_usd", 0.0), 0.0)
        if hourly > 0:
            estimate = hourly * 0.25  # assume ~15 minutes
    return round(estimate or DEFAULT_JOB_ESTIMATE_USD, 4)


def reserve(
    job_id: str,
    *,
    backend: str,
    profile: str,
    estimated_usd: float,
    max_usd: float = 0.0,
) -> float:
    estimate = round(max(0.0, float(estimated_usd)), 4)
    with _lock:
        monthly, cap = budget()
        if estimate > cap + 1e-9:
            event(
                "paid_refused", job_id=job_id, backend=backend, profile=profile,
                reason="job_cap", estimate=estimate, cap=cap,
            )
            raise PaidError(
                f"Estimated ${estimate:.2f} is above the ${cap:.2f} per-job cap. "
                "Lower the resolution/frames or raise the cap in Settings."
            )
        if max_usd > 0 and estimate > max_usd + 1e-9:
            event(
                "paid_refused", job_id=job_id, backend=backend, profile=profile,
                reason="max_usd", estimate=estimate, max_usd=max_usd,
            )
            raise PaidError(
                f"Estimated ${estimate:.2f} is above this profile/backend's "
                f"${max_usd:.2f} max_usd. Lower the resolution/frames or raise "
                "max_usd in its manifest or backend entry."
            )
        summary = db.paid_summary(_month())
        remaining = monthly - summary["settled_usd"] - summary["reserved_usd"]
        if remaining + 1e-9 < estimate:
            event(
                "paid_refused", job_id=job_id, backend=backend, profile=profile,
                reason="pool", estimate=estimate, remaining=round(remaining, 4),
            )
            raise PaidError(
                f"Paid pool exhausted: ${max(0.0, remaining):.2f} left, "
                f"${estimate:.2f} needed."
            )
        db.paid_insert(job_id, backend, profile, estimate)
        event(
            "paid_reserved", job_id=job_id, backend=backend, profile=profile,
            estimate=estimate, monthly=round(monthly, 2),
            remaining=round(remaining - estimate, 4),
        )
    return estimate


def settle(job_id: str, *, elapsed_ms: int | None = None, hourly_usd: float = 0.0) -> None:
    row = db.paid_for_job(job_id)
    if not row or row["state"] != "reserved":
        return
    actual = float(row["estimated_usd"])
    if hourly_usd and elapsed_ms:
        actual = hourly_usd * (elapsed_ms / 3_600_000)
    actual = round(max(0.0, actual), 4)
    db.paid_settle(job_id, actual)
    event(
        "paid_settled", job_id=job_id, backend=row.get("backend"),
        profile=row.get("profile"), estimated=float(row["estimated_usd"]),
        charged=actual, elapsed_ms=elapsed_ms, hourly_usd=hourly_usd,
    )


def release(job_id: str) -> None:
    db.paid_release(job_id)
    event("paid_released", job_id=job_id)


def for_job(job_id: str) -> dict[str, Any] | None:
    return db.paid_for_job(job_id)
