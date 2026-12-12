"""Spoken wake word acknowledgements: the phrases to say and their languages.

The phrases ship with LVA (Portuguese and English). An optional JSON file next to the
preferences file (``wakeup_ack.json``) replaces them per language and per moment:

.. code-block:: json

    {
      "pt": {"wakeup": ["Estou aqui"], "processing": ["Um segundo"]},
      "en": {"wakeup": ["Yes?"], "processing": ["One second"]}
    }

The language of a phrase list follows the voice assistant selected on the device: Home
Assistant tells the gateway (:mod:`linux_voice_assistant.ha_gateway`) which language that
assistant speaks, and a language without a phrase list keeps the sound of the moment
(the chime) — there is no fallback to another language.
"""

import copy
import json
import logging
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

_LOGGER = logging.getLogger(__name__)

MOMENT_WAKEUP = "wakeup"
MOMENT_CONTINUED_CONVERSATION = "continued_conversation"
MOMENT_PROCESSING = "processing"
MOMENTS = (MOMENT_WAKEUP, MOMENT_CONTINUED_CONVERSATION, MOMENT_PROCESSING)

# The phrase list kinds; the continued conversation answers a question like the wake word does
KIND_FOR_MOMENT = {MOMENT_WAKEUP: "wakeup", MOMENT_CONTINUED_CONVERSATION: "wakeup", MOMENT_PROCESSING: "processing"}

_BUILTIN: Dict[str, Dict[str, List[str]]] = {
    "wakeup": {
        "pt": [
            "Estou aqui",
            "Estou a ouvir",
            "Como posso ajudar?",
            "Sim, diz-me",
            "Olá, tudo bem?",
            "Força, estou aqui",
            "Podes falar",
            "O que precisas?",
            "Conta-me",
            "Sim, estou aqui",
            "Em que posso ajudar?",
            "O que se passa?",
            "Olá! Como estás?",
            "Sim, estou a ouvir",
            "Estou por aqui",
            "Podes dizer",
            "Sim, claro",
            "Precisas de alguma coisa?",
            "Diz-me o que precisas",
            "Olá! Posso ajudar?",
            "Sim, continua",
            "Estou disponível para ajudar",
        ],
        "en": [
            "Yes?",
            "I'm listening",
            "Go ahead",
            "How can I help?",
            "Hello!",
            "I'm here",
            "Tell me",
            "I'm right here",
            "You can talk",
            "What do you need?",
            "I'm here for you",
            "Go on",
            "What's going on?",
            "Need a hand?",
            "Tell me more",
            "I'm right here for you",
            "You can say it",
            "I'm ready",
            "Do you need anything?",
            "I'm following",
            "Tell me what you need",
            "I'm available to help",
        ],
    },
    "processing": {
        "pt": ["Um segundo", "Um momento", "Deixa comigo"],
        "en": ["One second", "One moment", "On it"],
    },
}


def normalize_language(language: str) -> str:
    """The plain language code of a language tag, ``pt-BR`` becomes ``pt``."""
    return (language or "").split("-")[0].split("_")[0].lower()


class PhraseStore:
    """
    The phrases to speak for a moment, in the language of the selected assistant.

    :param override_file: JSON file that replaces phrases per language and kind, if present.
    :param rng: Random source, for tests.
    """

    def __init__(self, override_file: Optional[Path] = None, rng: Optional[random.Random] = None) -> None:
        self._phrases = copy.deepcopy(_BUILTIN)
        self._rng = rng if rng is not None else random.Random()
        self._last: Dict[str, str] = {}
        self._override_file = override_file
        self._load_override()

    def pick(self, kind: str, language: str) -> Optional[str]:
        """
        A random phrase, never the one just spoken. The language is matched loosely,
        so ``pt-BR`` finds the ``pt`` list.
        :param kind: ``wakeup`` or ``processing``.
        :param language: The language of the selected voice assistant.
        :return: The phrase, or None when this language has no list (the caller keeps its sound).
        """
        wanted = normalize_language(language)
        phrases = next((phrases for spoken, phrases in (self._phrases.get(kind) or {}).items() if normalize_language(spoken) == wanted), None)
        if not phrases:
            _LOGGER.debug("No %s phrases for the language %s", kind, language)
            return None

        previous = self._last.get(kind)
        choices = [phrase for phrase in phrases if phrase != previous] or phrases
        phrase = self._rng.choice(choices)
        self._last[kind] = phrase
        return phrase

    def _load_override(self) -> None:
        """Replace phrases with the ones of the override file, when it exists and is readable."""
        if self._override_file is None or not self._override_file.exists():
            return

        try:
            data = json.loads(self._override_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _LOGGER.warning("The wake word acknowledgement phrase file %s cannot be read, keeping the built-in phrases", self._override_file)
            return

        if not isinstance(data, dict):
            _LOGGER.warning("The wake word acknowledgement phrase file %s must be a JSON object, keeping the built-in phrases", self._override_file)
            return

        if "lists" in data:
            # A file of the earlier versions kept the phrases under "lists" and had more keys
            _LOGGER.info("The wake word acknowledgement phrase file %s is from an earlier version: its phrase lists are used and its other keys are ignored", self._override_file)
            data = _phrases_of_the_old_shape(data)

        for language, kinds in data.items():
            if not isinstance(kinds, dict):
                _LOGGER.warning("Ignoring the phrases of %r in %s: they must be an object of phrase lists", language, self._override_file)
                continue
            for kind, phrases in kinds.items():
                if kind not in ("wakeup", "processing") or not isinstance(phrases, list) or not all(isinstance(phrase, str) for phrase in phrases):
                    _LOGGER.warning("Ignoring %r of %r in %s: it must be a list of phrases", kind, language, self._override_file)
                    continue
                self._phrases.setdefault(kind, {})[str(language)] = list(phrases)

        _LOGGER.debug("The wake word acknowledgement phrases of %s are in use", self._override_file)


def _phrases_of_the_old_shape(data: Dict[str, Any]) -> Dict[str, Dict[str, List[str]]]:
    """
    The phrases of an earlier configuration file, which kept them under ``lists``
    (kind -> language -> phrases) instead of (language -> kind -> phrases).
    """
    phrases: Dict[str, Dict[str, List[str]]] = {}
    lists = data.get("lists")
    if isinstance(lists, dict):
        for kind, languages in lists.items():
            if not isinstance(languages, dict):
                continue
            for language, items in languages.items():
                if isinstance(items, list) and all(isinstance(phrase, str) for phrase in items):
                    phrases.setdefault(str(language), {})[str(kind)] = list(items)
    return phrases
