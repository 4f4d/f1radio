# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Small English phrase lexicon for radio retrieval, independent of telemetry."""

from __future__ import annotations

import re
from bisect import bisect_left

from f1radio.search import _words


# Match multi-word calls before their component words. In particular, a
# cancellation must consume "box", and a forecast must consume "rain".
_PIT = (r"box(?:ing)?(?! (?:crew|window|lane))(?: box\b)*|pit(?:ting)?(?! (?:lane|wall|crew|window|exit|entry|limiter))"
        r"|come (?:in|into the pits)|(?:call|bring) (?:the car|him|her|them|me|us) in"
        r"|(?:make|take) (?:a |the )?(?:pit )?stop|stop this lap")
_OUT = (r"(?:stay(?:ing)?|remain(?:ing)?) (?:out|on (?:the )?(?:track|circuit))"
        r"|keep (?:going|him out|the car out)|skip (?:the )?stop")
_NO = (r"do not|don t|dont|cannot|can not|can t|cant|no need|no|not going|not planning|not"
       r"|never|negative|avoid|won t|wont|instead of|rather than|without")
_CANCEL = (r"(?:cancel(?:l?ed|l?ing)?|abort(?:ed)?|forget|ignore|call off|scrap) "
           r"(?:(?:the|that|this|our|your) )?(?:(?:planned|scheduled|next) )?"
           r"(?:pit ?stop|stop|pit call|box(?: call)?|pitting|pit|it|that)"
           r"|(?:pit ?stop|stop|box(?: call)?|pit call) (?:is )?(?:cancelled|canceled|aborted|off)"
           r"|(?:pit )?crew (?:\w+ ){0,3}(?:stood|stand|standing) down|stand down (?:the )?(?:pit )?crew")
_PAIR = r"(?:both|two|2) (?:cars?|team ?mates?|drivers?)"
_WEATHER = r"rain(?:ing|s)?|showers?|drizzle"
_VIBRATION = r"vibrat(?:e|es|ing|ions?)|shak(?:e|es|ing)|wobbl(?:e|es|ing)|judder(?:ing)?"
_RULES = {
    "cancel_stop": _CANCEL,
    "negative_pit": rf"(?:{_NO}) (?:to )?(?:{_PIT}|pitstop|stop this lap)",
    "negative_out": rf"(?:do not|don t|dont|cannot|can t|cant|not|never|avoid|won t) (?:to )?(?:{_OUT})",
    "double_stack": (rf"double ?stack(?:ing)?|{_PAIR} (?:are )?(?:pit(?:ting)?|box(?:ing)?|stopping|coming in|"
                     rf"queu(?:ed|ing) (?:\w+ ){{0,3}}pit(?: box)?)"
                     rf"|(?:pit|box|stop|service|stack) {_PAIR}|(?:pit|box|stop) together"),
    "undercut": (r"under ?cut(?:ting)?|(?:early|earlier) (?:pit )?stop"
                 r"|(?:pit(?:ting)?|box(?:ing)?|stop(?:ping)?) (?:early|earlier|before|first)"),
    "overcut": (r"over ?cut(?:ting)?|(?:late|later) (?:pit )?stop"
                r"|(?:pit(?:ting)?|box(?:ing)?|stop(?:ping)?) (?:late|later|after)"
                r"|(?:extend|lengthen) (?:the |this |our )?stint"),
    "pit_in": _PIT,
    "stay_out": _OUT,
    "fuel_saving": (r"lift(?:ing)? (?:and |n )?coast(?:ing)?|(?:save|saving|conserve|conserving) (?:some |more )?fuel"
                    r"|fuel (?:save|saving|management|conservation|target)|(?:reduce|cut) fuel (?:use|consumption)"),
    "tyre_saving": (r"(?:manage|protect|save|preserve|look after|nurse) (?:the |your |our )?"
                    r"(?:t[yi]res|rubber|rears|fronts)|t[yi]re (?:management|saving)"),
    "tyre_wear": (r"(?:t[yi]res?|rubber|rears|fronts) (?:are )?(?:wear|degradation|deg|gone|worn|finished|dead)"
                  r"|(?:worn|degraded|dead) (?:t[yi]res|rubber|rears|fronts)"
                  r"|(?:no|losing|lost|lack of|loss of|low|poor) (?:grip|traction)"),
    "tyre_grip": r"(?:good|excellent|plenty of|lots of) (?:grip|traction|t[yi]re life)",
    "no_push": rf"(?:{_NO}) push(?:ing)?|back off|reduce pace",
    "push": r"push(?:ing)?|full pace|flat out|give (?:it )?everything|maximum attack",
    "rain_ended": (rf"(?:{_WEATHER}) (?:has |is )?(?:stopped|ended|over|cleared|gone|finished)"
                   r"|(?:stopped|finished) raining|no (?:more|longer) (?:rain|raining)|drying (?:up|out)"),
    "no_rain": rf"(?:no|not|isn t|is not|don t expect|not expecting) (?:{_WEATHER})|(?:{_WEATHER}) (?:is )?not expected",
    "rain_now": (rf"(?:{_WEATHER}) (?:now|here|already|started|(?:in|at|on) (?:turn|sector|corner|the track))"
                 r"|(?:it s |is |started |currently )raining|wet track|track is wet"),
    "rain_forecast": (rf"(?:{_WEATHER}) (?:is |will be )?(?:expected|forecast|coming|due|likely|possible|in|soon|on the way)"
                      rf"|(?:expect(?:ing|ed)?|possible|chance of|risk of|forecast for|when will it|will it|start|going to) "
                      rf"(?:(?:some|incoming|light|heavy|more) )?(?:{_WEATHER})"),
    "rain": _WEATHER,
    "slicks": r"slicks?|dry (?:weather )?t[yi]res",
    "intermediates": r"inters?|intermediates?",
    "wets": r"(?:full )?wets|wet t[yi]res",
    "virtual_safety_car": r"virtual safety car|vsc|v s c",
    "safety_car": r"safety car|sc",
    "red_flag": r"red flags?|race suspended",
    "yellow_flag": r"(?:double )?yellow flags?|yellows",
    "blue_flag": r"blue flags?",
    "track_limits": r"track limits?|exceed(?:ed|ing)? the limits",
    "no_damage": r"(?:no|without|negative|no sign of|no signs of) (?:front |rear |wing |floor |visible )*damage|undamaged",
    "damage": r"damage(?:d)?|broken (?:front |rear )?(?:wing|floor|suspension)",
    "puncture": r"punctures?|flat t[yi]re|losing (?:t[yi]re )?pressure",
    "contact": r"(?:hit|clipped|touched|struck) (?:the |a )?(?:wall|barrier|kerb|curb)|contact",
    "damage_check": r"(?:check|inspect|look at) (?:the |my |our )?(?:(?:front|rear) wing|floor|nose|suspension)",
    "brakes_cool": (r"(?:cold|cool) brakes|brakes? (?:temp(?:erature)?s? )?(?:are )?(?:too )?"
                     r"(?:cold|low|fine|normal|not overheating|not hot)"),
    "brake_heat": (r"(?:overheating|hot|cool(?:ing)?) (?:the |your )?brakes?"
                   r"|brakes? (?:(?:are|getting|too|very) )*(?:overheating|hot|heat|temp(?:erature)?s?|cooling)"),
    "drs_disabled": (r"drs (?:is |will be )?(?:disabled|off|not enabled|unavailable)"
                     r"|no drs|(?:disable|deactivate) drs"),
    "drs_enabled": (r"drs (?:is |will be )?(?:enabled|on|available|active)"
                    r"|(?:activate|enable|open) (?:the )?(?:drs|rear wing)"),
    "drs": r"drs|drag reduction system",
    "team_orders": (r"swap (?:cars|positions|places)|let (?:\w+ ){1,3}(?:by|through|past)"
                    r"|hold (?:your )?(?:position|station)|team orders"),
    "backup_plan": r"plan [b-z]|(?:alternative|alternate|backup|back up|fallback) (?:plan|strategy)",
    "no_vibration": rf"(?:no|no more|not|without) (?:{_VIBRATION})|(?:{_VIBRATION}) (?:has |is )?(?:gone|stopped)",
    "vibration": _VIBRATION,
    "no_bouncing": r"(?:no|no more|not|without) (?:bouncing|porpoising)",
    "bouncing": r"bounc(?:e|es|ing)|porpoising|bottoming out",
    "radio_check": (r"(?:radio|audio|comms|communication) (?:connection )?(?:test|check)"
                    r"|(?:can|could|do) (?:\w+ ){1,3}(?:hear|read) (?:me|us|the driver|the team)"),
    "power_ok": (r"no (?:power loss|loss of power|engine (?:issue|problem))|full power"
                 r"|power (?:is )?(?:back|restored|normal)"),
    "power_loss": (r"(?:no|low|less|losing|lost|loss of|down on|reduced) (?:engine )?power"
                   r"|power (?:drop|loss|cut)|(?:engine|motor|power unit) (?:issue|problem|failure|losing performance)"),
}
_WITHDRAWN = re.compile(rf"(?:this lap )?(?:{_CANCEL})\b")
_PATTERN = re.compile(r"\b(?:" + "|".join(f"(?P<{key}>{expr})" for key, expr in _RULES.items()) + r")\b")
_COMMANDS = {"pit_in", "stay_out", "negative_pit", "negative_out"}
_CONDITIONAL = re.compile(r"\b(?:if|unless|only when|in case|depending on|conditional|might|maybe)\b")
_CONFIRMED = re.compile(r"\b(?:confirmed|we confirm|affirmative|definitely)\b")


def _matches(words):
    """Yield (concept, first word, past last word), in quote order."""
    text = " ".join(words)
    offsets = [0]
    for word in words:
        offsets.append(offsets[-1] + len(word) + 1)
    for match in _PATTERN.finditer(text):
        first = bisect_left(offsets, match.start())
        last = bisect_left(offsets, match.end())
        label = match.lastgroup
        if label == "backup_plan" and words[first] == "plan":
            yield "plan_" + words[first + 1], first, last
        if label == "pit_in" and _WITHDRAWN.match(text, offsets[last]):
            continue
        if label in _COMMANDS:
            context = " ".join(words[max(0, first - 7):last + 5])
            if label in ("negative_pit", "negative_out"):
                yield "negative", first, last
                label = "stay_out" if label == "negative_pit" else "pit_in"
            if _CONDITIONAL.search(context):
                label = "conditional_pit" if label == "pit_in" else "conditional_stay_out"
            elif _CONFIRMED.search(context):
                yield "confirmed", first, last
        yield label, first, last


def concepts(text: str) -> tuple[str, ...]:
    """Return distinct racing labels in first mention order, including qualifiers."""
    if not isinstance(text, str):
        raise ValueError("Expected transcript text")
    return tuple(dict.fromkeys(label for label, _, _ in _matches(_words(text))))
