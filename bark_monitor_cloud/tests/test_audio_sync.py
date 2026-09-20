"""Device-side audio upload: WAV → FLAC → cloud, consent-gated.

Integration test: a real Phase 1 EventStore with a real WAV recording
syncs its audio to the cloud app through BarkCloudSync.save_audio.
Covers the full 2c audio contract:

- The WAV is converted to FLAC (lossless, soundfile) before upload.
- Without consent the cloud refuses (403) and the device acks the
  event hash locally so it never retries (no server spam).
- With consent the upload lands and the user can download FLAC.
- Already-uploaded hashes are never re-uploaded (ack file).
"""

import os
import sqlite3
import urllib.parse
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from bark_monitor.bark_cloud_sync import BarkCloudSync, wav_to_flac
from bark_monitor.storage.event_store import EventStore


def _client_post(client: TestClient, url: str, **kwargs: object) -> object:
    """Adapt requests.post kwargs to a TestClient call."""
    path = urllib.parse.urlparse(url).path
    response = client.post(path, json=kwargs["json"], headers=kwargs["headers"])
    response.raise_for_status = lambda: None
    return response


def _client_put(client: TestClient, url: str, **kwargs: object) -> object:
    """Adapt requests.put kwargs to a TestClient call."""
    path = urllib.parse.urlparse(url).path
    response = client.put(path, content=kwargs["data"], headers=kwargs["headers"])
    response.raise_for_status = lambda: None
    return response


def _setup_cloud(tmp_path: Path) -> tuple[TestClient, dict]:
    """A running cloud app with one user + paired device. Returns the
    client, session headers, device token and device id."""
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret-integration-0123456789abcdef"
    from bark_monitor_cloud import config
    from bark_monitor_cloud.main import create_app

    config.get_settings.cache_clear()
    app = create_app(str(tmp_path / "cloud.db"))
    client = TestClient(app)

    client.post("/auth/magic", json={"email": "dev@example.com"})
    connection = sqlite3.connect(str(tmp_path / "cloud.db"))
    connection.row_factory = sqlite3.Row
    token_row = connection.execute(
        "SELECT token FROM magic_links LIMIT 1"
    ).fetchone()
    session = client.get(
        "/auth/verify", params={"token": token_row["token"]}
    ).json()["token"]
    headers = {"Authorization": f"Bearer {session}"}

    device = client.post(
        "/devices", json={"name": "Test Pi"}, headers=headers
    ).json()
    pair = client.post(
        "/devices/pair",
        json={"pairing_code": device["pairing_code"], "device_uid": "test-uid"},
    ).json()
    # Audio upload is owner-only (free tier keeps audio on the device,
    # which is the default): the synced account here is the operator.
    connection.execute(
        "UPDATE users SET role = 'owner' WHERE email = 'dev@example.com'"
    )
    connection.commit()
    return client, {
        "headers": headers,
        "device_token": pair["device_token"],
        "device_id": device["id"],
    }


def _make_store_with_wav(folder: Path) -> tuple[EventStore, Path]:
    """A real store with one activity event referencing a real WAV."""
    audio_dir = folder / "audio" / "01-01-2025"
    audio_dir.mkdir(parents=True)
    wav = audio_dir / "recording.wav"
    samples = np.random.randint(-1000, 1000, 4000).astype(np.int16)
    sf.write(wav, samples, 16000, format="WAV")

    store = EventStore(folder)
    store.append(
        "activity",
        {"seconds": 5, "label": "Bark", "audio_path": str(wav), "uid": "x"},
    )
    return store, wav


def test_wav_to_flac_is_lossless(tmp_path: Path) -> None:
    """The FLAC decodes back to the same samples (evidence quality)."""
    wav = tmp_path / "a.wav"
    samples = np.array([0, 100, -100, 32767, -32768, 5, 5, 5], dtype=np.int16)
    sf.write(wav, samples, 16000, format="WAV")

    flac_bytes = wav_to_flac(wav)
    assert flac_bytes is not None
    assert flac_bytes[:4] == b"fLaC"
    # Smaller than the raw PCM it carries (4000 * 2 bytes).
    assert len(flac_bytes) < 4000 * 2

    decoded, _rate = sf.read(
        __import__("io").BytesIO(flac_bytes), dtype="int16"
    )
    assert np.array_equal(decoded, samples)


def test_upload_refused_without_consent_acks_locally(
    tmp_path: Path,
) -> None:
    """No consent: the cloud 403s and the device never retries."""
    client, cloud = _setup_cloud(tmp_path)
    store, wav = _make_store_with_wav(tmp_path / "device")

    sync = BarkCloudSync(
        server_url="http://test", device_token=cloud["device_token"]
    )
    calls: list[str] = []
    with mock.patch(
        "bark_monitor.bark_cloud_sync.requests.post",
        side_effect=lambda url, **kwargs: _record_and_post(
            client, calls, url, **kwargs
        ),
    ):
        sync.update_file(store.path)
        sync.save_audio(store.path.parent / "audio")
        # Second pass: the 403 must have acked the hash -> no upload
        # request for this file ever again.
        calls.clear()
        sync.save_audio(store.path.parent / "audio")

    assert calls == []  # no audio-url request on the retry

    ack_file = store.path.parent / "cloud_audio_ack.txt"
    assert ack_file.exists()
    acked = ack_file.read_text().split()
    assert len(acked) == 1  # the event hash, marked done


def _record_and_post(
    client: TestClient, calls: list[str], url: str, **kwargs: object
) -> object:
    """Record every audio-url request, delegate to the real endpoint.

    The TestClient response carries the real status code; the sync's
    403 branch sees it and acks the hash locally.
    """
    calls.append(url)
    return _client_post(client, url, **kwargs)


def test_full_upload_with_consent(tmp_path: Path) -> None:
    """Consented device: FLAC lands, user downloads it, idempotent."""
    client, cloud = _setup_cloud(tmp_path)
    store, wav = _make_store_with_wav(tmp_path / "device")

    # Grant consent for this device.
    granted = client.post(
        f"/devices/{cloud['device_id']}/audio-consent",
        params={"granted": "true"},
        headers=cloud["headers"],
    )
    assert granted.status_code == 200

    sync = BarkCloudSync(
        server_url="http://test", device_token=cloud["device_token"]
    )
    put_calls: list[bytes] = []
    with mock.patch(
        "bark_monitor.bark_cloud_sync.requests.post",
        side_effect=lambda url, **kwargs: _client_post(client, url, **kwargs),
    ), mock.patch(
        "bark_monitor.bark_cloud_sync.requests.put",
        side_effect=lambda url, **kwargs: _record_put(
            client, put_calls, url, **kwargs
        ),
    ):
        sync.update_file(store.path)
        sync.save_audio(store.path.parent / "audio")
        # Retry: everything acked, no further uploads.
        put_calls.clear()
        sync.save_audio(store.path.parent / "audio")

    assert put_calls == []

    # The FLAC is stored under the activity event's chain hash.
    connection = sqlite3.connect(str(tmp_path / "cloud.db"))
    connection.row_factory = sqlite3.Row
    row = connection.execute("SELECT * FROM audio_objects").fetchone()
    assert row is not None
    assert row["filename"].endswith(".flac")
    assert row["size_bytes"] > 0

    # The user downloads and it decodes as FLAC.
    download = client.get(
        f"/api/audio/{cloud['device_id']}/{row['event_hash']}",
        headers=cloud["headers"],
    )
    assert download.status_code == 200
    assert download.headers["content-type"] == "audio/flac"
    assert download.content[:4] == b"fLaC"
    decoded, _rate = sf.read(
        __import__("io").BytesIO(download.content), dtype="int16"
    )
    original, _orig_rate = sf.read(wav, dtype="int16")
    assert len(decoded) == len(original)


def _record_put(
    client: TestClient, put_calls: list[bytes], url: str, **kwargs: object
) -> object:
    """Delegate a PUT to the TestClient, recording the payload."""
    put_calls.append(kwargs["data"])
    return _client_put(client, url, **kwargs)
