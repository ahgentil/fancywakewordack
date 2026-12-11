"""Unit tests for spoken wake-word acknowledgements."""

import json
import random
from unittest.mock import MagicMock

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    HomeassistantActionRequest,
    HomeassistantActionResponse,
    HomeAssistantStateResponse,
    SubscribeHomeassistantServicesRequest,
    SubscribeHomeAssistantStateResponse,
    SubscribeHomeAssistantStatesRequest,
    VoiceAssistantAnnounceFinished,
    VoiceAssistantAnnounceRequest,
)

from linux_voice_assistant.models import DetectionResult
from linux_voice_assistant.wakeup_ack import (
    LIST_KIND_PROCESSING,
    LIST_KIND_WAKEUP,
    MOMENT_CONTINUED_CONVERSATION,
    MOMENT_PROCESSING,
    MOMENT_WAKEUP,
    AckConfig,
    PhraseSelector,
    WakeupAck,
    cache_key,
    find_cached_audio,
    normalize_language,
)
from linux_voice_assistant.wakeup_ack_tts import ANNOUNCE_ACTION
from tests.unit.conftest import make_satellite

CONFIG = {
    "language": "auto",
    "lists": {
        "wakeup": {"pt": ["Estou aqui", "Estou a ouvir"], "en": ["Yes?", "I'm listening"]},
        "processing": {"pt": ["Um segundo"], "en": ["One second"]},
    },
}


def make_ack(tmp_path, config=None, plant=None):
    """Load a WakeupAck from a config file, optionally with generated audio already in the cache."""
    config_path = tmp_path / "wakeup_ack.json"
    config_path.write_text(json.dumps(config if config is not None else CONFIG), encoding="utf-8")
    ack = WakeupAck.load(config_path)
    assert ack is not None
    for kind, language, phrase in plant or []:
        audio = ack.cache_dir / f"{cache_key(kind, language, phrase)}.mp3"
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"audio")
    return ack


class TestNormalizeLanguage:
    def test_region_is_dropped(self):
        assert normalize_language("pt-BR") == "pt"

    def test_underscore_and_case(self):
        assert normalize_language("en_US") == "en"


class TestConfigLoad:
    def test_missing_file_keeps_the_chime(self, tmp_path):
        assert WakeupAck.load(tmp_path / "absent.json") is None

    def test_broken_json_keeps_the_chime(self, tmp_path):
        config_path = tmp_path / "wakeup_ack.json"
        config_path.write_text("{not json", encoding="utf-8")
        assert WakeupAck.load(config_path) is None

    def test_disabled_keeps_the_chime(self, tmp_path):
        config_path = tmp_path / "wakeup_ack.json"
        config_path.write_text(json.dumps({"enabled": False}), encoding="utf-8")
        assert WakeupAck.load(config_path) is None

    def test_cache_dir_defaults_next_to_the_config(self, tmp_path):
        config_path = tmp_path / "wakeup_ack.json"
        config_path.write_text(json.dumps(CONFIG), encoding="utf-8")
        ack = WakeupAck.load(config_path)
        assert ack is not None
        assert ack.cache_dir == tmp_path / "wakeup_ack_cache"

    def test_explicit_cache_dir_wins(self, tmp_path):
        config_path = tmp_path / "wakeup_ack.json"
        config_path.write_text(json.dumps(CONFIG), encoding="utf-8")
        ack = WakeupAck.load(config_path, cache_dir=tmp_path / "elsewhere")
        assert ack is not None
        assert ack.cache_dir == tmp_path / "elsewhere"

    def test_defaults_and_unknown_keys(self):
        config = AckConfig.from_dict({"language": "pt", "bogus": 1, "mode": {"wakeup": False, "bogus": True}})
        assert config.language == "pt"
        assert config.mode["wakeup"] is False
        assert config.mode["continued_conversation"] is True

    def test_broken_values_fall_back_to_defaults(self):
        config = AckConfig.from_dict({"language": 5, "lists": {"wakeup": {"pt": "nope", "en": ["ok"]}, "bogus": {}}})
        assert config.language == "auto"
        assert config.lists == {"wakeup": {"en": ["ok"]}}


class TestPhraseLanguage:
    def pick(self, config, **kwargs):
        return PhraseSelector(config, rng=random.Random(1)).pick(LIST_KIND_WAKEUP, **kwargs)

    def test_entity_language_wins(self):
        config = AckConfig.from_dict({**CONFIG, "language": "pt"})
        picked = self.pick(config, detected_languages=["en"], entity_language="pt")
        assert picked[0] == "pt"
        assert picked[1] in ("Estou aqui", "Estou a ouvir")

    def test_pinned_language_without_entity(self):
        config = AckConfig.from_dict({**CONFIG, "language": "pt"})
        assert self.pick(config, detected_languages=["en"])[0] == "pt"

    def test_wake_word_languages_when_auto(self):
        config = AckConfig.from_dict(CONFIG)
        assert self.pick(config, detected_languages=["pt", "en"])[0] == "pt"

    def test_language_without_a_list_plays_the_chime(self):
        config = AckConfig.from_dict(CONFIG)
        assert self.pick(config, entity_language="de") is None

    def test_entity_language_without_a_list_is_authoritative(self):
        # The language of the assistant decides: a French assistant gets no acknowledgement
        # instead of the English phrases of the pinned language.
        config = AckConfig.from_dict({**CONFIG, "language": "pt"})
        assert self.pick(config, entity_language="fr") is None

    def test_no_language_source_plays_the_chime(self):
        config = AckConfig.from_dict(CONFIG)
        assert self.pick(config) is None

    def test_wake_word_languages_are_tried_in_order(self):
        config = AckConfig.from_dict(CONFIG)
        assert self.pick(config, detected_languages=["nl", "en"])[0] == "en"

    def test_language_codes_match_across_regions(self):
        config = AckConfig.from_dict(CONFIG)
        assert self.pick(config, entity_language="pt-BR")[0] == "pt"

    def test_configured_region_matches_plain_code(self):
        config = AckConfig.from_dict({"lists": {"wakeup": {"pt-BR": ["Olá"]}}})
        picked = self.pick(config, entity_language="pt")
        assert picked == ("pt-BR", "Olá")


class TestPhraseSelection:
    def test_never_the_same_phrase_twice_in_a_row(self):
        selector = PhraseSelector(AckConfig.from_dict(CONFIG), rng=random.Random(1))
        first = selector.pick(LIST_KIND_WAKEUP, entity_language="pt")[1]
        second = selector.pick(LIST_KIND_WAKEUP, entity_language="pt")[1]
        assert first != second

    def test_single_phrase_is_repeated(self):
        config = AckConfig.from_dict({"lists": {"wakeup": {"pt": ["Só uma"]}}})
        selector = PhraseSelector(config, rng=random.Random(1))
        assert selector.pick(LIST_KIND_WAKEUP, entity_language="pt") == ("pt", "Só uma")
        assert selector.pick(LIST_KIND_WAKEUP, entity_language="pt") == ("pt", "Só uma")

    def test_empty_list_has_no_phrase(self):
        config = AckConfig.from_dict({"lists": {"wakeup": {"pt": []}}})
        assert PhraseSelector(config).pick(LIST_KIND_WAKEUP, entity_language="pt") is None

    def test_only_phrases_that_pass_the_filter_are_picked(self):
        config = AckConfig.from_dict({"lists": {"wakeup": {"en": ["One", "Two"]}}})
        selector = PhraseSelector(config)

        for _ in range(10):
            assert selector.pick(LIST_KIND_WAKEUP, ["en"], phrase_filter=lambda language, phrase: phrase == "Two") == ("en", "Two")

    def test_a_filter_without_a_fitting_phrase_means_no_acknowledgement(self):
        config = AckConfig.from_dict({"lists": {"wakeup": {"en": ["One", "Two"]}}})
        assert PhraseSelector(config).pick(LIST_KIND_WAKEUP, ["en"], phrase_filter=lambda language, phrase: phrase == "Three") is None


class TestCachedAudio:
    def test_finds_generated_audio(self, tmp_path):
        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "pt", "Estou aqui")])
        assert find_cached_audio(ack.cache_dir, LIST_KIND_WAKEUP, "pt", "Estou aqui") is not None

    def test_missing_audio(self, tmp_path):
        ack = make_ack(tmp_path)
        assert find_cached_audio(ack.cache_dir, LIST_KIND_WAKEUP, "pt", "Estou aqui") is None

    def test_language_of_the_list_is_used_for_the_cache_key(self, tmp_path):
        config = {"lists": {"wakeup": {"pt-BR": ["Olá"]}}}
        ack = make_ack(tmp_path, config=config, plant=[(LIST_KIND_WAKEUP, "pt-BR", "Olá")])
        assert ack.sound_for(MOMENT_WAKEUP, []) is None  # no language source: the chime, not the pt-BR list
        ack.entity_language = "pt"
        assert ack.sound_for(MOMENT_WAKEUP, []) is not None


class TestSoundFor:
    def test_returns_the_generated_audio(self, tmp_path):
        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "pt", "Estou aqui"), (LIST_KIND_WAKEUP, "pt", "Estou a ouvir")])
        ack.entity_language = "pt"
        sound = ack.sound_for(MOMENT_WAKEUP, [])
        assert sound is not None and sound.endswith(".mp3")

    def test_without_generated_audio_the_caller_keeps_its_sound(self, tmp_path):
        ack = make_ack(tmp_path)
        ack.entity_language = "pt"
        assert ack.sound_for(MOMENT_WAKEUP, []) is None

    def test_only_phrases_with_generated_audio_are_picked(self, tmp_path):
        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "en", "Yes?")])
        ack.entity_language = "en"
        cached = find_cached_audio(ack.cache_dir, LIST_KIND_WAKEUP, "en", "Yes?")

        for _ in range(10):
            assert ack.sound_for(MOMENT_WAKEUP, []) == str(cached)

    def test_disabled_moment(self, tmp_path):
        ack = make_ack(tmp_path, config={**CONFIG, "mode": {"wakeup": False}}, plant=[(LIST_KIND_WAKEUP, "en", "Yes?")])
        assert ack.sound_for(MOMENT_WAKEUP, []) is None

    def test_unknown_moment(self, tmp_path):
        ack = make_ack(tmp_path)
        assert ack.sound_for("bogus", []) is None

    def test_continued_conversation_reuses_the_wakeup_phrases(self, tmp_path):
        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "en", "Yes?"), (LIST_KIND_WAKEUP, "en", "I'm listening")])
        ack.entity_language = "en"
        assert ack.sound_for(MOMENT_CONTINUED_CONVERSATION, []) is not None

    def test_processing_uses_its_own_list(self, tmp_path):
        ack = make_ack(tmp_path, plant=[(LIST_KIND_PROCESSING, "en", "One second")])
        ack.entity_language = "en"
        assert ack.sound_for(MOMENT_PROCESSING, []) is not None
        assert ack.sound_for(MOMENT_WAKEUP, []) is None


class TestConfigReload:
    def test_changes_apply_on_the_next_sound(self, tmp_path):
        ack = make_ack(tmp_path, config={"language": "pt", "lists": {"wakeup": {"pt": ["Olá"]}}})
        (tmp_path / "wakeup_ack.json").write_text(json.dumps({"language": "pt", "lists": {"wakeup": {"pt": ["Boa noite"]}}}), encoding="utf-8")

        assert ack.check_reload() is True
        assert ack.selector.pick(LIST_KIND_WAKEUP, entity_language="pt") == ("pt", "Boa noite")

    def test_unchanged_file_is_not_reloaded(self, tmp_path):
        ack = make_ack(tmp_path)

        assert ack.check_reload() is False

    def test_broken_file_keeps_the_configuration(self, tmp_path):
        ack = make_ack(tmp_path)
        (tmp_path / "wakeup_ack.json").write_text("{broken", encoding="utf-8")

        assert ack.check_reload() is False
        assert ack.selector.pick(LIST_KIND_WAKEUP, entity_language="pt") is not None

    def test_disabled_file_turns_the_feature_off(self, tmp_path):
        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "pt", "Estou aqui"), (LIST_KIND_WAKEUP, "pt", "Estou a ouvir")])
        ack.entity_language = "pt"
        (tmp_path / "wakeup_ack.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")

        assert ack.check_reload() is True
        assert ack.sound_for(MOMENT_WAKEUP, []) is None

    def test_no_file_no_reload(self, tmp_path):
        ack = WakeupAck(AckConfig.from_dict(CONFIG), tmp_path / "cache")

        assert ack.check_reload() is False


class TestProcessingAndContinuedAcks:
    def test_processing_ack_replaces_the_thinking_sound(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        ack = make_ack(tmp_path, config={"language": "en", "lists": {"processing": {"en": ["On it"]}}}, plant=[(LIST_KIND_PROCESSING, "en", "On it")])
        sat = make_satellite(tmp_path, {"wakeup_ack": ack, "available_wake_words": {}})
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        played = sat.state.tts_player.play.call_args.args[0]
        assert played.startswith(str(ack.cache_dir))

    def test_processing_falls_back_to_the_chime(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        ack = make_ack(tmp_path, config={"language": "en", "lists": {"processing": {"en": ["On it"]}}})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack, "available_wake_words": {}})
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.processing_sound

    def test_nothing_plays_when_the_thinking_sound_is_off(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        ack = make_ack(tmp_path, config={"language": "en", "lists": {"processing": {"en": ["On it"]}}}, plant=[(LIST_KIND_PROCESSING, "en", "On it")])
        sat = make_satellite(tmp_path, {"wakeup_ack": ack, "available_wake_words": {}})
        sat.state.thinking_sound_enabled = False

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        sat.state.tts_player.play.assert_not_called()

    def test_continued_conversation_ack_replaces_the_sound(self, tmp_path):
        ack = make_ack(tmp_path, config={"language": "en", "lists": {"wakeup": {"en": ["Still here"]}}}, plant=[(LIST_KIND_WAKEUP, "en", "Still here")])
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})

        self.run_follow_up(sat)

        played = sat.state.tts_player.play.call_args.args[0]
        assert played.startswith(str(ack.cache_dir))

    def test_continued_conversation_falls_back_to_its_sound(self, tmp_path):
        ack = make_ack(tmp_path, config={"language": "en", "lists": {"wakeup": {"en": ["Still here"]}}})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.state.continue_conversation_sound_enabled = True
        sat.state.continue_conversation_sound = "/sounds/continue.flac"

        self.run_follow_up(sat)

        assert sat.state.tts_player.play.call_args.args[0] == "/sounds/continue.flac"

    def run_follow_up(self, sat):
        """Run the delay after a reply in which Home Assistant asked a follow-up question."""
        from unittest.mock import MagicMock, patch

        sat.send_messages = MagicMock()
        sat._continue_conversation = True
        with patch("linux_voice_assistant.satellite.threading.Timer") as timer:
            sat._tts_finished()
        timer.call_args.args[1]()


class TestSatelliteIntegration:
    def test_wakeup_plays_the_spoken_ack(self, tmp_path):
        from unittest.mock import MagicMock

        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "en", "Yes?"), (LIST_KIND_WAKEUP, "en", "I'm listening")])
        sat = make_satellite(
            tmp_path,
            {
                "wakeup_ack": ack,
                "available_wake_words": {"hey_jarvis": MagicMock(trained_languages=["en"], wake_word="Hey Jarvis")},
            },
        )

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"), DetectionResult("hey_jarvis", 0, 0.9))

        played = sat.state.tts_player.play.call_args.args[0]
        assert played.startswith(str(ack.cache_dir))

    def test_wakeup_falls_back_to_the_chime_without_generated_audio(self, tmp_path):
        from unittest.mock import MagicMock

        ack = make_ack(tmp_path)
        sat = make_satellite(
            tmp_path,
            {
                "wakeup_ack": ack,
                "available_wake_words": {"hey_jarvis": MagicMock(trained_languages=["en"], wake_word="Hey Jarvis")},
            },
        )

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"), DetectionResult("hey_jarvis", 0, 0.9))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_wakeup_keeps_the_chime_without_configuration(self, tmp_path):
        from unittest.mock import MagicMock

        sat = make_satellite(tmp_path)
        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))
        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_wakeup_still_streams_after_the_sound(self, tmp_path):
        from unittest.mock import MagicMock

        ack = make_ack(tmp_path, plant=[(LIST_KIND_WAKEUP, "en", "Yes?"), (LIST_KIND_WAKEUP, "en", "I'm listening")])
        sat = make_satellite(
            tmp_path,
            {
                "wakeup_ack": ack,
                "available_wake_words": {"hey_jarvis": MagicMock(trained_languages=["en"], wake_word="Hey Jarvis")},
            },
        )
        sat.send_messages = MagicMock()

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"), DetectionResult("hey_jarvis", 0, 0.9))
        sat.state.tts_player.play.call_args.kwargs["done_callback"]()

        request = sat.send_messages.call_args.args[0][0]
        assert request.start
        assert request.wake_word_phrase == "Hey Jarvis"


class TestLanguageEntitySubscription:
    LANGUAGE_ENTITY = "select.assist_language"

    def make_subscribed(self, tmp_path):
        """A satellite with a wake word acknowledgement configured with a language entity."""
        from unittest.mock import MagicMock

        ack = make_ack(tmp_path, config={**CONFIG, "language_entity": self.LANGUAGE_ENTITY})
        sat = make_satellite(
            tmp_path,
            {
                "wakeup_ack": ack,
                "available_wake_words": {"hey_jarvis": MagicMock(trained_languages=["en"], wake_word="Hey Jarvis")},
            },
        )
        return sat, ack

    def subscriptions(self, sat):
        return [response for response in sat.handle_message(SubscribeHomeAssistantStatesRequest()) if isinstance(response, SubscribeHomeAssistantStateResponse)]

    def test_subscribes_to_the_language_entity(self, tmp_path):
        sat, _ = self.make_subscribed(tmp_path)

        subscriptions = self.subscriptions(sat)

        assert len(subscriptions) == 1
        assert subscriptions[0].entity_id == self.LANGUAGE_ENTITY
        assert subscriptions[0].once is False

    def test_no_subscription_without_a_language_entity(self, tmp_path):
        ack = make_ack(tmp_path)
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})

        assert self.subscriptions(sat) == []

    def test_no_subscription_without_the_feature(self, tmp_path):
        sat = make_satellite(tmp_path)

        assert self.subscriptions(sat) == []

    def test_state_updates_the_language(self, tmp_path):
        sat, ack = self.make_subscribed(tmp_path)

        list(sat.handle_message(HomeAssistantStateResponse(entity_id=self.LANGUAGE_ENTITY, state="pt", attribute="")))

        assert ack.entity_language == "pt"

    def test_removed_or_unknown_states_clear_the_language(self, tmp_path):
        sat, ack = self.make_subscribed(tmp_path)
        list(sat.handle_message(HomeAssistantStateResponse(entity_id=self.LANGUAGE_ENTITY, state="pt", attribute="")))

        for state in ("None", "unknown", "unavailable"):
            list(sat.handle_message(HomeAssistantStateResponse(entity_id=self.LANGUAGE_ENTITY, state=state, attribute="")))
            assert ack.entity_language is None

    def test_states_of_other_entities_are_ignored(self, tmp_path):
        sat, ack = self.make_subscribed(tmp_path)

        list(sat.handle_message(HomeAssistantStateResponse(entity_id="sensor.other", state="de", attribute="")))

        assert ack.entity_language is None

    def test_the_entity_language_drives_the_phrase_list(self, tmp_path):
        from unittest.mock import MagicMock

        ack = make_ack(tmp_path, config={**CONFIG, "language_entity": self.LANGUAGE_ENTITY}, plant=[(LIST_KIND_WAKEUP, "pt", "Estou aqui"), (LIST_KIND_WAKEUP, "pt", "Estou a ouvir")])
        sat = make_satellite(
            tmp_path,
            {
                "wakeup_ack": ack,
                "available_wake_words": {"hey_jarvis": MagicMock(trained_languages=["en"], wake_word="Hey Jarvis")},
            },
        )

        list(sat.handle_message(HomeAssistantStateResponse(entity_id=self.LANGUAGE_ENTITY, state="pt", attribute="")))
        sat.wakeup(MagicMock(wake_word="Hey Jarvis"), DetectionResult("hey_jarvis", 0, 0.9))

        played = sat.state.tts_player.play.call_args.args[0]
        assert "-pt-" in played


class TestLivePhrase:
    def test_picks_a_phrase_without_generated_audio(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "language": "pt", "lists": {"wakeup": {"pt": ["Olá", "Bom dia"]}}})
        assert ack.live_phrase(MOMENT_WAKEUP, [])[0] == "pt"
        assert ack.live_phrase(MOMENT_WAKEUP, [])[1] in ("Olá", "Bom dia")

    def test_mode_off_means_no_phrase(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "mode": {"wakeup": False}, "lists": {"wakeup": {"pt": ["Olá"]}}})
        assert ack.live_phrase(MOMENT_WAKEUP, []) is None

    def test_a_language_without_a_list_has_no_phrase(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "language": "pt", "lists": {"wakeup": {"en": ["Hello"]}}})
        assert ack.live_phrase(MOMENT_WAKEUP, []) is None

    def test_unknown_audio_source_keeps_the_cache(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "bogus"})
        assert ack.config.audio_source == "cache"


class TestLiveMode:
    def make_live_satellite(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "language": "pt", "entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["Olá"]}, "processing": {"pt": ["Um segundo"]}}})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()
        return sat, ack

    def sent_action(self, sat):
        return next(msg for call in sat.send_messages.call_args_list for msg in call.args[0] if isinstance(msg, HomeassistantActionRequest))

    def test_wakeup_asks_home_assistant_and_plays_the_phrase(self, tmp_path):
        sat, _ = self.make_live_satellite(tmp_path)

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))
        action = self.sent_action(sat)
        assert {m.key: m.value for m in action.data} == {"entity_id": "assist_satellite.lva", "message": "Olá"}

        responses = list(sat.handle_message(VoiceAssistantAnnounceRequest(text="Olá", media_id="http://ha.lan/api/tts_proxy/a.mp3")))

        assert any(isinstance(response, VoiceAssistantAnnounceFinished) for response in responses)
        assert sat.state.tts_player.play.call_args.args[0] == "http://ha.lan/api/tts_proxy/a.mp3"

    def test_a_failed_action_falls_back_to_the_chime(self, tmp_path):
        sat, _ = self.make_live_satellite(tmp_path)

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))
        list(sat.handle_message(HomeassistantActionResponse(call_id=self.sent_action(sat).call_id, success=False, error_message="boom")))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_a_timeout_falls_back_to_the_chime(self, tmp_path, monkeypatch):
        timers = MagicMock()
        monkeypatch.setattr("linux_voice_assistant.satellite.threading", timers)
        sat, _ = self.make_live_satellite(tmp_path)

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))
        _interval, on_timeout = timers.Timer.call_args.args
        on_timeout(*timers.Timer.call_args.kwargs["args"])

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_live_mode_generates_only_the_processing_phrases(self, tmp_path):
        sat, _ = self.make_live_satellite(tmp_path)

        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

        # Only the processing phrases: asking for a phrase during a conversation would cancel it
        spoken = [
            {m.key: m.value for m in msg.data}.get("message")
            for call in sat.send_messages.call_args_list
            for msg in call.args[0]
            if isinstance(msg, HomeassistantActionRequest) and msg.service == ANNOUNCE_ACTION
        ]
        assert spoken == ["Um segundo"]

    def test_the_chime_still_plays_without_a_phrase(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "language": "fr", "entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["Olá"]}}})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound


class TestLiveModeAllMoments:
    def make_live_satellite(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "language": "pt", "entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["Olá"]}, "processing": {"pt": ["Um segundo"]}}})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()
        return sat, ack

    def sent_action(self, sat):
        return next(msg for call in sat.send_messages.call_args_list for msg in call.args[0] if isinstance(msg, HomeassistantActionRequest))

    def test_continued_conversation_speaks_live(self, tmp_path):
        from unittest.mock import patch

        sat, _ = self.make_live_satellite(tmp_path)
        sat.send_messages = MagicMock()
        sat._continue_conversation = True

        with patch("linux_voice_assistant.satellite.threading.Timer") as timer:
            sat._tts_finished()
        timer.call_args.args[1]()

        action = self.sent_action(sat)
        assert {m.key: m.value for m in action.data} == {"entity_id": "assist_satellite.lva", "message": "Olá"}
        sat.state.tts_player.play.assert_not_called()

    def test_processing_never_announces_during_the_run(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        sat, _ = self.make_live_satellite(tmp_path)
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        # Home Assistant cancels the running pipeline when it processes an announce action,
        # so the processing phrase never asks for one during a conversation
        assert not any(isinstance(msg, HomeassistantActionRequest) for call in sat.send_messages.call_args_list for msg in call.args[0])

    def test_processing_plays_its_generated_phrase(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        ack = make_ack(
            tmp_path,
            config={"audio_source": "live", "language": "pt", "entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["Olá"]}, "processing": {"pt": ["Um segundo"]}}},
            plant=[(LIST_KIND_PROCESSING, "pt", "Um segundo")],
        )
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        played = sat.state.tts_player.play.call_args.args[0]
        assert played.startswith(str(ack.cache_dir))

    def test_a_failure_without_a_fallback_runs_the_done_callback(self, tmp_path):
        done = MagicMock()
        sat, _ = self.make_live_satellite(tmp_path)

        assert sat._request_live_ack(MOMENT_WAKEUP, None, done, None) is True  # pylint: disable=protected-access
        list(sat.handle_message(HomeassistantActionResponse(call_id=self.sent_action(sat).call_id, success=False, error_message="boom")))

        done.assert_called_once()
        sat.state.tts_player.play.assert_not_called()


class TestLiveAckStaysInItsMoment:
    def make_live_satellite(self, tmp_path):
        ack = make_ack(tmp_path, config={"audio_source": "live", "language": "pt", "entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["Olá"]}, "processing": {"pt": ["Um segundo"]}}})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()
        return sat, ack

    def start_follow_up(self, sat):
        """Run the delay after a reply in which Home Assistant asked a follow-up question."""
        from unittest.mock import patch

        sat._continue_conversation = True
        with patch("linux_voice_assistant.satellite.threading.Timer") as timer:
            sat._tts_finished()
        timer.call_args.args[1]()

    def test_a_late_ack_is_dropped_and_keeps_the_sound(self, tmp_path):
        sat, _ = self.make_live_satellite(tmp_path)

        self.start_follow_up(sat)
        # The conversation is ended before Home Assistant speaks the phrase
        sat._pipeline_active = False
        responses = list(sat.handle_message(VoiceAssistantAnnounceRequest(text="Olá", media_id="http://ha.lan/api/tts_proxy/a.mp3")))

        # The announcement is taken but not played: it would interrupt the sound that finishes
        # the moment and drop its callback, which keeps the pipeline active for ever
        assert any(isinstance(response, VoiceAssistantAnnounceFinished) for response in responses)
        sat.state.tts_player.play.assert_not_called()


class TestProcessingSpeak:
    def make_sat(self, tmp_path, **overrides):
        config = {"processing_source": "speak", "language": "pt", "tts_entity_id": "tts.piper", "media_player_entity_id": "media_player.lva", "lists": {"processing": {"pt": ["Um segundo"]}}}
        config.update(overrides)
        ack = make_ack(tmp_path, config=config)
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()
        return sat, ack

    def sent_action(self, sat):
        return next(msg for call in sat.send_messages.call_args_list for msg in call.args[0] if isinstance(msg, HomeassistantActionRequest))

    def test_the_processing_phrase_is_spoken_through_the_media_player(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        sat, _ = self.make_sat(tmp_path)
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        action = self.sent_action(sat)
        data = {m.key: m.value for m in action.data}
        assert action.service == "media_player.play_media"
        assert data["entity_id"] == "media_player.lva"
        assert data["media_content_type"] == "music"
        assert data["announce"] == "true"
        assert data["media_content_id"].startswith("media-source://tts/tts.piper?message=")
        sat.state.tts_player.play.assert_not_called()

    def test_the_voice_of_the_configuration_travels_along(self, tmp_path):
        from urllib.parse import parse_qs, urlparse

        from aioesphomeapi import VoiceAssistantEventType

        sat, _ = self.make_sat(tmp_path, tts_language="pt-BR", tts_options={"voice": "pt_BR-faber-medium"})
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        data = {m.key: m.value for m in self.sent_action(sat).data}
        query = parse_qs(urlparse(data["media_content_id"]).query)
        assert query["language"] == ["pt-BR"]
        assert query["tts_options"] == ['{"voice":"pt_BR-faber-medium"}']

    def test_a_failure_falls_back_to_the_chime(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        sat, _ = self.make_sat(tmp_path)
        sat.state.thinking_sound_enabled = True
        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        list(sat.handle_message(HomeassistantActionResponse(call_id=self.sent_action(sat).call_id, success=False, error_message="boom")))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.processing_sound

    def test_a_failure_after_the_run_does_not_replace_the_sound(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        sat, _ = self.make_sat(tmp_path)
        sat.state.thinking_sound_enabled = True
        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})
        call_id = self.sent_action(sat).call_id
        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END, {})

        list(sat.handle_message(HomeassistantActionResponse(call_id=call_id, success=False, error_message="boom")))

        # The pipeline ended sound of the ended run keeps playing untouched
        assert sat.state.tts_player.play.call_count == 1
        assert sat.state.tts_player.play.call_args.args[0] == sat.state.pipeline_ended_sound

    def test_missing_entities_keep_the_chime(self, tmp_path):
        from aioesphomeapi import VoiceAssistantEventType

        sat, _ = self.make_sat(tmp_path, tts_entity_id=None, media_player_entity_id=None)
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        assert not any(isinstance(msg, HomeassistantActionRequest) for call in sat.send_messages.call_args_list for msg in call.args[0])
        assert sat.state.tts_player.play.call_args.args[0] == sat.state.processing_sound

    def test_unknown_processing_source_keeps_the_cache(self, tmp_path):
        ack = make_ack(tmp_path, config={"processing_source": "bogus"})
        assert ack.config.processing_source == "cache"
