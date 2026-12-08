#!/usr/bin/env bash
# ==============================================================================
# Assemble the self-contained "Assist Satellite (spoken ack)" Home Assistant
# add-on folder from this repository, ready to be copied to /addons/ on the
# Home Assistant host. See deploy/README.md for the full installation guide.
# ==============================================================================
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROGRAM_DIR="$(dirname "${DEPLOY_DIR}")"
STAGING="${DEPLOY_DIR}/build/assist_satellite_ack"

rm -rf "${STAGING}"
mkdir -p "${STAGING}"

# The add-on overlay: Dockerfile, configuration, service scripts, example phrases
cp -R "${DEPLOY_DIR}/assist_satellite_ack/." "${STAGING}/"

# Linux Voice Assistant itself, built into the image by the Dockerfile
cp "${PROGRAM_DIR}/pyproject.toml" "${PROGRAM_DIR}/README.md" "${STAGING}/"
cp -R "${PROGRAM_DIR}/linux_voice_assistant" "${STAGING}/linux_voice_assistant"
cp -R "${PROGRAM_DIR}/sounds" "${STAGING}/sounds"
cp -R "${PROGRAM_DIR}/wakewords" "${STAGING}/wakewords"

# Keep the build context clean
find "${STAGING}" \( -name '__pycache__' -o -name '*.egg-info' -o -name '.DS_Store' \) -exec rm -rf {} +

echo "Assembled ${STAGING}"
echo "Copy that folder to /addons/ on the Home Assistant host and install the add-on there."
