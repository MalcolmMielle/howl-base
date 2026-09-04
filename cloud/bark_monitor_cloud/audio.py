"""Audio storage: local disk or Cloudflare R2 (S3-compatible).

Devices record FLAC (lossless, ~50% smaller than WAV) and upload it
directly to storage. Two backends behind one interface:

- `LocalAudioStorage` — files under ``<db dir>/audio/``; the served
  URL is an authenticated API route that streams the file. Dev,
  tests, and small self-hosted deployments.
- `R2AudioStorage` — Cloudflare R2. The device gets a **presigned
  SigV4 PUT URL** (15 min) and uploads straight to the bucket; the
  cloud never proxies the bytes. Downloads stream through a
  presigned GET (also 15 min) via an authenticated redirect.

Both keep the metadata rows (``audio_objects``) identical, so nothing
else in the app knows which backend is active.

The SigV4 implementation is stdlib-only (hmac/sha256/urllib): R2 is
S3-compatible and accepts the same presigned-query format
(``X-Amz-Signature``) as S3. Bucket keys are
``audio/<device_id>/<event_hash>.flac`` — deterministic (device-side
idempotent retries) and erasable per device (GDPR).
"""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError

from bark_monitor_cloud.config import get_settings

PRESIGN_TTL_SECONDS = 15 * 60
"""Presigned upload/download URL lifetime."""


class AudioError(Exception):
    """Storage backend refused or failed."""


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _amz_date(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _date_stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%d")


def _sigv4_presign(
    method: str,
    endpoint: str,
    region: str,
    access_key_id: str,
    secret_access_key: str,
    bucket: str,
    key: str,
    ttl_seconds: int,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """Presign one request with AWS SigV4 query auth (S3/R2 dialect).

    Builds the canonical request for an unsigned-payload GET/PUT with
    query-string auth, derives the signing key per the SigV4 spec, and
    returns the full URL with ``X-Amz-Signature`` appended.
    """
    service = "s3"
    host = endpoint
    scheme = "https"
    # Virtual-hosted style: bucket.endpoint (R2's recommended form).
    url = f"{scheme}://{bucket}.{host}/{key}"

    now = _now()
    amz_date = _amz_date(now)
    date_stamp = _date_stamp(now)
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    credential = urllib.parse.quote(f"{access_key_id}/{credential_scope}", safe="")

    headers = {"host": f"{bucket}.{host}"}
    if extra_headers:
        headers.update(extra_headers)

    signed_headers = ";".join(sorted(h.lower() for h in headers))
    canonical_headers = "".join(
        f"{name.lower()}:{headers[name].strip()}\n" for name in sorted(headers)
    )

    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": credential,
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(ttl_seconds),
        "X-Amz-SignedHeaders": signed_headers,
    }
    canonical_query = "&".join(
        f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(v, safe='')}"
        for k, v in sorted(query.items())
    )

    payload_hash = hashlib.sha256(b"").hexdigest()  # unsigned payload
    canonical_request = "\n".join(
        [
            method,
            f"/{key}",
            canonical_query,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _hmac(("AWS4" + secret_access_key).encode("utf-8"), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, service)
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(
        k_signing, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    return f"{url}?{canonical_query}&X-Amz-Signature={signature}"


class AudioStorage(Protocol):
    """The storage seam: put-URL, get-URL, delete, per-device erase."""

    def presign_upload(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str
    ) -> str:
        """A URL the device can PUT the FLAC to (short-lived)."""

    def download_url(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str
    ) -> str:
        """A URL the user can stream the FLAC from (short-lived)."""

    def delete_device_audio(
        self, connection: sqlite3.Connection, device_id: int
    ) -> int:
        """Delete every stored audio object of one device (GDPR)."""


# --------------------------------------------------------------------- #
# Local disk
# --------------------------------------------------------------------- #


class LocalAudioStorage:
    """Files on disk, served through the authenticated API route.

    The "presigned upload URL" is the app's own authenticated upload
    endpoint (the device already holds a device token, which is a
    stronger credential than any presigned URL). The download URL is
    the app's own streaming route. Same interface as R2, zero config.
    """

    def __init__(self, root: Path) -> None:
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, device_id: int, event_hash: str) -> Path:
        folder = self._root / str(device_id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{event_hash}.flac"

    def presign_upload(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str
    ) -> str:
        # The device PUTs to the app itself: the ingest router
        # exposes /ingest/audio/<event_hash> (device-token auth).
        return f"/ingest/audio/{event_hash}"

    def download_url(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str
    ) -> str:
        return f"/api/audio/{device_id}/{event_hash}"

    def file_path(self, device_id: int, event_hash: str) -> Path:
        return self._path(device_id, event_hash)

    def store(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str,
        data: bytes,
    ) -> None:
        """Write bytes (the local upload endpoint uses this directly)."""
        from bark_monitor_cloud.db import iso, utcnow

        path = self._path(device_id, event_hash)
        path.write_bytes(data)
        connection.execute(
            "INSERT OR IGNORE INTO audio_objects (device_id, event_hash,"
            " filename, size_bytes, created_at) VALUES (?, ?, ?, ?, ?)",
            (device_id, event_hash, path.name, len(data), iso(utcnow())),
        )
        connection.commit()

    def delete_device_audio(
        self, connection: sqlite3.Connection, device_id: int
    ) -> int:
        rows = connection.execute(
            "SELECT event_hash FROM audio_objects WHERE device_id = ?",
            (device_id,),
        ).fetchall()
        for row in rows:
            path = self._root / str(device_id) / f"{row['event_hash']}.flac"
            path.unlink(missing_ok=True)
        connection.execute(
            "DELETE FROM audio_objects WHERE device_id = ?", (device_id,)
        )
        connection.commit()
        return len(rows)


# --------------------------------------------------------------------- #
# Cloudflare R2
# --------------------------------------------------------------------- #


class R2AudioStorage:
    """Audio blobs in Cloudflare R2 via SigV4 presigned URLs.

    Config (BARK_CLOUD_R2_*): account id, access key id + secret (R2
    token), bucket, and optionally a public base for the endpoint.
    The cloud presigns PUT/GET URLs; bytes flow device -> R2 -> user
    without ever passing through the app.
    """

    def __init__(
        self,
        account_id: str,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
    ) -> None:
        self._account_id = account_id
        self._access_key_id = access_key_id
        self._secret = secret_access_key
        self._bucket = bucket

    def _object_key(self, device_id: int, event_hash: str) -> str:
        return f"audio/{device_id}/{event_hash}.flac"

    def _endpoint(self) -> str:
        public = get_settings().r2_public_base
        if public:
            return public.rstrip("/").removeprefix("https://")
        return f"{self._account_id}.r2.cloudflarestorage.com"

    def _region(self) -> str:
        return "auto"

    def _presign(self, method: str, key: str) -> str:
        return _sigv4_presign(
            method,
            self._endpoint(),
            self._region(),
            self._access_key_id,
            self._secret,
            self._bucket,
            key,
            PRESIGN_TTL_SECONDS,
        )

    def presign_upload(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str
    ) -> str:
        key = self._object_key(device_id, event_hash)
        url = self._presign("PUT", key)
        from bark_monitor_cloud.db import iso, utcnow

        connection.execute(
            "INSERT OR IGNORE INTO audio_objects (device_id, event_hash,"
            " filename, size_bytes, created_at) VALUES (?, ?, ?, 0, ?)",
            (device_id, event_hash, f"{event_hash}.flac", iso(utcnow())),
        )
        connection.commit()
        return url

    def download_url(
        self, connection: sqlite3.Connection, device_id: int, event_hash: str
    ) -> str:
        row = connection.execute(
            "SELECT 1 FROM audio_objects WHERE device_id = ? AND event_hash = ?",
            (device_id, event_hash),
        ).fetchone()
        if row is None:
            raise AudioError("no such audio object")
        return self._presign("GET", self._object_key(device_id, event_hash))

    def delete_device_audio(
        self, connection: sqlite3.Connection, device_id: int
    ) -> int:
        """Delete every object of the device. R2 has no bulk delete in
        the plain REST API, so this presigns DELETE per key (fine for
        the free-tier volume; a batch API can come later)."""
        rows = connection.execute(
            "SELECT event_hash FROM audio_objects WHERE device_id = ?",
            (device_id,),
        ).fetchall()
        for row in rows:
            key = self._object_key(device_id, row["event_hash"])
            url = self._presign("DELETE", key)
            request = urllib.request.Request(url, method="DELETE")
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    response.read()
            except HTTPError:
                pass  # already gone; the local row is deleted anyway
        connection.execute(
            "DELETE FROM audio_objects WHERE device_id = ?", (device_id,)
        )
        connection.commit()
        return len(rows)


def build_audio_storage(db_path: str) -> AudioStorage:
    """Pick the configured backend: r2 when configured, else local."""
    settings = get_settings()
    if (
        settings.audio_storage == "r2"
        and settings.r2_account_id
        and settings.r2_access_key_id
        and settings.r2_secret_access_key
        and settings.r2_bucket
    ):
        return R2AudioStorage(
            settings.r2_account_id,
            settings.r2_access_key_id,
            settings.r2_secret_access_key,
            settings.r2_bucket,
        )
    return LocalAudioStorage(Path(db_path).parent / "audio")
