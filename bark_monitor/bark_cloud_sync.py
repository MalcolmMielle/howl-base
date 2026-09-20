"""Device-side sync client for the hosted bark_monitor cloud.

Push-only by design: the local event store stays the source of truth
and `load_state` returns None, so the cloud mirror can never overwrite
local history. The device pushes the events after its acked head on
every `update_file` call (the recorder calls it after each batch of
appends) and stores the acked device-local event id.

Audio (Phase 2c): `save_audio` converts the recorder's WAV files to
FLAC (lossless, ~half the size) and uploads each one against its
activity event's chain hash. Upload is opt-in per device on the
cloud (audio consent) and an owner-only feature of the hosted
service; when the cloud refuses (403) the device keeps the
recording locally — which is already the default — and stops
retrying that file. The cloud may hand out a presigned R2 URL
(direct-to-bucket upload) or its own ingest path — both are plain
HTTP PUTs from the device's point of view.
"""

import io
import json
import sqlite3
from pathlib import Path

import requests
import soundfile as sf

from bark_monitor import logger
from bark_monitor.base_sync import BaseSync
from bark_monitor.recorders.recording import EVENT_KIND_ACTIVITY
from bark_monitor.storage.event_store import EventStore


def wav_to_flac(wav_path: Path) -> bytes | None:
    """Read a WAV file and return FLAC bytes (None when unreadable).

    Lossless: the FLAC decodes back to the same samples, so evidence
    audio is not degraded by syncing. Done in-memory — recordings are
    short (seconds), not whole-day files.
    """
    try:
        data, samplerate = sf.read(wav_path, dtype="int16")
        buffer = io.BytesIO()
        sf.write(buffer, data, samplerate, format="FLAC")
        return buffer.getvalue()
    except Exception as error:  # noqa: BLE001
        logger.warning(f"could not convert {wav_path.name} to FLAC: {error}")
        return None


def _append_audio_ack(ack_file: Path, event_hash: str) -> None:
    """Record one uploaded event hash so it is never re-uploaded."""
    ack_file.parent.mkdir(parents=True, exist_ok=True)
    with ack_file.open("a") as handle:
        handle.write(event_hash + "\n")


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
        """Upload the folder's recordings as FLAC (opt-in per device).

        For each WAV the recorder wrote, find the activity event that
        references it (keyed by the event's chain hash), convert to
        FLAC, ask the cloud where to PUT it, upload. Already-uploaded
        hashes are skipped via a local ack file, so this is
        idempotent across restarts. Failures are logged and swallowed
        like event pushes.
        """
        try:
            self._upload_audio(audio_folder)
        except Exception as error:  # noqa: BLE001
            logger.warning(f"audio upload failed, will retry next tick: {error}")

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

    # -- audio upload -------------------------------------------------------

    def _upload_audio(self, audio_folder: Path) -> None:
        store = EventStore(audio_folder.parent)
        ack_file = store.path.parent / "cloud_audio_ack.txt"
        acked_hashes: set[str] = set()
        if ack_file.exists():
            acked_hashes = {
                line.strip()
                for line in ack_file.read_text().splitlines()
                if line.strip()
            }

        # Map each WAV to the activity event that recorded it, keyed
        # by that event's chain hash (the cloud's audio object id).
        path_to_hash: dict[str, str] = {}
        for event in store.events(kind=EVENT_KIND_ACTIVITY):
            audio_path = event["payload"].get("audio_path", "")
            if audio_path:
                path_to_hash[Path(audio_path).name] = event["hash"]

        for wav in sorted(audio_folder.rglob("*.wav")):
            event_hash = path_to_hash.get(wav.name)
            if event_hash is None or event_hash in acked_hashes:
                continue
            flac_bytes = wav_to_flac(wav)
            if flac_bytes is None:
                continue
            response = requests.post(
                f"{self._server}/ingest/audio-url",
                json={"event_hash": event_hash, "size_bytes": len(flac_bytes)},
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=self._timeout,
            )
            if response.status_code == 403:
                # The cloud refuses and always will until something
                # changes server-side: either audio consent is not
                # granted for this device, or the account's plan does
                # not include audio (free tier — the recording stays
                # here, which is already the default). The refusal
                # carries a human-friendly reason; log it and stop
                # asking for this file (ack it) so we don't spam the
                # server.
                try:
                    detail = response.json()["detail"]
                    reason = (
                        detail["message"] if isinstance(detail, dict) else str(detail)
                    )
                except (ValueError, KeyError, TypeError):
                    reason = "the cloud does not accept this upload"
                logger.warning(f"audio upload refused, kept locally: {reason}")
                acked_hashes.add(event_hash)
                _append_audio_ack(ack_file, event_hash)
                continue
            response.raise_for_status()
            upload_url = response.json()["upload_url"]
            # Local backend: the URL is a relative path on the cloud
            # app itself (device token required); presigned R2 URLs
            # are absolute and carry their own auth (no header).
            if upload_url.startswith("/"):
                upload_url = self._server + upload_url
                put = requests.put(
                    upload_url,
                    data=flac_bytes,
                    headers={"Authorization": f"Bearer {self._token}"},
                    timeout=self._timeout,
                )
            else:
                put = requests.put(
                    upload_url,
                    data=flac_bytes,
                    timeout=self._timeout,
                )
            put.raise_for_status()
            acked_hashes.add(event_hash)
            _append_audio_ack(ack_file, event_hash)


def pair_with_cloud(server_url: str, pairing_code: str, device_uid: str) -> str:
    """Claim a pairing code; returns the device token to store in config."""
    response = requests.post(
        f"{server_url.rstrip('/')}/devices/pair",
        json={"pairing_code": pairing_code, "device_uid": device_uid},
        timeout=30,
    )
    if not response.ok:
        # Surface the server's own message (FastAPI's {"detail": ...})
        # so the user sees "already paired as 'X'" rather than a bare
        # "409 Client Error: Conflict for url: ..." from raise_for_status.
        detail = None
        try:
            detail = response.json().get("detail")
        except ValueError:
            pass
        if detail:
            raise RuntimeError(str(detail))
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
