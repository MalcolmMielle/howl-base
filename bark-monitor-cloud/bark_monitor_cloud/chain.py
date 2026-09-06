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

from __future__ import annotations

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


def head_hash_of(events: list[dict[str, Any]]) -> str:
    """Hash of the last event in a list, genesis when empty."""
    return events[-1]["hash"] if events else GENESIS_HASH
