"""Unit tests for generating the TTS audio of the wake word acknowledgement phrases."""

import json
import time
from unittest.mock import MagicMock

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    HomeassistantActionRequest,
    HomeassistantActionResponse,
    SubscribeHomeassistantServicesRequest,
    VoiceAssistantAnnounceFinished,
    VoiceAssistantAnnounceRequest,
)

from linux_voice_assistant.wakeup_ack import cache_key, find_cached_audio
from linux_voice_assistant.wakeup_ack_tts import AckTtsGenerator
from tests.unit.conftest import make_satellite
from tests.unit.test_wakeup_ack import make_ack

PHRASES = {"lists": {"wakeup": {"pt": ["Olá", "Sim?"]}}}


def make_generator(tmp_path, config=None, fetch=None, ack=None):
    """A generator with its sent messages captured and a working download."""
    if ack is None:
        ack = make_ack(tmp_path, config={"entity_id": "assist_satellite.lva", **(config if config is not None else PHRASES)})
    sent = []
    generator = AckTtsGenerator(ack, sent.extend, fetch=fetch if fetch is not None else lambda url: b"audio")
    return generator, ack, sent


def announce(generator, text, media_id="http://ha.lan/api/tts_proxy/a.mp3"):
    """Push the announcement Home Assistant would send for a generated phrase."""
    return generator.handle_announce_request(VoiceAssistantAnnounceRequest(text=text, media_id=media_id))


def fail(generator, call_id):
    """Push the answer Home Assistant sends when an action could not be performed."""
    return generator.handle_action_response(HomeassistantActionResponse(call_id=call_id, success=False, error_message="boom"))


def wait_until(predicate, timeout=2.0):
    """Wait for the download thread to have written its file."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class TestGeneration:
    def test_requests_the_phrases_one_after_the_other(self, tmp_path):
        generator, _, sent = make_generator(tmp_path)

        generator.start()
        assert [(m.key, m.value) for m in sent[0].data] == [("entity_id", "assist_satellite.lva"), ("message", "Olá"), ("preannounce", "false")]
        assert sent[0].service == "assist_satellite.announce"
        assert sent[0].wants_response is False
        assert sent[0].call_id > 0

        assert announce(generator, "Olá") is True
        assert [(m.key, m.value) for m in sent[1].data if m.key == "message"] == [("message", "Sim?")]

        assert announce(generator, "Sim?") is True
        assert len(sent) == 2

    def test_the_audio_lands_in_the_cache(self, tmp_path):
        generator, ack, _ = make_generator(tmp_path)
        generator.start()

        assert announce(generator, "Olá", media_id="http://ha.lan/api/tts_proxy/a.wav") is True

        assert wait_until(lambda: find_cached_audio(ack.cache_dir, "wakeup", "pt", "Olá") is not None)
        assert find_cached_audio(ack.cache_dir, "wakeup", "pt", "Olá").read_bytes() == b"audio"

    def test_a_new_voice_replaces_the_audio(self, tmp_path):
        generator, ack, _ = make_generator(tmp_path, config={**PHRASES, "language": "pt"}, fetch=lambda url: b"new")
        # Plant the audio of an older run under the key the phrase uses
        old = ack.cache_dir / f"{cache_key('wakeup', 'pt', 'Olá')}.mp3"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"old")

        generator.start()
        assert announce(generator, "Olá", media_id="http://ha.lan/api/tts_proxy/a.mp3") is True

        def new_audio():
            cached = find_cached_audio(ack.cache_dir, "wakeup", "pt", "Olá")
            return cached.read_bytes() if cached is not None else None

        assert wait_until(lambda: new_audio() == b"new")

    def test_a_failed_action_skips_the_phrase(self, tmp_path):
        generator, _, sent = make_generator(tmp_path)
        generator.start()

        assert fail(generator, sent[0].call_id) is True

        assert [(m.key, m.value) for m in sent[1].data if m.key == "message"] == [("message", "Sim?")]

    def test_an_answer_without_announcement_skips_the_phrase(self, tmp_path):
        generator, _, sent = make_generator(tmp_path)
        generator.start()

        # The action returned, but no announcement came: the entity may be wrong
        assert generator.handle_action_response(HomeassistantActionResponse(call_id=sent[0].call_id, success=True)) is True

        assert [(m.key, m.value) for m in sent[1].data if m.key == "message"] == [("message", "Sim?")]

    def test_a_timeout_skips_the_phrase(self, tmp_path, monkeypatch):
        import linux_voice_assistant.wakeup_ack_tts as wakeup_ack_tts

        timers = MagicMock()
        monkeypatch.setattr(wakeup_ack_tts, "threading", timers)
        generator, _, sent = make_generator(tmp_path)
        generator.start()

        _interval, on_timeout = timers.Timer.call_args.args
        on_timeout(*timers.Timer.call_args.kwargs["args"])

        assert [(m.key, m.value) for m in sent[1].data if m.key == "message"] == [("message", "Sim?")]

    def test_three_failures_in_a_row_stop_the_run(self, tmp_path, caplog):
        generator, _, sent = make_generator(tmp_path, config={"entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["Um", "Dois", "Três", "Quatro"]}}})
        generator.start()

        for _ in range(3):
            fail(generator, sent[-1].call_id)

        assert len(sent) == 3
        assert announce(generator, "Quatro") is False
        assert "cannot generate the spoken wake word acknowledgements" in caplog.text

    def test_the_answer_to_an_earlier_call_is_ignored(self, tmp_path):
        generator, _, sent = make_generator(tmp_path)
        generator.start()
        first_call_id = sent[0].call_id
        assert announce(generator, "Olá") is True

        assert generator.handle_action_response(HomeassistantActionResponse(call_id=first_call_id, success=True)) is False
        assert len(sent) == 2

    def test_announcements_of_other_texts_are_left_alone(self, tmp_path):
        generator, _, sent = make_generator(tmp_path)
        generator.start()

        assert announce(generator, "Something else entirely") is False

    def test_a_late_announcement_is_captured_without_disturbing_the_run(self, tmp_path):
        generator, ack, sent = make_generator(tmp_path, config={"entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": ["A", "B", "C"]}}})
        generator.start()

        assert announce(generator, "B") is True
        assert wait_until(lambda: find_cached_audio(ack.cache_dir, "wakeup", "pt", "B") is not None)
        assert len(sent) == 1  # A is still being generated

        assert announce(generator, "A") is True
        assert [(m.key, m.value) for m in sent[1].data if m.key == "message"] == [("message", "C")]

    def test_stop_abandons_the_run(self, tmp_path):
        generator, _, _ = make_generator(tmp_path)
        generator.start()
        generator.stop()

        assert announce(generator, "Olá") is False

    def test_no_phrases_no_requests(self, tmp_path):
        generator, _, sent = make_generator(tmp_path, config={"entity_id": "assist_satellite.lva", "lists": {"wakeup": {"pt": []}}})
        generator.start()

        assert sent == []

    def test_later_runs_only_generate_the_missing_audio(self, tmp_path):
        generator, ack, _ = make_generator(tmp_path)
        generator.start()
        assert announce(generator, "Olá") is True
        assert announce(generator, "Sim?") is True
        assert wait_until(lambda: find_cached_audio(ack.cache_dir, "wakeup", "pt", "Olá") is not None and find_cached_audio(ack.cache_dir, "wakeup", "pt", "Sim?") is not None)

        find_cached_audio(ack.cache_dir, "wakeup", "pt", "Olá").unlink()
        restarted, _, restarted_sent = make_generator(tmp_path, ack=ack)
        restarted.start()

        assert len(restarted_sent) == 1
        assert [(m.key, m.value) for m in restarted_sent[0].data if m.key == "message"] == [("message", "Olá")]


class TestSatelliteGeneration:
    def make_satellite_with_feature(self, tmp_path, monkeypatch):
        monkeypatch.setattr("linux_voice_assistant.wakeup_ack_tts.download", lambda url: b"audio")
        ack = make_ack(tmp_path, config={"entity_id": "assist_satellite.lva", **PHRASES})
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()
        return sat, ack

    def sent_actions(self, sat):
        return [msg for call in sat.send_messages.call_args_list for msg in call.args[0] if isinstance(msg, HomeassistantActionRequest) and msg.service == "assist_satellite.announce"]

    def test_generation_starts_when_home_assistant_accepts_actions(self, tmp_path, monkeypatch):
        sat, _ = self.make_satellite_with_feature(tmp_path, monkeypatch)

        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

        actions = self.sent_actions(sat)
        assert len(actions) == 1
        assert [(m.key, m.value) for m in actions[0].data if m.key == "message"] == [("message", "Olá")]

    def test_nothing_is_generated_without_an_entity(self, tmp_path):
        ack = make_ack(tmp_path)  # no entity_id
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()

        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

        assert self.sent_actions(sat) == []

    def test_the_generated_announcement_is_not_played(self, tmp_path, monkeypatch):
        sat, _ = self.make_satellite_with_feature(tmp_path, monkeypatch)
        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

        responses = list(sat.handle_message(VoiceAssistantAnnounceRequest(text="Olá", media_id="http://ha.lan/api/tts_proxy/a.mp3")))

        assert any(isinstance(response, VoiceAssistantAnnounceFinished) for response in responses)
        sat.state.tts_player.play.assert_not_called()

    def test_a_real_announcement_is_still_played(self, tmp_path, monkeypatch):
        sat, _ = self.make_satellite_with_feature(tmp_path, monkeypatch)
        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

        list(sat.handle_message(VoiceAssistantAnnounceRequest(text="The timer is up", media_id="http://ha.lan/api/tts_proxy/a.mp3")))

        sat.state.tts_player.play.assert_called_once()

    def test_generation_stops_when_the_connection_is_gone(self, tmp_path, monkeypatch):
        sat, _ = self.make_satellite_with_feature(tmp_path, monkeypatch)
        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

        list(sat.handle_message(VoiceAssistantAnnounceRequest(text="Olá", media_id="http://ha.lan/api/tts_proxy/a.mp3")))
        sat._stop_ack_tts_generation()  # pylint: disable=protected-access  # what the disconnect handler does

        assert list(sat.handle_message(VoiceAssistantAnnounceRequest(text="Sim?", media_id="http://ha.lan/api/tts_proxy/b.mp3"))) == []
        sat.state.tts_player.play.assert_called_once()  # "Sim?" is a real announcement again

    def test_a_configuration_change_generates_the_new_phrases(self, tmp_path, monkeypatch):
        monkeypatch.setattr("linux_voice_assistant.wakeup_ack_tts.download", lambda url: b"audio")
        config = {"entity_id": "assist_satellite.lva", "language": "en", "lists": {"wakeup": {"en": ["One"]}}}
        ack = make_ack(tmp_path, config=config)
        sat = make_satellite(tmp_path, {"wakeup_ack": ack})
        sat.send_messages = MagicMock()

        list(sat.handle_message(SubscribeHomeassistantServicesRequest()))
        list(sat.handle_message(VoiceAssistantAnnounceRequest(text="One", media_id="http://ha.lan/api/tts_proxy/a.mp3")))
        assert wait_until(lambda: find_cached_audio(ack.cache_dir, "wakeup", "en", "One") is not None)

        (tmp_path / "wakeup_ack.json").write_text(json.dumps({**config, "lists": {"wakeup": {"en": ["One", "Two"]}}}), encoding="utf-8")
        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        texts = [{m.key: m.value for m in action.data}.get("message") for action in self.sent_actions(sat)]
        assert texts == ["One", "Two"]
