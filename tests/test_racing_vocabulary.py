# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import pytest

from f1radio.racing_vocabulary import racing_aliases
from f1radio.ranked import expand_aliases


@pytest.mark.parametrize(("language", "spelling", "canonical"), [
    ("de", "Stehendes Wasser", "standing water"),
    ("es", "agua estancada", "standing water"),
    ("fr", "piste mouillée", "wet surface"),
    ("it", "risparmiare carburante", "save fuel"),
])
def test_language_dictionaries_are_explicit_and_local(language, spelling, canonical):
    assert racing_aliases() == {}
    aliases = racing_aliases(language)
    assert aliases[spelling.casefold()] == canonical


def test_custom_spellings_override_builtins_and_preserve_other_entries():
    aliases = racing_aliases("fr", {"Eau stagnante": "wet track", "boxer": "box this lap"})
    assert aliases["Eau stagnante"] == "wet track"
    assert aliases["boxer"] == "box this lap"
    assert "piste mouillée" in aliases


@pytest.mark.parametrize("language", ["en", "xx", "", None])
def test_unsupported_language_fails(language):
    if language is None:
        assert racing_aliases(None) == {}
    else:
        with pytest.raises(ValueError, match="supported"):
            racing_aliases(language)


@pytest.mark.parametrize("custom", [
    {"bad/path": "wet track"},
    {"good": "bad\\path"},
    {"": "standing water"},
    {"bad\nkey": "wet track"},
    {"x" * 129: "wet track"},
    {"one": "standing water", " ONE ": "power loss"},
    {"only": "valid", 3: "invalid"},
    {str(i): "phrase" for i in range(257)},
])
def test_invalid_custom_dictionaries_are_rejected(custom):
    with pytest.raises(ValueError):
        racing_aliases("de", custom)


def test_custom_map_without_language_is_available():
    assert racing_aliases(custom={"eau stagnante": "standing water"}) == {
        "eau stagnante": "standing water"
    }


@pytest.mark.parametrize(("language", "phrase", "canonical"), [
    ("de", "kein stehendes Wasser", "no standing water"),
    ("es", "sin agua estancada", "no standing water"),
    ("fr", "pas d’eau stagnante", "no standing water"),
    ("it", "non attaccare", "do not overtake"),
])
def test_full_negative_phrases_preserve_negation(language, phrase, canonical):
    aliases = racing_aliases(language)
    assert expand_aliases(phrase, aliases) == canonical
