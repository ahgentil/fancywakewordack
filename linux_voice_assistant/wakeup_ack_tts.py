"""Generating the TTS audio of the wake word acknowledgement phrases through Home Assistant.

Home Assistant synthesises every phrase with the TTS of the selected voice assistant when
LVA calls the ``assist_satellite.announce`` action on the satellite's own entity (the
``entity_id`` of the acknowledgement configuration) and pushes each audio URL back as a
``VoiceAssistantAnnounceRequest``. This module captures those URLs, downloads the audio
into the cache and answers ``VoiceAssistantAnnounceFinished`` without playing anything,
so the phrases are ready before the next wake word. See docs/plans/fancy-wakeword.md.
"""

import logging
import os
import threading
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Callable, Iterable, List, Optional, Tuple

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    HomeassistantActionRequest,
    HomeassistantActionResponse,
    HomeassistantServiceMap,
    VoiceAssistantAnnounceRequest,
)

from .wakeup_ack import WakeupAck, cache_key, find_cached_audio, phrase_items

if TYPE_CHECKING:
    from google.protobuf import message

_LOGGER = logging.getLogger(__name__)

ANNOUNCE_ACTION = "assist_satellite.announce"
# Call ids of the generation are kept in their own range so they can never collide with the timer list requests
_FIRST_CALL_ID = 1 << 30
# An action that Home Assistant cannot perform this many times in a row stops the run (for example when its entity is wrong)
_MAX_CONSECUTIVE_FAILURES = 3
_DOWNLOAD_TIMEOUT_SECONDS = 30.0


def download(url: str) -> Optional[bytes]:
    """
    The audio file behind a media URL of Home Assistant.
    :param url: Media URL of a VoiceAssistantAnnounceRequest.
    :return: The audio bytes, or None when the URL cannot be fetched.
    """
    try:
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as response:
            data: bytes = response.read()
            return data
    except OSError as err:
        _LOGGER.warning("Cannot download the acknowledgement audio from %s: %s", url, err)
        return None


class AckTtsGenerator:
    """Generates the TTS audio of the acknowledgement phrases, one phrase at a time."""

    def __init__(self, ack: WakeupAck, send: Callable[[Iterable["message.Message"]], None], fetch: Optional[Callable[[str], Optional[bytes]]] = None) -> None:
        """
        :param ack: The wake word acknowledgement feature, whose cache is filled.
        :param send: Sends messages to Home Assistant on the connection that accepted actions.
        :param fetch: Downloads the audio of an announcement URL. Runs in its own thread; :func:`download` by default.
        """
        self._ack = ack
        self._send = send
        self._fetch = fetch if fetch is not None else download
        self._items: List[Tuple[str, str, str]] = []
        self._pending_call_id = _FIRST_CALL_ID
        self._consecutive_failures = 0

    def start(self) -> None:
        """
        Start generating. Every phrase is regenerated at the first start of the process (the
        assistant may speak with a new voice since the last run); later starts fill the gaps.
        """
        bootstrap = not self._ack.tts_bootstrap_done
        self._ack.tts_bootstrap_done = True

        items = phrase_items(self._ack.config)
        if not bootstrap:
            items = [item for item in items if find_cached_audio(self._ack.cache_dir, *item) is None]

        self._items = items
        if not items:
            _LOGGER.debug("The wake word acknowledgement audio is up to date")
            return

        _LOGGER.info("Generating the spoken wake word acknowledgements with the TTS of Home Assistant (%d phrase(s))", len(items))
        self._advance()

    def handle_announce_request(self, msg: VoiceAssistantAnnounceRequest) -> bool:
        """
        Take the announcement of a phrase that is being generated: it is not played, its audio
        is downloaded into the cache and Home Assistant is told that it is finished.
        :param msg: The announcement Home Assistant pushed.
        :return: True when the announcement belongs to the generation and must not be played.
        """
        if not self._items:
            return False

        # The phrase being generated comes first, so a phrase text that several lists share is assigned to the right one
        if msg.text == self._items[0][2]:
            kind, language, phrase = self._items.pop(0)
            self._cache(kind, language, phrase, msg.media_id)
            self._consecutive_failures = 0
            self._advance()
            return True

        late = [item for item in self._items if item[2] == msg.text]
        if not late:
            return False

        # An announcement of a phrase that was already given up on: capture it as well, but leave the current phrase waiting
        _LOGGER.debug("Capturing a late announcement of %r without playing it", msg.text)
        for item in late:
            self._items.remove(item)
            self._cache(*item, msg.media_id)
        return True

    def handle_action_response(self, msg: HomeassistantActionResponse) -> bool:
        """
        Take the answer of Home Assistant to a generation request. A failed action skips its
        phrase; after too many failures in a row the run stops with a hint.
        :param msg: The answer Home Assistant sent.
        :return: True when the answer belongs to the generation.
        """
        if not self._items or msg.call_id != self._pending_call_id:
            return False
        if msg.success:
            return True

        self._consecutive_failures += 1
        if self._consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
            _LOGGER.warning(
                "Home Assistant cannot generate the spoken wake word acknowledgements (%s). The wake-word chime is played instead. Check the entity_id in the acknowledgement configuration and that the device may perform Home Assistant actions",
                msg.error_message or "no reason given",
            )
            self._items = []
            return True

        _LOGGER.debug("Home Assistant could not generate %r: %s", self._items[0][2], msg.error_message or "no reason given")
        self._items.pop(0)
        self._advance()
        return True

    def stop(self) -> None:
        """Abandon a running generation, for example because the connection to Home Assistant is gone."""
        self._items = []

    def _advance(self) -> None:
        """
        Ask Home Assistant to speak the next phrase. The announcement that comes back is taken
        by :meth:`handle_announce_request`; a failed action by :meth:`handle_action_response`.
        """
        if not self._items:
            _LOGGER.debug("All wake word acknowledgement audio is generated")
            return

        kind, language, phrase = self._items[0]
        self._pending_call_id += 1
        _LOGGER.debug("Generating %r (%s, %s), call %d", phrase, language, kind, self._pending_call_id)
        self._send(
            [
                HomeassistantActionRequest(
                    service=ANNOUNCE_ACTION,
                    wants_response=True,
                    call_id=self._pending_call_id,
                    data=[
                        HomeassistantServiceMap(key="entity_id", value=self._ack.config.entity_id or ""),
                        HomeassistantServiceMap(key="message", value=phrase),
                        # No chime before the phrase: the audio is only captured, not played
                        HomeassistantServiceMap(key="preannounce", value="false"),
                    ],
                )
            ]
        )

    def _cache(self, kind: str, language: str, phrase: str, media_id: str) -> None:
        """
        Download the audio of a generated phrase into the cache, without holding up the next one.
        :param kind: Phrase list kind, ``wakeup`` or ``processing``.
        :param language: Language key of the phrase list the phrase belongs to.
        :param phrase: The phrase text.
        :param media_id: Media URL of the announcement carrying the audio.
        """
        if not media_id:
            _LOGGER.debug("Home Assistant generated no audio for %r", phrase)
            return

        threading.Thread(target=self._cache_in_thread, args=(kind, language, phrase, media_id), daemon=True).start()

    def _cache_in_thread(self, kind: str, language: str, phrase: str, media_id: str) -> None:
        """
        Download the audio of a phrase and write it to the cache. Runs in its own thread.
        :param kind: Phrase list kind, ``wakeup`` or ``processing``.
        :param language: Language key of the phrase list the phrase belongs to.
        :param phrase: The phrase text.
        :param media_id: Media URL of the announcement carrying the audio.
        """
        data = self._fetch(media_id)
        if data is None:
            return

        extension = os.path.splitext(urllib.parse.urlparse(media_id).path)[1] or ".mp3"
        key = cache_key(kind, language, phrase)
        cache_dir = self._ack.cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)

        # Written next to the cache and moved into place, so the audio is never half there.
        # One file per phrase: a new voice replaces the audio of the old one.
        target = cache_dir / f"{key}{extension}"
        temporary = cache_dir / f".{key}{extension}.part"
        temporary.write_bytes(data)
        for stale in cache_dir.glob(f"{key}.*"):
            if stale != target:
                stale.unlink()
        os.replace(temporary, target)
        _LOGGER.debug("Cached the wake word acknowledgement audio of %r (%s, %s)", phrase, language, kind)
