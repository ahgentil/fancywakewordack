# Fancy wake word — spoken TTS acknowledgements for LVA

Status: approved design, implementation in iterations (one versioned commit each).

## Goal

Replace the wake-word chime with a spoken acknowledgement: a phrase picked at random
from a configurable per-language list, synthesised with the TTS of the Home Assistant
voice assistant (pipeline) that is selected for this satellite. Multi-language: the
phrase comes from the list of the assistant's language. Works on the `assist_satellite`
add-on (HA OS, Raspberry Pi 5, Jabra PHS002H).

## Findings from the source analysis

1. **Chime flow** — `satellite.wakeup()` (`linux_voice_assistant/satellite.py`) plays
   `state.wakeup_sound` on `state.tts_player` with `done_callback=_on_wakeup_sound_finished`,
   which then sends `VoiceAssistantRequest(start=True)` and starts STT streaming. The
   `done_callback` chain and `--listen-during-wake-sound` stay as they are.
2. **Playback** — `MpvMediaPlayer.play(url | [urls], done_callback)` plays local files and
   HTTP URLs (it already plays HA TTS reply URLs). No new playback code needed.
3. **LVA never synthesises TTS** — Home Assistant generates audio and sends URLs
   (`VOICE_ASSISTANT_TTS_END`, `VoiceAssistantAnnounceRequest.media_id`).
4. **The protocol exposes no language or pipeline.** Verified against HA core
   (`esphome/assist_satellite.py` `on_pipeline_event`): pipeline event data carries only
   `url`, `text`, `tts_start_streaming`, `conversation_id`, `continue_conversation`,
   `speech`, `code`/`message`. There is no message that tells the satellite which
   assistant (pipeline) or language is selected.
5. **`assist_satellite.announce` synthesises with the selected assistant's TTS.**
   Verified in HA core (`assist_satellite/entity.py`, `_resolve_announcement_media_id`):
   the service resolves the pipeline from the device's **Pipeline select entity**
   (`_resolve_pipeline()`; "Preferred" falls back to the preferred pipeline), then
   generates audio with `pipeline.tts_engine`, `pipeline.tts_voice` and
   `pipeline.tts_language` and pushes the URL to the satellite as
   `VoiceAssistantAnnounceRequest`. `preannounce: false` skips the preannounce chime.
   So the ack voice automatically follows the assistant selected on the device — and
   follows a change of assistant without touching LVA.
6. **The action channel can call that service.** `HomeassistantActionRequest`
   (the channel the timer sync already uses, `timer_list.get_timers`) calls any HA
   service when *Allow the device to perform Home Assistant actions* is on
   (`esphome/manager.py`). Entity services accept `entity_id` in the service data, so LVA
   can call `assist_satellite.announce` directly — no token, no `rest_command`, no HA
   YAML. The generated audio arrives back as `VoiceAssistantAnnounceRequest`; LVA answers
   `VoiceAssistantAnnounceFinished` when done with it.
7. **No native code in the repo** — wake word engines are pip packages
   (`pymicro-wakeword`, `pyopen-wakeword`). **No custom C++ is needed**; the feature is
   pure Python (selection, generation, caching) plus mpv playback.
8. **Deployment** — the user's "app" is the `assist_satellite` add-on
   (`OHF-Voice/apps`): `config.yaml` options map to LVA CLI args via the s6 run script,
   and `/share/assist_satellite/` is the persistent store (where `preferences.json`
   already lives).
9. **The satellite can subscribe to HA entity states.** Verified in the ESPHome API
   (api.proto): after HA's `SubscribeHomeAssistantStatesRequest` the server (LVA) may
   answer with `SubscribeHomeAssistantStateResponse` per entity and HA then pushes
   `HomeAssistantStateResponse` updates. So LVA can watch a language entity live over
   the connection it already has — no token, no polling.
10. **The device's assistant choice is exposed as an entity**: `assist_pipeline/device/list`
    maps each assist device to a **Pipeline select entity** (unique id suffix `-pipeline`,
    e.g. `select.lva_pipeline`), whose state is the selected assistant's name or
    "Preferred". The pipeline's *language* itself is not exposed by any entity, service
    or REST endpoint (WS-only), so a language entity (helper/template sensor) that maps
    the name or holds the code is the way to expose it.

## Design

### Components (new module `linux_voice_assistant/wakeup_ack.py`)

- **`AckConfig`** — loaded from JSON (`--wakeup-ack-config` / `WAKEUP_ACK_CONFIG`, default
  `/share/assist_satellite/wakeup_ack.json` in the add-on):

  ```json
  {
    "enabled": true,
    "language": "auto",
    "language_entity": "input_select.assist_language",
    "entity_id": "assist_satellite.lva",
    "mode": { "wakeup": true, "continued_conversation": true, "processing": true },
    "lists": {
      "wakeup":    { "pt": ["Estou aqui", "Estou a ouvir", "..."], "en": ["Yes?", "..."] },
      "processing": { "pt": ["Um segundo", "..."], "en": ["One second", "..."] }
    }
  }
  ```

- **`PhraseSelector`** — random pick, never the same phrase twice in a row. Language is
  resolved per pick from the first source that has one:
  1. **`language_entity`** (recommended): the state of an HA entity that exposes the
     current language code — a helper (`input_select.assist_language`) or template
     sensor the user creates (see below). LVA subscribes to it over the ESPHome
     connection (protocol support: `SubscribeHomeAssistantStateResponse` /
     `HomeAssistantStateResponse`, api.proto), so the pick follows the assistant live
     and needs no token or polling.
  2. **`language`** in the config when pinned to a code (e.g. `"pt"`).
  3. **Wake word heuristic**: `trained_languages` of the detected wake word,
     tried in order.

  The entity and the pinned language are authoritative: when one of them speaks, the
  wake word languages are not consulted. A language without a phrase list plays no
  acknowledgement — the moment keeps its default chime. There is no fallback to
  another language (e.g. no English default).

  Normalisation: `"pt-BR"` → `"pt"` (first subtag), matched against the list keys.

  The entity can also be the device's existing **Pipeline select entity**
  (`select.<device>_pipeline`, created by the esphome integration; its state is the
  assistant's name or "Preferred") — but that exposes the assistant's *name*, not its
  language, so a language entity that maps the name (in HA, where the names live) or
  simply holds the code is the reliable source. A pinned `language` is the simplest
  option and always works.

- **`AckTtsCache`** — synthesises every phrase once and keeps the audio on disk
  (`--wakeup-ack-cache-dir`, default beside the config: `wakeup_ack_cache/`). Wake time
  plays a local file: instant, and safe while HA is briefly offline.

- **`AckTtsGenerator`** — for one phrase: sends `HomeassistantActionRequest(service=
  "assist_satellite.announce", data={message, preannounce: "false", entity_id},
  wants_response=False)`, waits for the matching `VoiceAssistantAnnounceRequest`
  (pending-phrase correlation), downloads `media_id` into the cache and answers
  `VoiceAssistantAnnounceFinished(success=True)`. Per-phrase timeout; a failure keeps
  the chime for that phrase. Generation runs in a worker thread at startup (missing or
  stale entries only) and when the config file changes, never during an active run.

### Behaviour

| Moment | Today | With the feature |
|---|---|---|
| Wake word detected | chime | random spoken phrase (`lists.wakeup`), then listening |
| Continued conversation (assistant keeps listening after a reply) | chime | random spoken phrase (`lists.wakeup`), then listening |
| Processing (thinking sound, if enabled) | chime | random spoken phrase (`lists.processing`) |
| Anything missing (no cache, HA down, timeout, config off) | — | the current chime (never delays listening) |

All other sounds (mute, unmute, timer, buttons, pipeline ended) are unchanged.

### Failure chain

cached file → regenerate in background → chime. Listening always starts on the
`done_callback` of whatever was played.

## Iterations

| Version | Content |
|---|---|
| v0.1.0 | Fork setup + this plan (this commit) |
| v0.2.0 | Core: `AckConfig`, `PhraseSelector`, `wakeup()` integration, chime fallback, unit tests |
| v0.2.1 | A language without a phrase list plays the chime; no fallback to an English (or other) list |
| v0.3.0 | Language entity subscription (ESPHome state subscription), so the phrase language follows the assistant live |
| v0.4.0 | `AckTtsCache` + `AckTtsGenerator` (announce capture over the action channel), startup pre-generation, unit tests |
| v0.5.0 | Processing + continued-conversation acks, config reload, Docker/env wiring, `docs/behavior.md` + `docs/configuration.md` |
| v0.6.0 | Add-on overlay (Dockerfile building this fork, `config.yaml` + run script) and Pi 5 / Jabra install guide |
| v0.7.0 | The repository itself is the add-on repository: pushed to GitHub, Home Assistant builds and installs the add-on from it (no copying onto the host) |

Each iteration is one commit with a `vX.Y.Z:` subject and an annotated tag `vX.Y.Z`.
`./script/lint` and `./script/tests` run before every commit (AGENTS.md). Behaviour
changes are listed per the repository rules and `docs/behavior.md` is updated in v0.4.0.

## Setup the user does once (documented in v0.6.0)

1. ESPHome integration → the LVA device → *Configure* → **Allow the device to perform
   Home Assistant actions** (already required for the timer sync).
2. A language entity in HA (recommended): `input_select.assist_language` (or a template
   sensor) with the assistant's language code, e.g. `pt` / `en`. An automation can set
   it from the *Pipeline* select entity when the assistant changes.
3. `wakeup_ack.json` with `entity_id` set to the satellite's `assist_satellite` entity
   (shown on the device page in HA), `language_entity` (or a pinned `language`), and the
   phrase lists.
4. Restart the add-on; the phrases are generated once and cached under
   `/share/assist_satellite/wakeup_ack_cache/`.

## Open points (kept small on purpose)

- Cache invalidation when the assistant's voice changes without a config change:
  regeneration at every LVA start covers it; a manual refresh flag can be added if
  needed.
