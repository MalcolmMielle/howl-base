"""Free-tier retention pruning with chain-safety.

Deleting old events from a hash chain naively breaks verification:
every event after a deleted one has a prev_hash that points nowhere.
The pruner therefore works per device:

1. Delete events older than the user's tier cutoff.
2. Record the newest surviving event's hash in ``chain_anchors`` —
   the "genesis" for that device's chain from now on.
3. All verification paths (ingest segment checks, /api/integrity)
   verify from the anchor instead of the true genesis, so a pruned
   account stays green: the stored segment still chains correctly,
   it just starts later.

The device is unaffected (its local store keeps everything) — only
what the *cloud* retains is limited, which is exactly the tier limit
we want: "7-day history" is about what the cloud shows and stores.

Anchors are honest about what happened: a ``verified: true`` result
means "the retained chain verifies", never "nothing was ever pruned".
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from bark_events import GENESIS_HASH
from bark_monitor_cloud import tiers
from bark_monitor_cloud.config import get_settings
from bark_monitor_cloud.db import iso, utcnow


def anchor_hash(connection: sqlite3.Connection, device_id: int) -> str:
    """The hash a device's chain starts from: the retention anchor
    when one exists, the true genesis otherwise."""
    row = connection.execute(
        "SELECT anchor_hash FROM chain_anchors WHERE device_id = ?", (device_id,)
    ).fetchone()
    return GENESIS_HASH if row is None else row["anchor_hash"]


def anchored_verify_chain(
    connection: sqlite3.Connection, device_id: int, events: list[dict[str, Any]]
) -> bool:
    """verify_chain, but starting from the device's anchor.

    ``events`` are the device's rows oldest-first (with the raw string
    payload). The first event must chain from the anchor; everything
    after must chain from each other.
    """
    from bark_events import verify_segment

    start = anchor_hash(connection, device_id)
    return verify_segment(events, start) is not None


def prune_device_events(
    connection: sqlite3.Connection, device_id: int, cutoff: str
) -> int:
    """Delete one device's events older than ``cutoff``.

    Sets the chain anchor to the first surviving event's ``prev_hash``
    (verification starts there — the event before it was deleted).
    Returns the number of deleted events. 0 deleted = no anchor write.
    """
    first = connection.execute(
        "SELECT prev_hash FROM events WHERE device_id = ? AND timestamp >= ?"
        " ORDER BY id ASC LIMIT 1",
        (device_id, cutoff),
    ).fetchone()
    anchor = first["prev_hash"] if first is not None else GENESIS_HASH

    deleted = connection.execute(
        "DELETE FROM events WHERE device_id = ? AND timestamp < ?",
        (device_id, cutoff),
    ).rowcount
    if deleted:
        connection.execute(
            "INSERT OR REPLACE INTO chain_anchors (device_id, anchor_hash,"
            " pruned_at) VALUES (?, ?, ?)",
            (device_id, anchor, iso(utcnow())),
        )
    return int(deleted or 0)

def prune_user(connection: sqlite3.Connection, user: dict[str, Any]) -> int:
    """Prune every device of one user according to their tier.

    Returns total deleted events. Pro users: cutoff 10 years — a no-op
    by design (nothing gets deleted short of a decade).

    Kill switch: ``BARK_CLOUD_FREE_TIER_RETENTION_DAYS=0`` (the default)
    disables pruning entirely — self-hosters keep everything.
    """
    override = get_settings().free_tier_retention_days
    if override <= 0:
        return 0  # disabled: keep everything
    limits = tiers.user_limits(connection, user)
    cutoff = (
        iso(utcnow() - timedelta(days=override))
        if not limits.is_pro
        else limits.history_cutoff()
    )
    devices = connection.execute(
        "SELECT id FROM devices WHERE user_id = ?", (user["id"],)
    ).fetchall()
    total = 0
    for device in devices:
        total += prune_device_events(connection, device["id"], cutoff)
    connection.commit()
    return total


def prune_all(connection: sqlite3.Connection) -> int:
    """Prune every user (the maintenance task / startup sweep)."""
    users = connection.execute("SELECT * FROM users").fetchall()
    total = 0
    for user in users:
        total += prune_user(connection, dict(user))
    return total


def verify_still_chains(
    connection: sqlite3.Connection, device_id: int
) -> bool:
    """Sanity check used by tests and the pruner itself."""
    rows = connection.execute(
        "SELECT timestamp, kind, payload, prev_hash, hash FROM events"
        " WHERE device_id = ? ORDER BY id ASC",
        (device_id,),
    ).fetchall()
    events = [
        {
            "timestamp": row["timestamp"],
            "kind": row["kind"],
            "payload": row["payload"],
            "prev_hash": row["prev_hash"],
            "hash": row["hash"],
        }
        for row in rows
    ]
    return anchored_verify_chain(connection, device_id, events)
