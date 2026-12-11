"""Home Assistant as the add-on sees it: the selected voice assistant and the audio of its phrases.

The add-on runs with ``homeassistant_api: true``, so the Supervisor injects ``SUPERVISOR_TOKEN``
and proxies both Home Assistant APIs for it (``http://supervisor/core/api`` and its WebSocket).
That is enough to read the voice assistant selected on the device — its language, TTS engine and
voice — and to synthesise phrases with that TTS, without a token of the user and without the
"Allow the device to perform Home Assistant actions" setting.
"""

import json
import logging
import os
import threading
import time
import urllib.request
from typing import Any, Dict, List, NamedTuple, Optional

_LOGGER = logging.getLogger(__name__)

# The Supervisor proxies the Home Assistant APIs for add-ons
_SUPERVISOR_WS_URL = "ws://supervisor/core/api/websocket"
_SUPERVISOR_HTTP_URL = "http://supervisor/core/api"
_ENV_WS_URL = "HA_WS_URL"
_ENV_HTTP_URL = "HA_HTTP_URL"
# Injected by the Supervisor when the add-on declares homeassistant_api: true
_ENV_TOKEN = "SUPERVISOR_TOKEN"

_REQUEST_TIMEOUT = 10.0
# The selected voice assistant is re-read after this time; the user may switch it
_ASSISTANT_TTL = 60.0


class AssistantInfo(NamedTuple):
    """The voice assistant selected on the device, as Home Assistant knows it."""

    name: str
    language: str
    tts_engine: str
    tts_language: str
    tts_voice: Optional[str]


class HaGateway:
    """
    Reads the selected voice assistant from Home Assistant and synthesises phrase audio with its TTS.

    :param device_mac: MAC address of this satellite, to find its device in Home Assistant.
    :param timeout: Seconds a request to Home Assistant may take.
    """

    def __init__(self, device_mac: str, timeout: float = _REQUEST_TIMEOUT) -> None:
        self._mac = device_mac.replace(":", "").lower()
        self._timeout = timeout
        self._ws_url = os.environ.get(_ENV_WS_URL) or _SUPERVISOR_WS_URL
        self._http_url = (os.environ.get(_ENV_HTTP_URL) or _SUPERVISOR_HTTP_URL).rstrip("/")
        self._token = os.environ.get(_ENV_TOKEN, "")
        self._lock = threading.Lock()
        self._info: Optional[AssistantInfo] = None
        self._info_read_at = 0.0

    def available(self) -> bool:
        """Whether Home Assistant can be talked to at all; the add-on has to run with its token."""
        return bool(self._token)

    def assistant_info(self) -> Optional[AssistantInfo]:
        """
        The voice assistant selected on the device: its name, language and TTS.
        :return: None when Home Assistant is not reachable or the assistant cannot be resolved.
        """
        with self._lock:
            if self._info is not None and time.monotonic() - self._info_read_at < _ASSISTANT_TTL:
                return self._info

            info = self._read_assistant_info()
            if info is not None:
                self._info = info
                self._info_read_at = time.monotonic()
                _LOGGER.debug("The selected voice assistant is %s (language %s, TTS %s/%s)", info.name, info.language, info.tts_engine, info.tts_voice)
            return info

    def cached_info(self) -> Optional[AssistantInfo]:
        """The selected voice assistant as it was last read, without asking Home Assistant now."""
        return self._info

    def tts_url(self, text: str) -> Optional[str]:
        """
        The audio of a phrase, spoken by the selected assistant: its TTS engine, voice and language.
        :param text: The phrase to speak.
        :return: The URL of the audio, or None when it cannot be synthesised.
        """
        info = self.assistant_info()
        if info is None:
            return None

        body = {
            "engine": info.tts_engine,
            "message": text,
            "cache": False,
            "language": info.tts_language or info.language,
        }
        if info.tts_voice:
            body["options"] = {"voice": info.tts_voice}
        answer = self._http_json("POST", "/api/tts_get_url", body)
        url = answer.get("url") if isinstance(answer, dict) else None
        if not url:
            _LOGGER.warning("Home Assistant did not return audio for a wake word acknowledgement phrase: %s", answer)
        return url if isinstance(url, str) else None

    def _read_assistant_info(self) -> Optional[AssistantInfo]:
        """Find this device, the assistant selected on it, and the TTS of that assistant."""
        try:
            device_id = self._device_id()
            if device_id is None:
                return None

            pipeline_entity_id = self._pipeline_entity_id(device_id)
            if pipeline_entity_id is None:
                return None

            selected: Any = next((state for state in self._ws_array({"type": "get_states"}) if isinstance(state, dict) and state.get("entity_id") == pipeline_entity_id), None)
            if not isinstance(selected, dict):
                _LOGGER.warning("The pipeline selection %s has no state in Home Assistant", pipeline_entity_id)
                return None

            selected_name = str(selected.get("state") or "")
            if selected_name in ("", "unknown", "unavailable"):
                _LOGGER.warning("The pipeline selection %s is %r", pipeline_entity_id, selected_name)
                return None

            listing = self._ws_object({"type": "assist_pipeline/pipeline/listing"})
            pipelines = listing.get("pipelines")
            if not isinstance(pipelines, list):
                _LOGGER.warning("Home Assistant did not list its voice assistant pipelines: %s", listing)
                return None

            if selected_name == "Preferred":
                pipeline_id = listing.get("preferred_pipeline")
            else:
                pipeline_id = next((pipeline.get("id") for pipeline in pipelines if isinstance(pipeline, dict) and pipeline.get("name") == selected_name), None)
            if not pipeline_id:
                _LOGGER.warning("The selected voice assistant %r has no pipeline in Home Assistant", selected_name)
                return None

            config = self._ws_object({"type": "assist_pipeline/pipeline/get", "pipeline_id": pipeline_id})
            engine = config.get("tts_engine")
            if not engine:
                _LOGGER.warning("Home Assistant did not describe the voice assistant %r: %s", selected_name, config)
                return None

            language = config.get("tts_language") or config.get("language") or ""
            return AssistantInfo(
                name=selected_name,
                language=config.get("language") or language,
                tts_engine=engine,
                tts_language=language,
                tts_voice=config.get("tts_voice"),
            )
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Reading the selected voice assistant from Home Assistant failed")
            return None

    def _device_id(self) -> Optional[str]:
        """The device of this satellite in Home Assistant, found by its MAC address."""
        devices = [device for device in self._ws_array({"type": "config/device_registry/list"}) if isinstance(device, dict)]
        for device in devices:
            known = {
                str(value).replace(":", "").lower() for pair in list(device.get("identifiers") or []) + list(device.get("connections") or []) for value in (pair if isinstance(pair, list) else [pair])
            }
            if self._mac in known:
                device_id = device.get("id")
                return str(device_id) if device_id else None

        # A device that is found in a different way: the identifiers and connections of what Home Assistant knows
        seen = sorted(
            {
                str(value).replace(":", "").lower()
                for device in devices
                for pair in list(device.get("identifiers") or []) + list(device.get("connections") or [])
                for value in (pair if isinstance(pair, list) else [pair])
            }
        )
        _LOGGER.warning("Home Assistant has no device for the MAC %s; it knows %s", self._mac, seen)
        return None

    def _pipeline_entity_id(self, device_id: str) -> Optional[str]:
        """The pipeline selection of this device in Home Assistant (the entity behind its assistant choice)."""
        for entity in self._ws_array({"type": "config/entity_registry/list"}):
            if not isinstance(entity, dict) or entity.get("device_id") != device_id or not str(entity.get("entity_id") or "").startswith("assist_satellite."):
                continue
            config = self._ws_object({"type": "assist_satellite/get_configuration", "entity_id": entity.get("entity_id")})
            pipeline_entity_id = config.get("pipeline_entity_id")
            if pipeline_entity_id:
                return str(pipeline_entity_id)
        _LOGGER.warning("Home Assistant has no assist satellite for the device %s", device_id)
        return None

    def _ws_object(self, *commands: Dict[str, Any]) -> Dict[str, Any]:
        """The result of a WebSocket command as an object, or an empty one."""
        result = self._ws_call(*commands)
        return result if isinstance(result, dict) else {}

    def _ws_array(self, *commands: Dict[str, Any]) -> List[Any]:
        """The result of a WebSocket command as a list, or an empty one."""
        result = self._ws_call(*commands)
        return result if isinstance(result, list) else []

    def _ws_call(self, *commands: Dict[str, Any]) -> Any:
        """
        Send WebSocket commands to Home Assistant and return the result of the last one
        (a list of results when several commands are given).
        """
        from websockets.sync.client import connect  # imported here: not needed when the caller is mocked

        results: List[Any] = []
        header = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        with connect(self._ws_url, open_timeout=self._timeout, close_timeout=self._timeout, additional_headers=header) as ws:
            self._authenticate(ws)
            for index, command in enumerate(commands):
                call_id = index + 1
                ws.send(json.dumps({**command, "id": call_id}))
                while True:
                    answer = json.loads(ws.recv(timeout=self._timeout))
                    if answer.get("type") == "result" and answer.get("id") == call_id:
                        if not answer.get("success"):
                            raise RuntimeError(f"Home Assistant rejected {command.get('type')}: {answer.get('error')}")
                        results.append(answer.get("result"))
                        break
            return results[-1] if len(commands) == 1 else results

    def _authenticate(self, ws: Any) -> None:
        """
        Authenticate against Home Assistant's WebSocket API when it asks for it. The Supervisor
        proxy may already have done so (it connects as this add-on); a tolerant handshake covers both.
        """
        ws.send(json.dumps({"type": "auth", "access_token": self._token}))
        first = json.loads(ws.recv(timeout=self._timeout))
        if first.get("type") in ("auth_ok", "auth_required", "auth_invalid"):
            if first.get("type") == "auth_invalid":
                raise RuntimeError("Home Assistant rejected the token of the add-on")
            if first.get("type") == "auth_required":
                ws.send(json.dumps({"type": "auth", "access_token": self._token}))

    def _http_json(self, method: str, path: str, body: Dict[str, Any]) -> Any:
        """Call a Home Assistant REST endpoint and return its JSON answer."""
        request = urllib.request.Request(
            self._http_url + path,
            data=json.dumps(body).encode("utf-8"),
            method=method,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self._timeout) as response:
            return json.loads(response.read().decode("utf-8"))
