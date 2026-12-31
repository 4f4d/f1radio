# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Opt-in multilingual phrase replacements for local ranked search."""

from __future__ import annotations

from typing import Mapping, Optional

from f1radio.quality import _phrase
from f1radio.search import _words

_BUILTIN = {
    "de": {
        "stehendes wasser": "standing water",
        "wasser auf der strecke": "wet surface",
        "nasse strecke": "wet surface",
        "reifenverschleiß": "tyre wear",
        "reifen schonen": "manage tyres",
        "kraftstoff sparen": "save fuel",
        "sprit sparen": "save fuel",
        "rollen lassen": "lift and coast",
        "angreifen": "overtake",
        "schaden": "damage",
        "keine sicht": "cannot see",
        "starker sprühnebel": "heavy spray",
        "keine leistung": "power loss",
        "kein stehendes wasser": "no standing water",
        "kein regen": "no rain",
        "nicht in die box": "do not box this lap",
        "bleib draußen": "stay out",
        "nicht angreifen": "do not overtake",
        "regen": "rain",
        "regen erwartet": "rain expected",
        "es regnet": "raining now",
        "in die box": "box",
        "nicht überholen": "do not overtake",
        "überholen": "overtake"
    },
    "es": {
        "agua estancada": "standing water",
        "agua en la pista": "wet surface",
        "pista mojada": "wet surface",
        "desgaste de neumáticos": "tyre wear",
        "desgaste de neumaticos": "tyre wear",
        "cuidar los neumáticos": "manage tyres",
        "cuidar los neumaticos": "manage tyres",
        "ahorrar combustible": "save fuel",
        "levantar y dejar rodar": "lift and coast",
        "atacar": "overtake",
        "daños": "damage",
        "danos": "damage",
        "no veo": "cannot see",
        "mucha agua pulverizada": "heavy spray",
        "pérdida de potencia": "power loss",
        "perdida de potencia": "power loss",
        "sin agua estancada": "no standing water",
        "sin lluvia": "no rain",
        "no entres en boxes": "do not box this lap",
        "quédate fuera": "stay out",
        "no adelantes": "do not overtake",
        "lluvia": "rain",
        "se espera lluvia": "rain expected",
        "está lloviendo": "raining now",
        "entra en boxes": "box",
        "no se espera lluvia": "no rain expected",
        "no hay agua estancada": "no standing water",
        "adelanta": "overtake"
    },
    "fr": {
        "eau stagnante": "standing water",
        "eau sur la piste": "wet surface",
        "piste mouillée": "wet surface",
        "piste mouillee": "wet surface",
        "usure des pneus": "tyre wear",
        "préserver les pneus": "manage tyres",
        "preserver les pneus": "manage tyres",
        "économiser le carburant": "save fuel",
        "economiser le carburant": "save fuel",
        "lever et laisser rouler": "lift and coast",
        "attaquer": "overtake",
        "dégâts": "damage",
        "degats": "damage",
        "je ne vois rien": "cannot see",
        "fortes projections d'eau": "heavy spray",
        "perte de puissance": "power loss",
        "pas d’eau stagnante": "no standing water",
        "pas de pluie": "no rain",
        "ne rentre pas aux stands": "do not box this lap",
        "reste dehors": "stay out",
        "n’attaque pas": "do not overtake",
        "pluie": "rain",
        "pluie prévue": "rain expected",
        "il pleut": "raining now",
        "rentre aux stands": "box",
        "pas de pluie prévue": "no rain expected",
        "dépasse": "overtake"
    },
    "it": {
        "acqua stagnante": "standing water",
        "acqua in pista": "wet surface",
        "pista bagnata": "wet surface",
        "usura delle gomme": "tyre wear",
        "gestire le gomme": "manage tyres",
        "risparmiare carburante": "save fuel",
        "alzare e veleggiare": "lift and coast",
        "attaccare": "overtake",
        "danni": "damage",
        "non vedo": "cannot see",
        "spruzzi intensi": "heavy spray",
        "perdita di potenza": "power loss",
        "senza acqua stagnante": "no standing water",
        "niente pioggia": "no rain",
        "non entrare ai box": "do not box this lap",
        "resta fuori": "stay out",
        "non attaccare": "do not overtake",
        "pioggia": "rain",
        "pioggia prevista": "rain expected",
        "sta piovendo": "raining now",
        "entra ai box": "box",
        "entrare ai box": "box",
        "non è prevista pioggia": "no rain expected",
        "non c’è acqua stagnante": "no standing water",
        "sorpassa": "overtake"
    }
}


def racing_aliases(language: Optional[str] = None, custom: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    """Return local replacements with custom spellings taking priority."""
    if language is not None and (not isinstance(language, str) or language not in _BUILTIN):
        raise ValueError("Choose a supported vocabulary language: de, es, fr or it")
    builtin = _BUILTIN.get(language, {})
    if custom is None:
        return dict(builtin)
    if not isinstance(custom, Mapping) or len(custom) > 256:
        raise ValueError("Expected a local dictionary of up to 256 phrases")
    seen, overrides = set(), {}
    for spelling, canonical in custom.items():
        spelling, canonical = _phrase(spelling), _phrase(canonical)
        key = tuple(_words(spelling))
        if not key or key in seen or not _words(canonical):
            raise ValueError("Custom vocabulary contains duplicate or empty spellings")
        seen.add(key)
        overrides[spelling] = canonical
    return {k: v for k, v in builtin.items() if tuple(_words(k)) not in seen} | overrides
