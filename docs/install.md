# Install

## Snap

[![Get it from the Snap Store](https://snapcraft.io/static/images/badges/en/snap-store-black.svg)](https://snapcraft.io/bark-monitor)

When using the snape make sure to plug all the connection or the microphone won't be found.
List all connections with:

```bash
snap connections bark-monitor
```

connect them with:

```bash
sudo snap connect bark-monitor:XXX
```

This should connect them all:

```bash
sudo snap connect bark-monitor:alsa
sudo snap connect bark-monitor:pulseaudio
sudo snap connect bark-monitor:audio-record
```

The `network` and `home` interfaces connect automatically.

## Snap commands

The snap ships the full command set. Commands other than `bark-monitor`
are prefixed with the snap name:

```bash
bark-monitor                          # record with the Telegram bot
bark-monitor.bark-monitor-lite        # TFLite model, lighter on a Pi
bark-monitor.bark-monitor-cloud-pair  # pair with the hosted cloud
bark-monitor.bark-monitor-cloud-record  # record to the hosted cloud
```

The pip package installs the same tools without the prefix, as
`bark-monitor-lite`, `bark-monitor-cloud-pair` and
`bark-monitor-cloud-record`.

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
```
