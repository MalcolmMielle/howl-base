"""Database schema and migrations for the cloud app.

The schema is defined at **versions**: ``SCHEMA_V1`` is the 2a/2b
layout, and every later change is an explicit migration step from one
version to the next. Opening a database applies all pending steps in
order inside one transaction, then stamps the reached version in
``schema_info`` (same table/key the device store uses, so tooling can
read either side uniformly).

Downgrading is refused loudly: a newer database opened by an older
release must fail at startup instead of silently corrupting.

Version log:
- v1 (2a/2b): users, devices, consents, magic_links + tenant events.
- v2 (2c): tier-aware users (``mollie_customer_id`` for the billing
  provider), free-tier ``chain_anchor_hash`` retention bookkeeping,
  subscriptions, payments, audio_objects.
- v3 (2c): device location label - its named place (Backyard, Nursery).
- v4 (2d): evidence reports meter (``pdf_meters`` - a per-user, per-month
  count of generated evidence PDFs, gated against the tier's
  ``pdfs_per_month`` limit).
- v5: ``payments.checkout_url`` — the provider URL captured at checkout
  so a half-finished upgrade can be resumed, and repeated Upgrade
  clicks reuse the same pending payment instead of minting a fresh one
  (Mollie checkout links live ~1h; the row keeps the user's place).
- v6: Matrix integration — ``users.matrix_id``/``matrix_room_id`` link a
  user to the cloud bot's DM (registration via an unconsumed pairing
  code), ``users.matrix_cursor``/``matrix_notify_at`` drive coalesced
  bark notifications, ``devices.last_seen`` reports liveness for
  ``!status``, and ``commands`` queues recorder control commands the
  device long-polls for.
- v7: email notifications — ``users.email_notify_enabled`` opts the
  account in (dashboard toggle), ``users.email_cursor``/
  ``email_notify_at`` drive the same coalescing as the Matrix bot, and
  delivery happens at push time through the configured SMTP relay.
- v8: email digests move to a per-user schedule: ``users.email_digest_hour``
  (0-23, the user's local hour) and ``users.email_digest_tz`` (IANA
  timezone, reported by the browser) — a background loop sends each
  user's digest at their own local time, whatever the server clock
  says.
- v9: minute granularity for that schedule: ``users.email_digest_minutes``
  (minutes of the local day, 08:00 = 480). The v8 hour column is folded
  into it; a user is due once their local time of day passes it and no
  digest has gone out on their local date.
- v10: roles replace billing tiers: ``users.role`` ('user' default,
  'owner' = the operator, set only by hand in the database). The
  billing-era ``users.tier`` column and the subscriptions/payments
  tables stay untouched — removing columns would destroy the
  operator's historical data for no benefit; the code simply stopped
  reading them when Mollie was removed.
- v11: the waitlist — one row per email (``waitlist``), collected by
  the public ``POST /waitlist`` for people who want more than the
  free tier. Emails are the operator's to read (owner-gated
  ``GET /api/waitlist`` or directly in the database); no verification
  or mailing happens from the cloud itself.
- v12: ``devices.recording_state`` — what the device's command poller
  last reported the recorder doing ('recording'/'paused'/'stopped'),
  sent along with every ``GET /devices/commands`` long-poll. It is
  what the dashboard's recording-control buttons reflect; NULL on
  devices whose recorder predates the report.
"""

import sqlite3

from bark_events import EVENTS_TABLE_TENANT

SCHEMA_VERSION = 12

# v1: the original 2a/2b schema, kept verbatim so migration of a v1
# database is "apply nothing, stamp version 1" and fresh databases
# still get the same tables before the v2 steps run.
SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL UNIQUE,
    tier       TEXT NOT NULL DEFAULT 'free',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    device_token  TEXT NOT NULL UNIQUE,
    pairing_code  TEXT UNIQUE,
    device_uid    TEXT UNIQUE,
    acked_event_id INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

{events_table}

CREATE TABLE IF NOT EXISTS consents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    audio_consent INTEGER NOT NULL DEFAULT 0,
    granted_at  TEXT,
    withdrawn_at TEXT
);
CREATE TABLE IF NOT EXISTS magic_links (
    token      TEXT PRIMARY KEY,
    email      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
""".format(events_table=EVENTS_TABLE_TENANT)

# v2 (2c): billing + retention + audio storage.
SCHEMA_V2 = """
ALTER TABLE users ADD COLUMN mollie_customer_id TEXT;

CREATE TABLE IF NOT EXISTS chain_anchors (
    device_id   INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    anchor_hash TEXT NOT NULL,
    pruned_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider       TEXT NOT NULL,
    provider_ref   TEXT NOT NULL UNIQUE,
    status         TEXT NOT NULL,
    tier           TEXT NOT NULL DEFAULT 'pro',
    current_period_start TEXT NOT NULL,
    current_period_end   TEXT NOT NULL,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,
    provider_ref TEXT NOT NULL UNIQUE,
    amount       TEXT NOT NULL,
    currency     TEXT NOT NULL,
    status       TEXT NOT NULL,
    paid_at      TEXT,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audio_objects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    event_hash  TEXT NOT NULL UNIQUE,
    filename    TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  TEXT NOT NULL
);
"""

SCHEMA_V3 = """
ALTER TABLE devices ADD COLUMN location TEXT;
"""

SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS pdf_meters (
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    month     TEXT NOT NULL,
    count     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, month)
);
"""

SCHEMA_V5 = """
ALTER TABLE payments ADD COLUMN checkout_url TEXT;
"""

SCHEMA_V6 = """
ALTER TABLE users ADD COLUMN matrix_id TEXT;
ALTER TABLE users ADD COLUMN matrix_room_id TEXT;
ALTER TABLE users ADD COLUMN matrix_notify_at TEXT;
ALTER TABLE users ADD COLUMN matrix_cursor INTEGER NOT NULL DEFAULT 0;
ALTER TABLE devices ADD COLUMN last_seen TEXT;

CREATE TABLE IF NOT EXISTS commands (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id  INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    command    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    fetched_at TEXT
);
"""

SCHEMA_V7 = """
ALTER TABLE users ADD COLUMN email_notify_enabled INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN email_cursor INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN email_notify_at TEXT;
"""

SCHEMA_V8 = """
ALTER TABLE users ADD COLUMN email_digest_hour INTEGER NOT NULL DEFAULT 8;
ALTER TABLE users ADD COLUMN email_digest_tz TEXT;
"""

SCHEMA_V9 = """
ALTER TABLE users ADD COLUMN email_digest_minutes INTEGER NOT NULL DEFAULT 480;
UPDATE users SET email_digest_minutes = email_digest_hour * 60;
"""

SCHEMA_V10 = """
ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user';
"""

SCHEMA_V11 = """
CREATE TABLE IF NOT EXISTS waitlist (
    email      TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
"""

SCHEMA_V12 = """
ALTER TABLE devices ADD COLUMN recording_state TEXT;
"""


MIGRATIONS: dict[int, str] = {
    # 1 -> 2: run the v2 DDL. Safe on a v1 database (all steps are
    # ADD COLUMN / IF NOT EXISTS); a fresh database also passes through
    # here after SCHEMA_V1 was applied.
    1: SCHEMA_V2,
    # 2 -> 3: add the device location column. Safe on an existing v2
    # database (plain ADD COLUMN); a fresh database passes through here
    # after SCHEMA_V1/V2 already created the devices table.
    2: SCHEMA_V3,
    # 3 -> 4: add the evidence PDF meter (``pdf_meters``). Safe on an
    # existing v3 database (plain CREATE TABLE IF NOT EXISTS); a fresh
    # database passes through this after SCHEMA_V1/V2/V3 already ran.
    3: SCHEMA_V4,
    # 4 -> 5: persist the checkout URL on payment rows so abandoned
    # upgrades can be resumed. ADD COLUMN on an existing v4 database;
    # fresh databases get it via the payments table in SCHEMA_V2.
    4: SCHEMA_V5,
    # 5 -> 6: Matrix bot integration (see the v6 entry in the version
    # log). ADD COLUMN / CREATE TABLE IF NOT EXISTS — safe on an
    # existing v5 database.
    5: SCHEMA_V6,
    # 6 -> 7: email notifications (see the v7 entry in the version log).
    # Plain ADD COLUMN — safe on an existing v6 database.
    6: SCHEMA_V7,
    # 7 -> 8: per-user digest schedule (see the v8 entry in the version
    # log). Plain ADD COLUMN — safe on an existing v7 database.
    7: SCHEMA_V8,
    # 8 -> 9: minute granularity for the digest schedule (see the v9
    # entry in the version log).
    8: SCHEMA_V9,
    # 9 -> 10: roles replace billing tiers (see the v10 entry in the
    # version log). Plain ADD COLUMN — safe on an existing v9
    # database; existing accounts become 'user' (the free tier).
    9: SCHEMA_V10,
    # 10 -> 11: the waitlist (see the v11 entry in the version log).
    # CREATE TABLE IF NOT EXISTS — safe on an existing v10 database.
    10: SCHEMA_V11,
    # 11 -> 12: recorder state reporting (see the v12 entry in the
    # version log). Plain ADD COLUMN — safe on an existing v11 database.
    11: SCHEMA_V12,
}


def apply_schema(connection: sqlite3.Connection) -> int:
    """Create or migrate the schema; returns the applied version.

    ``schema_info`` is created first (it holds the version itself).
    Databases from before schema versioning (2a/2b) have no
    ``schema_info`` row: they are stamped v1 and migrated from there.
    """
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_info (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    row = connection.execute(
        "SELECT value FROM schema_info WHERE key = 'version'"
    ).fetchone()
    if row is None:
        version = 1
        connection.executescript(SCHEMA_V1)
        connection.execute(
            "INSERT INTO schema_info (key, value) VALUES ('version', ?)",
            (str(version),),
        )
    else:
        version = int(row[0])

    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database uses schema version {version}, newer than this "
            f"bark-monitor-cloud release supports ({SCHEMA_VERSION}). "
            "Update the server."
        )

    while version < SCHEMA_VERSION:
        connection.executescript(MIGRATIONS[version])
        version += 1
        connection.execute(
            "UPDATE schema_info SET value = ? WHERE key = 'version'",
            (str(version),),
        )
    connection.commit()  # standalone users need it; the app commits anyway
    return version
