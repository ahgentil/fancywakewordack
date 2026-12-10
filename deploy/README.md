# Deployment

This repository is a fork of the [Linux Voice Assistant](https://github.com/OHF-Voice/linux-voice-assistant) with the **spoken wake word acknowledgements** ("Estou aqui?", "I'm listening", …) instead of the wake word chime, and it doubles as a Home Assistant **add-on repository**: pushed to GitHub, Home Assistant installs the modified assistant straight from it — no copying of files onto the host.

The add-on (`assist_satellite_ack/`) is based on the upstream [Assist Satellite add-on](https://github.com/OHF-Voice/apps/tree/main/assist_satellite) (Apache-2.0), with these differences:

- **The image builds Linux Voice Assistant from this repository** (the tag in `LVA_VERSION`, see the `Dockerfile`), so every version of the fork runs as it is tagged.
- **Spoken wake word acknowledgements** (`wakeup_ack_config`, `wakeup_ack_cache_dir`), with example phrase lists seeded to `/share/assist_satellite/wakeup_ack.json` on first start.
- **Wake words** live under `/share/assist_satellite/wakewords` (downloads and custom models survive an add-on update); the models of the image are read-only.
- The `listen_during_wake_sound` option of upstream is read correctly (upstream checks a wrong key and the option never took effect).
- The deprecated `--wake-word-dir` / `--download-dir` parameters of upstream are replaced by `--wake-word-root-dir`.

## Installation on a Raspberry Pi 5 (Home Assistant OS)

This walks through a Pi 5 with a Jabra PHS002H handset, already running Home Assistant OS with a voice assistant pipeline (speech-to-text, a conversation agent, text-to-speech).

### 1. Push the fork to GitHub

The add-on store builds the image from the repository, so the fork has to be reachable over GitHub — **public**, the add-on store has no credentials for private repositories. This checkout already has the repository `https://github.com/ahgentil/fancywakewordack` as the remote `myorigin`:

```sh
git push -u myorigin main --tags
```

The tags matter: the add-on builds the version in `LVA_VERSION` of its `Dockerfile`, so the tag it names has to exist — `v0.8.3` is tagged in this repository. A later pull request to the original Linux Voice Assistant does not need this repository to be a GitHub fork of it; any public repository can send one.

### 2. Add the repository in Home Assistant

*Settings → Add-ons → Add-on store → ⋮ → Repositories* and enter the URL of the fork, for example `https://github.com/ahgentil/fancywakewordack`. The store then shows the add-on **Assist Satellite (spoken ack)** under its repository.

If the store version of **Assist Satellite** is installed, uninstall it first (its settings survive: they are kept in `/share/assist_satellite`).

### 3. Install and start the add-on

Install the add-on, set the audio devices if needed, and start it. On a Pi 5 with the Jabra PHS002H, the add-on log lists the sound devices at debug level (`debug_logging: true`). Set `audio_input_device` and `audio_output_device` to the Jabra entries (the names contain `Jabra`) when the system default input or output is something else (for example HDMI audio).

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
git tag v0.8.4 && git push --tags
```

Then raise `LVA_VERSION` in `assist_satellite_ack/Dockerfile` to `0.7.1`, commit, push the branch and *Check for updates* in the add-on store. Settings, phrases, generated audio and downloaded wake words all live in `/share/assist_satellite` and survive.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The add-on does not appear in the store | The repository URL, and that the repository has `repository.json` and `assist_satellite_ack/config.yaml` at its top level. The repository must be public. |
| The image does not build | `LVA_VERSION` / `LVA_REPOSITORY` in `assist_satellite_ack/Dockerfile`: the tag has to exist in that repository (`git tag` shows the tagged versions). |
| The chime plays instead of a phrase | The audio is not generated yet or the language has no list. The log shows `Spoken wake word acknowledgements stay silent until entity_id is set` (set `entity_id` in the phrase configuration, the assist satellite entity of the device) or `Home Assistant cannot generate the spoken wake word acknowledgements` (device actions not allowed, see step 5). |
| Phrases play in the wrong language | `language_entity` and its state (`pt`, `en`, …), or the `language` in the phrase configuration. |
| Phrases play in the wrong voice | The **two** *Pipeline* selects of the device should both name the assistant whose voice you want — a select on *Preferred* falls back to the preferred assistant when the other wake word slot was the last active one. Also check that assistant's TTS settings (engine, voice, language). Then restart the add-on: the audio is generated at startup. |
| No audio after changing the voice of the assistant | Restart the add-on: every phrase is regenerated once per start. |
| Phrases sound late or you want the freshest voice | `\"audio_source\": \"live\"` in the phrase configuration: no cache, Home Assistant speaks the phrase at the moment itself (the wake word waits for the synthesis). |
| The add-on cannot find the microphone | `audio_input_device` with the Jabra name from the log (enable `debug_logging` once), see step 3. |
