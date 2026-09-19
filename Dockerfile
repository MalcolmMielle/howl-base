# syntax=docker/dockerfile:1
# The recorder (device side): bark-monitor, bark-monitor-lite and
# bark-monitor-cloud-record. The hosted cloud server is NOT part of this image.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

# Audio path: pyaudio talks to ALSA through portaudio, and
# libasound2-plugins routes the ALSA default device to a PulseAudio server
# given by PULSE_SERVER (same route the snap's alsa-mixin takes). That is
# what carries the host microphone into the container on macOS and Windows,
# where no audio device can be passed to docker. alsa-utils and
# pulseaudio-utils ship arecord/parecord to debug the mic from inside the
# container.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libportaudio2 \
        libasound2-plugins \
        alsa-utils \
        pulseaudio-utils \
    && rm -rf /var/lib/apt/lists/*

COPY docker/asound.conf /etc/asound.conf

WORKDIR /app

# No .git in the build context, so hatch-vcs cannot derive the version from
# git metadata. Pass it explicitly, e.g.
#   docker build --build-arg BARK_MONITOR_VERSION=$(git describe --tags) .
ARG BARK_MONITOR_VERSION=0.0.0

# Install exactly uv.lock: no dev group, and the project as a wheel so the
# packaged TFLite model is copied into the venv.
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    SETUPTOOLS_SCM_PRETEND_VERSION=${BARK_MONITOR_VERSION} \
    uv sync --frozen --no-dev --no-editable

ENV PATH="/app/.venv/bin:${PATH}" \
    PULSE_SERVER=tcp:host.docker.internal:4713

# Unprivileged user so recordings in a mounted output folder are not owned
# by root. Override with --user if your host uid differs.
RUN useradd --create-home --uid 1000 bark
USER bark

CMD ["bark-monitor", "--config-file", "/config/config.json"]
