"""Append-only, tamper-evident storage for bark monitor events.

The event store replaces the previous single JSON state file
(``recording.json``) as the source of truth. Instead of rewriting a
whole serialized object on every change---and merging whole states on
every read---events are appended to a SQLite database one at a time.

Every event is part of a hash chain: the hash of an event covers the
hash of the previous one, so any retroactive modification breaks the
chain and is detectable with `EventStore.verify_chain`.
"""

from bark_monitor.storage.event_store import EventStore

__all__ = ["EventStore"]
