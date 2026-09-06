"""Subscription tiers and their limits.

Gating is centralized here so every router asks the same question and
the dashboard can show the same numbers: free accounts get 1 device,
a 7-day rolling history, and 2 evidence PDFs per month (the PDF
generation itself lands in 2d; the meter is wired now so the limit is
real from day one).

Paid status comes from the billing provider (see payments.py): a user
is ``pro`` while they have an active subscription — never from a
hand-edited row.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from bark_monitor_cloud.db import iso, utcnow

TIER_FREE = "free"
TIER_PRO = "pro"

FREE_MAX_DEVICES = 1
FREE_HISTORY_DAYS = 7
FREE_PDF_PER_MONTH = 1

PRO_MAX_DEVICES = 10
PRO_HISTORY_DAYS = 90
PRO_PDF_PER_MONTH = 40


class TierLimits:
    """Limits for one tier. Plain attributes, no magic."""

    def __init__(
        self,
        tier: str,
        max_devices: int,
        history_days: int,
        pdfs_per_month: int,
    ) -> None:
        self.tier = tier
        self.max_devices = max_devices
        self.history_days = history_days
        self.pdfs_per_month = pdfs_per_month

    @property
    def is_pro(self) -> bool:
        return self.tier == TIER_PRO

    def history_cutoff(self) -> str:
        """ISO timestamp: events older than this are pruned for free."""
        return iso(utcnow() - timedelta(days=self.history_days))


_LIMITS: dict[str, TierLimits] = {
    TIER_FREE: TierLimits(
        TIER_FREE, FREE_MAX_DEVICES, FREE_HISTORY_DAYS, FREE_PDF_PER_MONTH
    ),
    TIER_PRO: TierLimits(
        TIER_PRO, PRO_MAX_DEVICES, PRO_HISTORY_DAYS, PRO_PDF_PER_MONTH
    ),
}


def limits_for(tier: str) -> TierLimits:
    return _LIMITS.get(tier, _LIMITS[TIER_FREE])


def effective_tier(connection: sqlite3.Connection, user: dict[str, Any]) -> str:
    """The tier the user is on right now.

    ``users.tier`` stays the source of truth for *intent*, but it is
    only flipped by billing events (subscription activated/expired),
    never edited directly. Reading it here keeps every endpoint and
    the /api/me payload in agreement.
    """
    return user["tier"] if user.get("tier") in (TIER_FREE, TIER_PRO) else TIER_FREE


def user_limits(connection: sqlite3.Connection, user: dict[str, Any]) -> TierLimits:
    """Limits for this user right now.

    The retention setting (BARK_CLOUD_FREE_TIER_RETENTION_DAYS)
    overrides the free tier's history window when set, so what the
    dashboard shows matches what the pruner enforces: a self-hoster
    running 30 days must not read "7-day history" off the badge.
    """
    limits = limits_for(effective_tier(connection, user))
    from bark_monitor_cloud.config import get_settings

    override = get_settings().free_tier_retention_days
    if not limits.is_pro and override > 0:
        return TierLimits(
            limits.tier, limits.max_devices, override, limits.pdfs_per_month
        )
    return limits


def month_key() -> str:
    """Current metering month (free PDF quota resets monthly)."""
    return utcnow().strftime("%Y-%m")


def pdfs_used_this_month(connection: sqlite3.Connection, user_id: int) -> int:
    """Evidence PDFs generated so far this metering month (0 when none).

    The ``pdf_meters`` table holds one row per (user, month): a count the
    evidence router increments on every generated report and gates on. A
    user with no row yet has simply used zero.
    """
    row = connection.execute(
        "SELECT count FROM pdf_meters WHERE user_id = ? AND month = ?",
        (user_id, month_key()),
    ).fetchone()
    return int(row["count"]) if row is not None else 0


def consume_pdf_meter(connection: sqlite3.Connection, user_id: int) -> None:
    """Bump one user's PDF count for the current metering month.

    Atomic upsert so it is the single write side of the meter. Callers read
    `pdfs_used_this_month` first to enforce the tier limit.
    """
    connection.execute(
        "INSERT INTO pdf_meters (user_id, month, count) VALUES (?, ?, 1)"
        " ON CONFLICT(user_id, month) DO UPDATE SET count = count + 1",
        (user_id, month_key()),
    )
