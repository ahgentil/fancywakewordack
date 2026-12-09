FROM ghcr.io/home-assistant/base-debian:bookworm

# Set shell
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Where the Linux Voice Assistant fork lives on GitHub and which version to build.
# Point LVA_REPOSITORY at the fork when it sits somewhere else (it must be public,
# the Home Assistant add-on store clones it without credentials).
ARG LVA_VERSION=0.7.0
ARG LVA_REPOSITORY=https://github.com/ahgentil/FancyWakewordLinuxVoiceAssistant

WORKDIR /usr/src
ENV PIP_BREAK_SYSTEM_PACKAGES=1

# Install system dependencies.
# Mirrors the packages from the upstream linux-voice-assistant Dockerfile:
# - curl:               To download the source of the fork
# - avahi-utils:        For zeroconf/mDNS discovery by Home Assistant
# - pulseaudio-utils:   Required by soundcard library for audio I/O
# - alsa-utils:         ALSA tools for audio device management
# - pipewire-*:         Required for PipeWire support (modern Linux audio stack)
# - build-essential:    Required to compile the C extensions of the wake word engines
# - libmpv-dev:         Required by python-mpv for audio playback
# - libasound2-plugins: Required for python-mpv for audio playback
# - ca-certificates:    For encrypted connections to Home Assistant
# - procps:             For pgrep in healthcheck
RUN \
    apt-get update && \
        apt-get install --yes --no-install-recommends \
        python3 \
        python3-pip \
        curl \
        avahi-utils \
        pulseaudio-utils \
        alsa-utils \
        pipewire-bin \
        pipewire-alsa \
        pipewire-pulse \
        build-essential \
        libmpv-dev \
        libasound2-plugins \
        ca-certificates \
        iproute2 \
        procps \
    \
    && pip3 install --no-cache-dir -U \
        setuptools \
        wheel \
    \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Linux Voice Assistant from the fork: source, sounds and wake word models of the tag
RUN \
    curl -fsSL "${LVA_REPOSITORY}/archive/refs/tags/v${LVA_VERSION}.tar.gz" \
        | tar -xz --strip-components=1 -C /usr/src \
    && pip3 install --no-cache-dir /usr/src

# Example configuration for the spoken wake word acknowledgements, seeded to /share on first start
COPY wakeup_ack.json ./wakeup_ack.example.json

WORKDIR /
COPY rootfs /

# Ensure all s6 service scripts are executable.
# Docker COPY preserves source file permissions, so if the scripts were
# committed without the executable bit they will fail with exit code 126.
RUN chmod a+x \
    /etc/s6-overlay/s6-rc.d/assist_satellite/run \
    /etc/s6-overlay/s6-rc.d/assist_satellite/finish \
    /etc/s6-overlay/s6-rc.d/discovery/run

HEALTHCHECK --start-period=10m \
    CMD pgrep -f linux_voice_assistant || exit 1
