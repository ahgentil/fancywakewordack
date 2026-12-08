# Deployment

This folder assembles a Home Assistant **add-on** that runs this fork of the Linux Voice Assistant: the satellite of upstream, plus the spoken wake word acknowledgements ("Estou aqui?", "I'm listening", …) instead of the wake word chime.

The add-on is based on the upstream [Assist Satellite add-on](https://github.com/OHF-Voice/apps/tree/main/assist_satellite) (Apache-2.0), with these differences:

- **The image builds Linux Voice Assistant from this repository** instead of a released version, so every version of the fork runs as it is tagged.
- **Spoken wake word acknowledgements** (`wakeup_ack_config`, `wakeup_ack_cache_dir`), with example phrase lists seeded to `/share/assist_satellite/wakeup_ack.json` on first start.
- **Wake words** live under `/share/assist_satellite/wakewords` (downloads and custom models survive an add-on update); the models of the image are read-only.
- The `listen_during_wake_sound` option of upstream is read correctly (upstream checks a wrong key and the option never took effect).
- The deprecated `--wake-word-dir` / `--download-dir` parameters of upstream are replaced by `--wake-word-root-dir`.

## Installation on a Raspberry Pi 5 (Home Assistant OS)

This walks through a Pi 5 with a Jabra PHS002H handset, already running Home Assistant OS with a voice assistant pipeline (speech-to-text, a conversation agent, text-to-speech).

### 1. Assemble the add-on folder

On the machine this repository is on:

```sh
./deploy/build_addon.sh
```

This produces `deploy/build/assist_satellite_ack`, a self-contained add-on folder (source, sounds, wake word models, service scripts).

### 2. Copy it to the Home Assistant host

Copy `deploy/build/assist_satellite_ack` into `/addons/` on the Home Assistant host, for example with the [Samba share](https://github.com/home-assistant/addons/blob/master/samba/DOCS.md) or the [SSH & Web Terminal](https://github.com/home-assistant/addons/blob/master/ssh/DOCS.md) add-on:

```sh
scp -r deploy/build/assist_satellite_ack root@<home-assistant-ip>:/addons/
```

If the store version of **Assist Satellite** is installed, uninstall it first (its settings survive: they are kept in `/share/assist_satellite`).

### 3. Install and start the add-on

In Home Assistant: *Settings → Add-ons → Add-on store → ⋮ → Check for updates*. The add-on appears under **Local add-ons** as *Assist Satellite (spoken ack)*. Install it, set the audio devices if needed, and start it.

On a Pi 5 with the Jabra PHS002H, the add-on log lists the sound devices at debug level (`debug_logging: true`). Set `audio_input_device` and `audio_output_device` to the Jabra entries (the names contain `Jabra`) when the system default input or output is something else (for example HDMI audio).

### 4. Let Home Assistant discover the satellite

The add-on announces itself; Home Assistant offers to set the device up. Choose your voice assistant pipeline for it (its **TTS voice speaks the acknowledgements**) and the wake word (`wake_word`, `okay_nabu` by default).

### 5. Allow device actions

*Settings → Devices & services → ESPHome → the satellite device → ⋮ → Allow the device to perform Home Assistant actions*. The audio of the phrases is generated over this channel (like the timer list). Without it the chime is kept.

### 6. The phrase lists

On first start the add-on writes `/share/assist_satellite/wakeup_ack.json` with example lists (Portuguese and English). Edit it with the Samba share or the File editor add-on. It is read again whenever it changes; new phrases are generated in the background.

### 7. The language (optional but recommended)

The phrase language is taken from the state of the entity named in `language_entity`. A template sensor that follows the language of the selected assistant (the *Pipeline* select of the device, entity id shown on its page):

```yaml
template:
  - sensor:
      name: Assist language
      unique_id: assist_language
      state: >
        {% set p = states('select.<device>_pipeline') | lower %}
        {% if 'portug' in p or 'portugu' in p %}pt{% else %}en{% endif %}
```

Put `sensor.assist_language` into `language_entity`. Without it the pinned `language` is used, and without that the languages the detected wake word was trained for.

## Checking it

- The add-on log shows `Generating the spoken wake word acknowledgements with the TTS of Home Assistant (N phrase(s))` and `All wake word acknowledgement audio is generated`.
- `/share/assist_satellite/wakeup_ack_cache` fills with `.mp3` files.
- The next wake word speaks a phrase instead of the chime.

## Updating the fork

```sh
./deploy/build_addon.sh
scp -r deploy/build/assist_satellite_ack root@<home-assistant-ip>:/addons/
```

Then restart the add-on (or rebuild it from its *Configuration* page). Settings, phrases, generated audio and downloaded wake words all live in `/share/assist_satellite` and survive.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The chime plays instead of a phrase | The audio is not generated yet or the language has no list. The log shows `Spoken wake word acknowledgements stay silent until entity_id is set` (set `entity_id` in the phrase configuration, the assist satellite entity of the device) or `Home Assistant cannot generate the spoken wake word acknowledgements` (device actions not allowed, see step 5). |
| Phrases play in the wrong language | `language_entity` and its state (`pt`, `en`, …), or the `language` in the phrase configuration. |
| No audio after changing the voice of the assistant | Restart the add-on: every phrase is regenerated once per start. |
| The add-on cannot find the microphone | `audio_input_device` with the Jabra name from the log (enable `debug_logging` once), see step 3. |
