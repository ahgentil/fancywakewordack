"""Unit tests for the spoken wake word acknowledgement in the satellite."""

import json
from unittest.mock import MagicMock

from aioesphomeapi import VoiceAssistantEventType

from linux_voice_assistant.ha_gateway import AssistantInfo
from linux_voice_assistant.wakeup_ack import PhraseStore
from tests.unit.conftest import make_satellite

GATEWAY_ANSWERS = AssistantInfo(name="Super Mic PT", language="pt", tts_engine="tts.piper", tts_language="pt-BR", tts_voice="pt_BR-faber-medium")


def make_spoken_satellite(tmp_path, monkeypatch, language="pt", url="http://ha.lan/api/tts_proxy/a.mp3"):
    """A satellite whose acknowledgements speak: the switch is on and Home Assistant answers."""

    # The acknowledgement delivers in its own thread; the tests run it inline
    class InlineThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):  # pylint: disable=unused-argument,too-many-arguments
            self._target = target
            self._args = args

        def start(self):
            self._target(*self._args)

    monkeypatch.setattr("linux_voice_assistant.satellite.threading", MagicMock(Thread=InlineThread))

    gateway = MagicMock()
    gateway.available.return_value = True
    gateway.assistant_info.return_value = GATEWAY_ANSWERS._replace(language=language) if language != "pt" else GATEWAY_ANSWERS
    gateway.tts_url.return_value = url

    sat = make_satellite(tmp_path, {"phrase_store": PhraseStore(), "ha_gateway": gateway})
    sat.state.spoken_ack_enabled = True
    sat.send_messages = MagicMock()
    return sat, gateway


class TestWakeWord:
    def test_the_wake_word_speaks_in_the_language_of_the_assistant(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch)

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        gateway.tts_url.assert_called_once()
        assert gateway.tts_url.call_args.args[0] in PhraseStore()._phrases["wakeup"]["pt"]  # pylint: disable=protected-access
        assert sat.state.tts_player.play.call_args.args[0] == "http://ha.lan/api/tts_proxy/a.mp3"

    def test_the_chime_stays_without_the_switch(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch)
        sat.state.spoken_ack_enabled = False

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        gateway.tts_url.assert_not_called()
        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_the_chime_stays_without_a_home_assistant_token(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch)
        gateway.available.return_value = False

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_the_chime_stays_when_the_language_has_no_phrases(self, tmp_path, monkeypatch):
        sat, _ = make_spoken_satellite(tmp_path, monkeypatch, language="fr")

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_the_chime_stays_when_the_synthesis_fails(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch, url=None)

        sat.wakeup(MagicMock(wake_word="Hey Jarvis"))

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.wakeup_sound

    def test_a_phrase_of_a_finished_moment_is_dropped(self, tmp_path, monkeypatch):
        sat, _ = make_spoken_satellite(tmp_path, monkeypatch)

        sat._deliver_spoken_ack("wakeup", None, sat.state.wakeup_sound, lambda: False)  # pylint: disable=protected-access

        sat.state.tts_player.play.assert_not_called()


class TestOtherMoments:
    def test_the_processing_moment_speaks(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch)
        sat.state.thinking_sound_enabled = True

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        gateway.tts_url.assert_called_once()
        assert sat.state.tts_player.play.call_args.args[0] == "http://ha.lan/api/tts_proxy/a.mp3"

    def test_the_processing_moment_keeps_its_sound_without_the_switch(self, tmp_path, monkeypatch):
        sat, _ = make_spoken_satellite(tmp_path, monkeypatch)
        sat.state.thinking_sound_enabled = True
        sat.state.spoken_ack_enabled = False

        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

        assert sat.state.tts_player.play.call_args.args[0] == sat.state.processing_sound


class TestSwitch:
    def test_the_switch_is_off_by_default_and_persists(self, tmp_path, monkeypatch):
        sat, _ = make_spoken_satellite(tmp_path, monkeypatch)
        sat.state.spoken_ack_enabled = False

        sat._set_spoken_ack_enabled(True)  # pylint: disable=protected-access

        assert sat.state.spoken_ack_enabled is True
        assert sat.state.preferences.spoken_ack == 1
        assert json.loads(sat.state.preferences_path.read_text(encoding="utf-8"))["spoken_ack"] == 1


class TestAssistantEntities:
    def test_the_entities_show_the_selected_assistant(self, tmp_path, monkeypatch):
        from linux_voice_assistant.entity import AssistantTextEntity

        sat, _ = make_spoken_satellite(tmp_path, monkeypatch)
        sat._assistant_info = GATEWAY_ANSWERS  # pylint: disable=protected-access

        texts = [entity for entity in sat.state.entities if isinstance(entity, AssistantTextEntity)]
        assert [entity.object_id for entity in texts] == ["assistant", "tts_language", "tts_voice"]
        assert [entity.state_message().state for entity in texts] == ["Super Mic PT", "pt", "pt_BR-faber-medium"]


class TestFollowUpAfterAQuestion:
    def run_follow_up(self, sat, reply_text):
        from unittest.mock import patch

        sat._continue_conversation = True  # pylint: disable=protected-access
        sat.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_START, {"text": reply_text})
        with patch("linux_voice_assistant.satellite.threading.Timer") as timer:
            sat._tts_finished()  # pylint: disable=protected-access
        timer.call_args.args[1]()

    def test_no_ack_when_the_reply_is_a_question(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch)

        self.run_follow_up(sat, "How can I help you?")

        gateway.tts_url.assert_not_called()
        sat.state.tts_player.play.assert_not_called()

    def test_the_ack_speaks_when_the_reply_is_a_statement(self, tmp_path, monkeypatch):
        sat, gateway = make_spoken_satellite(tmp_path, monkeypatch)

        self.run_follow_up(sat, "The light is on.")

        gateway.tts_url.assert_called_once()
        assert sat.state.tts_player.play.call_args.args[0] == "http://ha.lan/api/tts_proxy/a.mp3"
