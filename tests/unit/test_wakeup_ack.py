"""Unit tests for the spoken wake word acknowledgement phrases."""

import json
import random

from linux_voice_assistant.wakeup_ack import KIND_FOR_MOMENT, MOMENT_CONTINUED_CONVERSATION, MOMENT_PROCESSING, MOMENT_WAKEUP, PhraseStore, normalize_language


class TestBuiltInPhrases:
    def test_the_languages_have_phrases(self):
        store = PhraseStore()

        assert store.pick("wakeup", "pt") is not None
        assert store.pick("wakeup", "en") is not None
        assert store.pick("processing", "pt") is not None
        assert store.pick("processing", "en") is not None

    def test_a_language_without_phrases_keeps_the_sound_of_the_moment(self):
        assert PhraseStore().pick("wakeup", "fr") is None

    def test_the_language_matches_loosely(self):
        store = PhraseStore()
        assert normalize_language("pt-BR") == "pt"
        picked = store.pick("wakeup", "pt-BR")
        assert picked in PhraseStore()._phrases["wakeup"]["pt"]  # pylint: disable=protected-access

    def test_never_the_same_phrase_twice_in_a_row(self):
        store = PhraseStore(rng=random.Random(1))
        first = store.pick("wakeup", "pt")
        second = store.pick("wakeup", "pt")
        assert first != second

    def test_every_moment_has_a_kind(self):
        assert KIND_FOR_MOMENT == {MOMENT_WAKEUP: "wakeup", MOMENT_CONTINUED_CONVERSATION: "wakeup", MOMENT_PROCESSING: "processing"}


class TestOverrideFile:
    def write(self, tmp_path, data):
        path = tmp_path / "wakeup_ack.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_the_file_replaces_the_phrases_of_its_languages(self, tmp_path):
        store = PhraseStore(self.write(tmp_path, {"pt": {"wakeup": ["Olá"]}}))

        assert store.pick("wakeup", "pt") == "Olá"
        # The other language and the other kind keep their built-in phrases
        assert store.pick("wakeup", "en") is not None
        assert store.pick("processing", "pt") is not None

    def test_a_new_language_is_added(self, tmp_path):
        store = PhraseStore(self.write(tmp_path, {"fr": {"wakeup": ["Bonjour"]}}))

        assert store.pick("wakeup", "fr") == "Bonjour"

    def test_a_broken_file_keeps_the_built_in_phrases(self, tmp_path):
        path = tmp_path / "wakeup_ack.json"
        path.write_text("{not json", encoding="utf-8")

        assert PhraseStore(path).pick("wakeup", "pt") is not None

    def test_wrong_shapes_are_ignored(self, tmp_path):
        store = PhraseStore(self.write(tmp_path, {"pt": {"wakeup": "not a list", "bogus": ["x"]}, "en": ["not an object"]}))

        assert store.pick("wakeup", "pt") is not None
        assert store.pick("wakeup", "en") is not None

    def test_a_missing_file_keeps_the_built_in_phrases(self, tmp_path):
        assert PhraseStore(tmp_path / "absent.json").pick("wakeup", "pt") is not None


class TestOldShapeFile:
    def test_the_phrases_of_an_earlier_version_are_used(self, tmp_path):
        import json as json_module

        path = tmp_path / "wakeup_ack.json"
        path.write_text(
            json_module.dumps(
                {
                    "enabled": True,
                    "language": "auto",
                    "entity_id": "assist_satellite.lva",
                    "mode": {"wakeup": True},
                    "lists": {"wakeup": {"pt": ["Olá antigo"]}, "processing": {"pt": ["Um segundo antigo"]}},
                }
            ),
            encoding="utf-8",
        )

        store = PhraseStore(path)

        assert store.pick("wakeup", "pt") == "Olá antigo"
        assert store.pick("processing", "pt") == "Um segundo antigo"
