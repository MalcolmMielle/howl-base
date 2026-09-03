"""Device-side sync client for the hosted bark_monitor cloud.

Push-only by design: the local event store stays the source of truth
and `load_state` returns None, so the cloud mirror can never overwrite
local history. The device pushes the events after its acked head on
every `update_file` call (the recorder calls it after each batch of
appends) and stores the acked device-local event id.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import requests

from bark_monitor import logger
from bark_monitor.base_sync import BaseSync

from bark_monitor.storage.event_store import EventStore

class BarkCloudSync(BaseSync):
    """Sync the event store to the bark_monitor cloud (push-only)."""

    def __init__(
        self,
        server_url: str,
        device_token: str,
        batch_size: int = 500,
        timeout: float = 30.0,
    ) -> None:
        """
        :param server_url: cloud base URL, e.g. ``https://api.example.com``
        :param device_token: long-lived token from pairing
        :param batch_size: max events per push request
        """
        self._server = server_url.rstrip("/")
        self._token = device_token
        self._batch_size = batch_size
        self._timeout = timeout
        self._ack_file: Path | None = None
        self._acked_event_id = 0
        super().__init__()

    # -- BaseSync interface ------------------------------------------------

    def update_file(self, file_path: Path) -> None:
        """Push new events from the event store at `file_path`.

        `file_path` is the recording.db of the output folder the
        recorder passed to the sync service. Failures are logged and
        swallowed: cloud problems must never interrupt monitoring.
        """
        store = EventStore(file_path.parent)
        try:
            self._push_new_events(store)
        except Exception as error:  # noqa: BLE001
            logger.warning(f"cloud sync failed, will retry next tick: {error}")

    def save_audio(self, audio_folder: Path) -> None:
        """Audio upload is opt-in per device (GDPR) and arrives in 2c."""
        # Implemented with the R2 signed-URL flow in Phase 2c.

    def load_state(self) -> bytes | None:
        """The cloud never writes back: local store is the truth."""
        return None

    def status(self) -> str:
        return f"bark_monitor cloud at {self._server}"

    def login(self) -> tuple[bool, str]:
        return True, ""

    def login_step_2(self, text: str) -> None:
        pass

    # -- push protocol ------------------------------------------------------

    def _read_ack(self) -> int:
        if self._ack_file is not None and self._ack_file.exists():
            try:
                return int(self._ack_file.read_text().strip())
            except (OSError, ValueError):
                return 0
        return self._acked_event_id

    def _store_ack(self, event_id: int) -> None:
        self._acked_event_id = event_id
        if self._ack_file is not None:
            self._ack_file.parent.mkdir(parents=True, exist_ok=True)
            self._ack_file.write_text(str(event_id))

    def _all_events(self, store: EventStore) -> list[sqlite3.Row]:
        with store._connect() as connection:  # noqa: SLF001
            return connection.execute(
                "SELECT id, timestamp, kind, payload, prev_hash, hash"
                " FROM events ORDER BY id ASC"
            ).fetchall()


    def _push_new_events(self, store: EventStore) -> None:
        self._ack_file = store.path.parent / "cloud_ack.txt"
        acked = self._read_ack()
        rows = self._all_events(store)
        pending = [row for row in rows if row["id"] > acked]

        if not pending:
            return

        for start in range(0, len(pending), self._batch_size):
            batch = pending[start : start + self._batch_size]
            response = requests.post(
                f"{self._server}/ingest/push",
                json={
                    "events": [
                        {
                            "timestamp": row["timestamp"],
                            "kind": row["kind"],
                            "payload": json.loads(row["payload"]),
                            "prev_hash": row["prev_hash"],
                            "hash": row["hash"],
                        }
                        for row in batch
                    ],
                    "last_device_event_id": batch[-1]["id"],
                },
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=self._timeout,
            )
            response.raise_for_status()
            self._store_ack(int(response.json()["acked_event_id"]))


def pair_with_cloud(
    server_url: str, pairing_code: str, device_uid: str
) -> str:
    """Claim a pairing code; returns the device token to store in config."""
    response = requests.post(
        f"{server_url.rstrip('/')}/devices/pair",
        json={"pairing_code": pairing_code, "device_uid": device_uid},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["device_token"]


class CompositeSync(BaseSync):
    """Fan out writes to several sync services.

    Lets users keep their Nextcloud/Google Drive backup *and* add the
    hosted cloud mirror: `update_file` runs each member in order and
    one failing member never blocks the others.
    """

    def __init__(self, members: list[BaseSync]) -> None:
        self._members = members
        super().__init__()

    def update_file(self, file_path: Path) -> None:
        for member in self._members:
            try:
                member.update_file(file_path)
            except Exception as error:  # noqa: BLE001
                logger.warning(f"sync member {member} failed: {error}")

    def save_audio(self, audio_folder: Path) -> None:
        for member in self._members:
            try:
                member.save_audio(audio_folder)
            except Exception as error:  # noqa: BLE001
                logger.warning(f"sync member {member} failed: {error}")

    def load_state(self) -> bytes | None:
        # First member that returns state wins (local Nextcloud file
        # before the cloud, which never returns state).
        for member in self._members:
            state = member.load_state()
            if state is not None:
                return state
        return None

    def status(self) -> str:
        return "\n".join(member.status() for member in self._members)

    def login(self) -> tuple[bool, str]:
        return True, ""

    def login_step_2(self, text: str) -> None:
        pass
