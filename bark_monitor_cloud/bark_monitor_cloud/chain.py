"""Hash-chain verification for the cloud app.

The protocol itself — hashing, canonical encoding, genesis, event
kinds, verification — lives in the shared ``bark-events`` package so
the device store and the cloud mirror cannot drift apart: both sides
hash identically because there is only one implementation.

The cloud re-computes and re-verifies every pushed event: a batch is
only accepted if the chain it extends verifies, so tampering is
detected at ingest, not at report time.

This module re-exports the shared contract and adds cloud-only
helpers. Import from here inside the cloud app.
"""

from typing import Any

from bark_events import (
    EVENT_KIND_ACTIVITY as EVENT_KIND_ACTIVITY,
    EVENT_KIND_BARK as EVENT_KIND_BARK,
    EVENT_KIND_RECORDING_START as EVENT_KIND_RECORDING_START,
    EVENT_KIND_RECORDING_STOP as EVENT_KIND_RECORDING_STOP,
    GENESIS_HASH as GENESIS_HASH,
    canonical_payload as canonical_payload,
    day_totals_from_events as day_totals_from_events,
    hash_event as hash_event,
    verify_chain as verify_chain,
    verify_segment as verify_segment,
)


RECORDING_EVENT_KINDS = frozenset(
    {EVENT_KIND_RECORDING_START, EVENT_KIND_RECORDING_STOP}
)
"""Device bookkeeping kinds: mirrored for chain integrity, but not
what "events mirrored" means to a user (see `mirrored_event_count`)."""


def mirrored_event_count(events: list[dict[str, Any]]) -> int:
    """Count the dog-related events (barks, activities) in a chain.

    Recording start/stop events are part of the chain — the mirror
    stores and verifies them like any other event — but they only say
    the device booted or shut down. The dashboard stat and the
    evidence PDF count events the way a user reads them: a device
    that has only been switched on and off shows 0 events mirrored.
    """
    return sum(1 for event in events if event["kind"] not in RECORDING_EVENT_KINDS)


def head_hash_of(events: list[dict[str, Any]]) -> str:
    """Hash of the last event in a list, genesis when empty."""
    return events[-1]["hash"] if events else GENESIS_HASH
