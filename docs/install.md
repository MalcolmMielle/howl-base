# Install

## Snap

[![Get it from the Snap Store](https://snapcraft.io/static/images/badges/en/snap-store-black.svg)](https://snapcraft.io/bark-monitor)

Make sure the audio interfaces are connected or the microphone won't be
found — neither connects automatically. List all connections with:

```bash
snap connections bark-monitor
```

and connect the audio ones with:

```bash
sudo snap connect bark-monitor:alsa
sudo snap connect bark-monitor:audio-record
sudo snap connect bark-monitor:pulseaudio
```

The `network` and `home` interfaces connect automatically.

> **Which plug matters where.** The cloud recording service
> (`bark-monitor-cloud-record`) records straight from the ALSA devices,
> so `alsa` and `audio-record` are the ones it needs — recording starts
> at boot, before anyone logs in, with no sound server involved. The
> interactive commands (`bark-monitor`, `bark-monitor-lite`) go through
> your desktop's PulseAudio/PipeWire session, so `pulseaudio` matters
> for them. When a plug is missing, the pairing wizard's page shows the
> exact `snap connect` commands to run — and so does the service log
> (`snap logs bark-monitor.bark-monitor-cloud-record`).

> If the microphone cannot record at the configured 16 kHz, the
> recorder captures at the rate the hardware supports and resamples
> for bark detection — nothing to configure.

## Snap commands

The snap ships the full command set. Commands other than `bark-monitor`
are prefixed with the snap name:

```bash
bark-monitor                          # record with the Telegram bot
bark-monitor.bark-monitor-lite        # TFLite model, lighter on a Pi
bark-monitor.bark-monitor-cloud-pair  # pair with the hosted cloud
bark-monitor.bark-monitor-cloud-record  # record to the hosted cloud (service)
```

### Hosted cloud: nothing to launch

`bark-monitor-cloud-record` installs as an always-on service: it
starts with `snap install`, comes back after a reboot, and needs no
config file — one is created with default folders on first start.

**On a desktop, no terminal is needed at all:** the applications menu
has a *Bark Monitor — Pair with cloud* entry. Click it and the
pairing wizard opens in your browser (once paired, the same entry
opens your cloud dashboard).

**Headless (a Pi without a screen):** the service runs the wizard on
a fixed port. From any device on the same network — your phone,
your laptop — open the Pi's address, e.g.

```text
http://raspberrypi.local:8899      # or the Pi's IP: http://192.168.1.42:8899
```

and paste the pairing code from the dashboard; recording starts by
itself. Until the device is paired, the wizard also writes its exact
URL to a plain file next to the config — no admin password needed:

```bash
cat /var/snap/bark-monitor/common/pairing-url.txt
```

Once paired, the same address answers a status page instead of going
dark: `http://<device>:8899` reports that the device is paired and
offers **Unpair this device** — dropping the saved token and starting
the wizard again, no dashboard round-trip needed (handy to move the
device to another account, or to re-sell a Pi).

The same URL is in the service logs
(`snap logs bark-monitor.bark-monitor-cloud-record`), but on some
systems that command asks for an admin password. The file disappears
once the device is paired. Stop and start it like any snap
service:

```bash
snap stop bark-monitor.bark-monitor-cloud-record
snap start bark-monitor.bark-monitor-cloud-record
```

The pip package installs the same tools without the prefix, as
`bark-monitor-lite`, `bark-monitor-cloud-pair` and
`bark-monitor-cloud-record`. There it is a foreground command (still
zero-setup: the config and the pairing wizard are handled the same
way).

## Pypi

Get from pypi with `pip install bark-monitor`.

> The YamNet bark-detection model (a small TFLite model run through
> `ai-edge-litert`) is a regular dependency: both `bark-monitor` and
> `bark-monitor-lite` can record out of the box, no extras needed.
> The snap ships with it included.

## Docker

The [docker image](docker.md) runs the recorder on any laptop — Windows,
macOS or Linux — without installing Python or portaudio. The microphone is
shared with the container through PulseAudio; see the
[docker documentation](docker.md) for the per-OS setup.

## Manual install

The bark monitor relies on pyaudio and portaudio.
Start by installing gcc/g++ and portaudio.
On Ubuntu:

```bash
sudo apt install build-essential
sudo apt install portaudio19-dev
sudo apt install libolm-dev
```

Install using [UV](https://docs.astral.sh/uv/) on python 3.12 or later.
Run in the root folder:

```bash
uv sync
```

> The YamNet model and its `ai-edge-litert` runtime are regular dependencies,
> so a plain `uv sync` can record.
> For development, `uv sync --dev` also installs the test and
> documentation dependencies.
