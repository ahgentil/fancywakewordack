# Assist Satellite (spoken ack)

Turns the Home Assistant host into a voice satellite with a connected microphone and speaker — the [Linux Voice Assistant](https://github.com/OHF-Voice/linux-voice-assistant) with **spoken wake word acknowledgements**: instead of the chime after the wake word, the assistant answers with a randomly picked phrase ("Estou aqui", "I'm listening", …) in the voice of the voice assistant selected on the device.

This add-on is built from the fork in this repository. The phrase lists, the language rules and how the audio is generated are described in [docs/behavior.md](../../docs/behavior.md#spoken-acknowledgements) and [docs/configuration.md](../../docs/configuration.md#spoken-wake-word-acknowledgements); the installation on a Raspberry Pi 5 with a Jabra handset in [deploy/README.md](../../deploy/README.md).

## The phrase configuration

On first start the add-on seeds `/share/assist_satellite/wakeup_ack.json` with example phrase lists (Portuguese and English). Edit it with the Samba or File Editor add-on; it is read again whenever it changes. `wakeup_ack_config` and `wakeup_ack_cache_dir` in the add-on configuration point at the file and at the directory of the generated audio.

## What the add-on needs in Home Assistant

- A **voice assistant pipeline** with speech-to-text, a conversation agent and text-to-speech, selected on the device (*Pipeline* of the satellite) — its TTS voice speaks the acknowledgements.
- The ESPHome integration option **"Allow the device to perform Home Assistant actions"** for this device — the audio of the phrases is generated over it. Until it is generated, the usual chime plays.
- Optionally an entity whose state is the current language code (`language_entity` in the phrase configuration), for example the template sensor described in [deploy/README.md](../../deploy/README.md).
