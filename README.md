# Bark monitor

[![Get it from the Snap Store](https://snapcraft.io/static/images/badges/en/snap-store-black.svg)](https://snapcraft.io/bark-monitor)

![my dog](images/watson.jpg)

Showing my neighbor my dog doesn't bark!

Get it today: `pip install bark-monitor` or `snap install bark-monitor`.

* **Repository:** [forge.mielle.dev/MielleLabs/howl-base](https://forge.mielle.dev/MielleLabs/howl-base)
* **Website & hosted cloud dashboard:** [howlbase.miellelabs.ch](https://howlbase.miellelabs.ch/)

## Introduction

Do you also have neighbor who accuses your dog of barking all the time, want to kick you out of your flat because of it, even though you know _it's not true_?
Do you want to know if your dog is actually noisy when you are gone but you don't (and don't want to buy) a baby cam?

Then this project is for you!

## How to use the bark monitor

The bark monitor will:

* Record your dog while you are gone.
  The recordings are saved in a folder to enable you to really show that neighbor they are full of shit.
* Monitor its barking real time and send you notifications through a Matrix bot, Telegram bot, email or RSS feed when your neighbor drives the dog crazy and they barks.
  Detection of the bark can be done using the [Yamnet](https://www.tensorflow.org/hub/tutorials/yamnet) neural network (a small TFLite model running through `ai-edge-litert`), or the amplitude of the signal.
  Using Yamnet, cats are also tracked ;).
* Store every bark in a tamper-evident event log (`recording.db`, one SQLite file to back up) and sync it to Nextcloud, Google drive, or the hosted cloud.

## Hosted cloud — Howl Base

[![The Howl Base website](images/howlbase.png)](https://howlbase.miellelabs.ch/)

The optional companion service lives at [howlbase.miellelabs.ch](https://howlbase.miellelabs.ch/):
a dashboard with your dog's full history, magic-link sign-in, and PDF evidence reports
for that neighbor.

* **Verified mirror, never the source of truth.** Events flow one way (device → cloud)
  and the cloud re-computes the hash chain of every batch — your local `recording.db`
  stays complete no matter what.
* **Pairing** is a one-time code: create a device on the dashboard, then use the GUI
  wizard on the device (`bark-monitor-cloud-pair-gui`, also in the snap's applications
  menu) or the CLI (`bark-monitor-cloud-pair`).
* **Audio stays on the device** by default; uploading recordings is a separate opt-in
  per device.
* **Self-hostable:** the cloud is `bark_monitor_cloud/` (FastAPI API + React dashboard,
  Docker image included) — point your device at your own server instead.

## Install and use

Check out the [documentation](https://docs.howlbase.miellelabs.ch/)
for information on how to [install](https://docs.howlbase.miellelabs.ch/install/),
[use](https://docs.howlbase.miellelabs.ch/record/),
[pair with the cloud](https://docs.howlbase.miellelabs.ch/cloud/),
and more.

## Contributions

Contributions are always welcome to help show my neighbor is wrong!

Code submitted should be formatted with [ruff](https://docs.astral.sh/ruff/) and the code is managed with [uv](https://docs.astral.sh/uv/).
All methods should be type hinted and return types should always be present even when it's `None`.

Documentation lives in `docs/` (mkdocs). The static site in `site/` is rebuilt
by a pre-commit hook whenever docs sources are committed — enable it once per
clone with `git config core.hooksPath .githooks`. CI only checks the build and
that `site/` is up to date. The site is served at
[docs.howlbase.miellelabs.ch](https://docs.howlbase.miellelabs.ch/) from the
server's clone of `main`.

The hosted cloud lives in `bark_monitor_cloud/` (FastAPI API + React dashboard,
self-hostable): see [the cloud docs](https://docs.howlbase.miellelabs.ch/cloud/)
and `bark_monitor_cloud/dashboard/README.md`.
If possible, submit unit tests and a picture of your dog with your PR (I also accept cat pictures as payments).
