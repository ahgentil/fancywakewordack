"""Unit tests for the Home Assistant gateway."""

from unittest.mock import MagicMock

from linux_voice_assistant.ha_gateway import AssistantInfo, HaGateway

MAC = "88:A2:9E:DA:14:76"

# The MAC of an ESPHome device is in its connections, its identifiers name the node
DEVICE = {"id": "device-1", "identifiers": [["esphome", "lva-88a29eda1476"]], "connections": [["mac", "88:a2:9e:da:14:76"]]}
ENTITIES = [{"entity_id": "assist_satellite.lva", "device_id": "device-1"}]
CONFIGURATION = {"pipeline_entity_id": "select.lva_pipeline"}
STATES = [{"entity_id": "select.lva_pipeline", "state": "Super Mic PT"}]
LISTING = {
    "pipelines": [
        {"id": "pipe-pt", "name": "Super Mic PT", "language": "pt"},
        {"id": "pipe-en", "name": "English one", "language": "en"},
    ],
    "preferred_pipeline": "pipe-en",
}
PIPELINE = {"language": "pt", "tts_engine": "tts.piper", "tts_language": "pt-BR", "tts_voice": "pt_BR-faber-medium"}


def make_gateway(answers):
    """A gateway whose WebSocket commands are answered from the given mapping of command type to result."""
    gateway = HaGateway(MAC)
    gateway._token = "supervisor-token"  # pylint: disable=protected-access
    gateway._ws_call = MagicMock(side_effect=lambda *commands: [answers.get(command["type"]) for command in commands][0])  # pylint: disable=protected-access
    gateway._http_json = MagicMock(return_value={"url": "http://ha.lan/api/tts_proxy/a.mp3"})  # pylint: disable=protected-access
    return gateway


def default_answers():
    return {
        "config/device_registry/list": [DEVICE],
        "config/entity_registry/list": ENTITIES,
        "assist_satellite/get_configuration": CONFIGURATION,
        "get_states": STATES,
        "assist_pipeline/pipeline/listing": LISTING,
        "assist_pipeline/pipeline/get": PIPELINE,
    }


class TestAssistantInfo:
    def test_reads_the_selected_assistant(self):
        gateway = make_gateway(default_answers())

        info = gateway.assistant_info()

        assert info == AssistantInfo(name="Super Mic PT", language="pt", tts_engine="tts.piper", tts_language="pt-BR", tts_voice="pt_BR-faber-medium")

    def test_the_preferred_pipeline_is_resolved(self):
        answers = default_answers()
        answers["get_states"] = [{"entity_id": "select.lva_pipeline", "state": "Preferred"}]
        gateway = make_gateway(answers)

        info = gateway.assistant_info()

        assert info.name == "Preferred"
        assert info.tts_engine == "tts.piper"

    def test_an_unknown_assistant_resolves_nothing(self, caplog):
        answers = default_answers()
        answers["assist_pipeline/pipeline/get"] = None
        gateway = make_gateway(answers)

        with caplog.at_level("WARNING"):
            assert gateway.assistant_info() is None

        assert "did not describe the voice assistant" in caplog.text

    def test_the_info_is_read_once_per_minute(self):
        gateway = make_gateway(default_answers())

        gateway.assistant_info()
        gateway.assistant_info()

        calls = [call.args[0] for call in gateway._ws_call.call_args_list]  # pylint: disable=protected-access
        assert calls.count({"type": "assist_pipeline/pipeline/get", "pipeline_id": "pipe-pt"}) == 1

    def test_a_gateway_without_a_token_is_not_available(self, monkeypatch):
        monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
        assert HaGateway(MAC).available() is False


class TestTtsUrl:
    def test_asks_for_the_audio_in_the_voice_of_the_assistant(self):
        gateway = make_gateway(default_answers())

        assert gateway.tts_url("Um segundo") == "http://ha.lan/api/tts_proxy/a.mp3"

        method, path, body = gateway._http_json.call_args.args  # pylint: disable=protected-access
        assert method == "POST"
        assert path == "/api/tts_get_url"
        assert body == {"engine": "tts.piper", "message": "Um segundo", "cache": False, "language": "pt-BR", "options": {"voice": "pt_BR-faber-medium"}}

    def test_no_audio_without_an_assistant(self):
        answers = default_answers()
        answers["assist_pipeline/pipeline/get"] = None
        gateway = make_gateway(answers)

        assert gateway.tts_url("Um segundo") is None
        gateway._http_json.assert_not_called()  # pylint: disable=protected-access


class TestDeviceLookup:
    def test_the_mac_is_found_in_the_connections(self):
        gateway = make_gateway(default_answers())
        assert gateway._device_id() == "device-1"  # pylint: disable=protected-access

    def test_the_mac_is_found_in_the_identifiers(self):
        answers = default_answers()
        answers["config/device_registry/list"] = [{"id": "device-1", "identifiers": [["esphome", "88:a2:9e:da:14:76"]]}]
        gateway = make_gateway(answers)
        assert gateway._device_id() == "device-1"  # pylint: disable=protected-access

    def test_an_unknown_device_is_named_in_the_log(self, caplog):
        answers = default_answers()
        answers["config/device_registry/list"] = [{"id": "device-1", "identifiers": [["esphome", "something-else"]], "connections": [["mac", "00:11:22:33:44:55"]]}]
        gateway = make_gateway(answers)

        with caplog.at_level("WARNING"):
            assert gateway._device_id() is None  # pylint: disable=protected-access

        assert "001122334455" in caplog.text
