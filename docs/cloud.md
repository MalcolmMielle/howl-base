# Hosted cloud sync

> The hosted cloud is under active development and not open for sign-up
> yet. Everything below describes the behaviour you get when you point
> your device at a server running the current code.

The hosted cloud is an optional companion service for the bark monitor.
Your device keeps working exactly as before — recording, bots, local
files — and *in addition* pushes its events to the cloud, which mirrors
them and shows a dashboard with the history.

The defining property: **the cloud is a verified mirror, never the source
of truth**. All pushes are one-way (device → cloud). If the cloud is
down, or you cancel it, or you never had it: your `recording.db` is
unaffected and remains complete.

## What is synced

* **Bark, activity and recording start/stop events** — everything in the
  event store (see [where your data lives](storage.md)). Day totals shown
  on the dashboard are *derived* from these events.
* **Audio recordings are never uploaded.** Audio upload is a separate,
  opt-in consent per device (off by default) and is not active yet.
* The cloud re-computes the hash chain of every batch it receives: a
  tampered or corrupted push is rejected, not silently stored.

## Pairing a device

Each device is paired once with an 8-character pairing code:

1. On the dashboard, create a device. You get a pairing code.
2. On the device, run:

```bash
bark-monitor-cloud-pair \
    --config-file path/to/parameters.json \
    --server-url https://cloud.example.com \
    --pairing-code ABC23456
```

This exchanges the one-time code for a long-lived device token and saves
it in your [config file](record.md#set-up-the-configuration-file) under
`cloud_parameters`. Re-running the command re-pairs (useful after a
reinstall: a stable machine id stored next to the config makes the
device map back to the same cloud device).

## Enabling the sync

With `cloud_parameters` containing a `server_url` and a `device_token`
in the config file, the cloud sync is active. It combines with the
other sync options: you can keep your [Nextcloud](nextcloud.md) backup
*and* push to the hosted cloud at the same time.

Failures are non-fatal by design: if the cloud is unreachable, the
events stay on the device and are pushed later (the device remembers
what the cloud last acknowledged). Cloud problems never interrupt the
monitoring itself.

## Deleting your data

Deleting a device on the dashboard deletes every event mirrored for it,
and resets the pairing. Since the device is the source of truth, a
device that pushes again afterwards starts a fresh history on the cloud
(nothing is "restored" from the local store beyond what is recorded
after the deletion).
