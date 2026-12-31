# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Fictional radio cues. No downloads, recognition or race data needed."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import jsonschema
import pytest

from f1radio.cli import main
from f1radio.projects import Project, ProjectEntry
from f1radio.quality import set_alias
from f1radio.ranked import expand_aliases, ranked_search, similar
from f1radio.recording import Segment
from f1radio.replay import RadioTimeline
from f1radio.schema import json_schema
from f1radio.search import search_transcripts
from f1radio.strategy import concepts
from f1radio.transcripts import Caption, Transcript, TranscriptStore


DATE = "2026-02-03T04:05:06Z"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.models.Clip.download", lambda *a: pytest.fail("unexpected download"))
    return TranscriptStore()


def add(store, number, *texts, start=5, end=20, reviewed=False):
    entry = ProjectEntry(
        f"f1r1_{number:064x}", 2026, "Test", "Race", None, None, f"A{number:02d}",
        number, DATE, "published", "", (), False, None, None, f"{number:064x}", 30,
    )
    cues = tuple(Caption(i + 0.5, i + 1, text) for i, text in enumerate(texts))
    record = store.save(Transcript(entry, start, end, cues, lap=9, team="Example"))
    return store.review(record.transcript_id, cues) if reviewed else record


@pytest.mark.parametrize("text, expected", [
    ("Box box box", ("pit_in",)),
    ("Stay out, do not box.", ("stay_out", "negative")),
    ("Don't box in this lap", ("negative", "stay_out")),
    ("Don’t stay out", ("negative", "pit_in")),
    ("Box only if it clears", ("conditional_pit",)),
    ("Unless told otherwise, stay out", ("conditional_stay_out",)),
    ("Confirmed, pit this lap", ("confirmed", "pit_in")),
    ("Cancel the pit stop!", ("cancel_stop",)),
    ("Box call cancelled", ("cancel_stop",)),
    ("Abort the stop, stay out", ("cancel_stop", "stay_out")),
    ("An earlier stop", ("undercut",)),
    ("Extend the stint", ("overcut",)),
    ("Both cars pitting together", ("double_stack",)),
    ("Lift & coast", ("fuel_saving",)),
    ("Manage your tires", ("tyre_saving",)),
    ("Possible light rain", ("rain_forecast",)),
    ("Rain in sector three", ("rain_now",)),
    ("It’s raining now", ("rain_now",)),
    ("No rain expected", ("no_rain",)),
    ("No significant rain expected for 30 minutes", ("rain_forecast_qualified",)),
    ("No standing water", ("no_standing_water",)),
    ("Do not ever push", ("no_push",)),
    ("Do not overtake", ("no_overtaking",)),
    ("Do not attack now", ("no_overtaking",)),
    ("No heavy spray", ("no_spray",)),
    ("Graining on the front tyres", ("tyre_wear",)),
    ("Get a run on the car ahead", ("overtaking",)),
    ("Heavy spray means poor visibility", ("spray", "visibility")),
    ("Rain has stopped", ("rain_ended",)),
    ("Virtual safety car", ("virtual_safety_car",)),
    ("No front wing damage", ("no_damage",)),
    ("DRS not enabled", ("drs_disabled",)),
    ("Boxer at the pit wall", ()),
])
def test_whole_phrases_and_polarity(text, expected):
    assert concepts(text) == expected


class SameVectors:
    key = "constant"
    dimension = 2

    def encode(self, texts):
        return [(1, 0) for _ in texts]


@pytest.mark.parametrize("embedder", [None, SameVectors()])
def test_do_not_reverse_calls_even_with_identical_vectors(store, embedder):
    for n, calls in enumerate([
        ["Box this lap"], ["Do not", "box", "this lap", "please"], ["Cancel", "the stop"],
        ["Box", "if it clears"], ["Stay out"], ["Box", "cancel that"],
    ], 1):
        add(store, n, *calls)
    for query, numbers in [
        ("Call the car in for a stop", {1}), ("box", {1}), ("stay out", {2, 5}),
        ("abort the stop", {3, 6}), ("conditional pit", {4}),
    ]:
        hits = ranked_search(query, store=store, embedder=embedder)
        assert {h.transcript.entry.driver_number for h in hits} == numbers
    assert ranked_search("double stack", store=store, embedder=embedder) == []


@pytest.mark.parametrize("query, answer", [
    ("How soon will it start raining?", "Rain expected in five minutes."),
    ("Is it raining now?", "It's raining."),
    ("Has it stopped raining?", "Rain has stopped."),
    ("Did they report damage?", "Wing damaged."),
    ("No damage", "No front wing damage."),
    ("DRS enabled", "DRS is available."),
    ("Push now", "Maximum attack."),
])
def test_conflicting_conditions(store, query, answer):
    for num, text in enumerate([
        "Rain expected in five minutes.", "It's raining.", "Rain has stopped.", "No rain expected.",
        "Wing damaged.", "No front wing damage.", "DRS is available.", "DRS disabled.",
        "Maximum attack.", "Do not push.",
    ], 1):
        add(store, num, text)
    hit, = ranked_search(query, store=store)
    assert hit.text == answer


def test_broad_rain_relation_is_lower_ranked_and_does_not_overstate(store):
    add(store, 1, "There is standing water on the back straight.")
    add(store, 2, "Rain is expected in five minutes.")
    add(store, 3, "No significant rain expected for at least 30 minutes.")
    add(store, 4, "No standing water on the racing line.")
    add(store, 5, "The water bottle is empty.")

    hits = ranked_search("rain")
    assert [hit.transcript.entry.driver_number for hit in hits] == [2, 3, 1]
    related = hits[-1]
    assert related.reasons == ("related:rain<-standing_water",)
    assert related.highlights == ("standing water",)
    assert related.score < hits[0].score
    expected = ranked_search("rain expected")
    assert [hit.transcript.entry.driver_number for hit in expected] == [2]
    assert not ranked_search("no rain")
    assert [hit.transcript.entry.driver_number for hit in ranked_search("rain", strategy="rain_forecast")] == [2]
    assert all(hit.transcript.entry.driver_number != 4 for hit in hits)
    assert all(hit.transcript.entry.driver_number != 5 for hit in hits)
    add(store, 6, "Heavy spray in sector two.")
    add(store, 7, "I cannot see the apex clearly.")
    spray, = ranked_search("visibility", store=store, driver=6)
    assert spray.reasons[0] == "related:visibility<-spray"
    assert spray.highlights == ("Heavy spray",)
    assert not ranked_search("rain", store=store, driver=7)


@pytest.mark.parametrize("cues, query", [
    (["No", "rain expected", "in five", "minutes"], "possible rain"),
    (["Rain", "has", "stopped"], "rain now"),
    (["No", "front wing", "damage"], "damage"),
    (["Don't", "push", "this lap"], "push"),
    (["No", "standing water"], "rain"),
    (["Do not", "overtake"], "overtake"),
    (["Do not ever", "push"], "push"),
])
def test_partial_windows_never_reverse_a_qualified_call(store, cues, query):
    add(store, 1, *cues)
    assert ranked_search(query, embedder=SameVectors()) == []


def test_window_filter_order_events_picks_and_revisions(store):
    source = add(store, 8, "Unrelated", "Lift and", "coast.", "Thank you", reviewed=True)
    add(store, 3, "fuel saving")
    filters = dict(driver="a08", team="example", year=2026, lap=9, race="test", session="Race",
                   reviewed_only=True, limit=1, strategy="fuel_saving")
    hit, = ranked_search("fuel saving", store=store, **filters)
    assert hit.text == "Lift and coast." and hit.highlights == ("Lift and coast",)
    assert "fuel_saving" in hit.reasons
    assert hit.pick().trim == Segment(6.5, 8)
    assert hit.pick(20, 20).trim == Segment(5, 20)
    assert hit.transcript == source
    assert hit.to_dict()["reviewed"] and hit.to_dict()["source_start"] == 5
    assert ranked_search("fuel saving", strategy="undercut") == []
    events = [
        dict(id="one", utc="2026-02-03T04:05:11Z", driver_number=8),
        dict(id="two", utc=DATE), dict(id="wrong", utc=DATE, driver_number=2),
    ]
    hits = ranked_search("save fuel", events=events, driver=8)
    assert [(h.event_id, h.offset_seconds) for h in hits] == [("one", -5), ("two", 0)]
    assert hits[0].to_dict()["timing_basis"] == "published"
    assert ranked_search("save fuel", events=events[:1], before=4) == []
    with pytest.raises(ValueError):
        ranked_search("unknown", events=[{}])
    store.review(source.transcript_id, [Caption(1, 2, "Look after the tyres")])
    assert ranked_search("fuel saving", **filters) == []
    assert ranked_search("tyre management", driver=8)[0].text == "Look after the tyres"


def test_alias_search_has_original_spans_no_recursive_rewrite(store):
    record = add(store, 7, "Le, Claire and the café")
    assert ranked_search("Leclerc") == []
    set_alias(store, "le", "other")
    set_alias(store, "le claire", "Leclerc")
    hit, = ranked_search("Leclerc")
    assert hit.text == record.text and hit.highlights == ("Le, Claire",)
    assert ranked_search("LE CLAIRE") == [hit]
    assert ranked_search("CAFE\u0301")[0].highlights == ("café",)
    assert search_transcripts("Leclerc") == []
    assert store.get(record.clip_id) == record
    assert expand_aliases("A-B, AB?", {"a": "ab", "ab": "c", "a b": "x"}) == "x, c?"


def test_rank_limit_tie_break_and_disjoint_ranges(store):
    add(store, 2, "Lift and coast")
    add(store, 1, "Lift and coast", "Thanks", "Lift and coast")
    hits = ranked_search("fuel saving")
    assert [(h.transcript.entry.driver_number, h.start) for h in hits] == [(1, 0.5), (1, 2.5), (2, 0.5)]
    assert ranked_search("fuel saving", limit=2) == hits[:2]
    assert ranked_search("tell me about the satellite uplink") == []


def test_similar_source_range_and_ambiguity(store):
    source = add(store, 1, "Lift and coast", "Double stack")
    other = add(store, 2, "Save fuel")
    add(store, 3, "Two cars pitting together")
    hit, = similar(source.clip_id, start=0, end=1.5, driver="2")
    assert hit.transcript == other
    assert similar(source.transcript_id, start=1, end=2)[0].text == "Two cars pitting together"
    assert similar(source.transcript_id, driver=1) == []
    add(store, 1, "Lift and coast", start=1, end=4)
    with pytest.raises(ValueError, match="transcript ID"):
        similar(source.clip_id)
    assert [h.transcript for h in similar(source.transcript_id, end=1)] == [other]
    for kwargs in [dict(start=1, end=1.5), dict(end=16), dict(start=True), dict(start=5, end=2)]:
        with pytest.raises(ValueError):
            similar(source.transcript_id, **kwargs)
    with pytest.raises(ValueError):
        similar("not an id")


@pytest.mark.parametrize("options", [
    dict(limit=0), dict(limit=True), dict(limit=1.2), dict(strategy=" "), dict(team=""),
    dict(driver=False), dict(year=0), dict(lap=-1), dict(reviewed_only=1), dict(query="/"),
])
def test_validation(store, options):
    with pytest.raises(ValueError):
        ranked_search(**dict({"query": "box"}, **options))


def test_local_vectors_no_answer_aliases_and_invalidation(store):
    class Local:
        dimension = 3
        key = "fake"
        calls = []

        def encode(self, texts):
            self.calls.extend(texts)
            rows = {"Leclerc": (2, 0, 0), "Ferrari": (1, 0, 0), "unknown": (0, 0, 1)}
            return [rows.get(s, (0, 1, 0)) for s in texts]

    local = Local()
    add(store, 3, "Le Claire")
    set_alias(store, "Le Claire", "Leclerc")
    assert ranked_search("Ferrari") == []
    hit, = ranked_search("Ferrari", embedder=local)
    assert hit.text == "Le Claire" and hit.backend == "hybrid"
    assert hit.reasons == ("cosine 1.000",) and hit.highlights == ()
    assert "Leclerc" in local.calls
    assert ranked_search("unknown", embedder=local) == []
    set_alias(store, "Le Claire", "Another")
    assert ranked_search("Ferrari", embedder=local) == []


def test_ranked_cli_jsonl_pick_similar_and_errors(store, capsys, tmp_path):
    source = add(store, 1, "Undercut")
    add(store, 2, "An earlier stop.")
    args = ["search", "undercut", "--semantic", "--offline", "--limit", "1", "--driver", "2",
            "--strategy", "undercut", "--library", "library"]
    main(args + ["--pick", "1", "-o", "pick.json", "--json"])
    result = json.loads(capsys.readouterr().out)
    hit, = result["hits"]
    assert result == dict(schema_version=2, kind="ranked_results", backend="rules", hits=[hit])
    assert hit["kind"] == "ranked_hit" and hit["schema_version"] == 2
    assert hit["highlights"] == ["earlier stop"]
    jsonschema.validate(result, json_schema("ranked_results"))
    jsonschema.validate(hit, json_schema("ranked_hit"))
    assert str(tmp_path) not in json.dumps(result)
    assert Project.from_file("pick.json").entries[0].trim == Segment(5.5, 6)
    main(["similar", source.clip_id, "--start", "0", "--end", "1", "--offline", "--jsonl"])
    assert json.loads(capsys.readouterr().out) == hit
    main(args)
    human = capsys.readouterr().out
    assert "An earlier stop." in human and "rules" in human and "undercut" in human
    for flags in [["--semantic", "--prefix"], ["--model-dir", "absent"], ["--limit", "2"],
                  ["--semantic", "--model-dir", "absent"], ["--semantic", "--limit", "0"]]:
        with pytest.raises(SystemExit):
            main(["search", "box", "--json", *flags])
        streams = capsys.readouterr()
        assert not streams.out and streams.err


def test_ranked_cli_preview_resolves_original_source_bounds(store, monkeypatch):
    player = Mock()
    monkeypatch.setattr("f1radio.playback.play_segment", player)
    media = Path("recording.mp3")
    media.write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 210)
    path = Path("race.json")
    path.write_text(json.dumps(dict(year=2026, race="Test", session_type="Race", clips=[
        dict(driver="AAA", driver_number=5, date=DATE, local_path=media.name,
             clip_id="f1r1_" + "a" * 64),
    ])))
    source = RadioTimeline.from_file(path)
    entry = Project().add(source, source.clips[0])
    store.save(Transcript(entry, 1, 4, (Caption(0.75, 1.25, "Lift"), Caption(1.25, 2, "and coast"))))
    main(["search", "save fuel", "--semantic", "--play", "1", "--timeline", str(path), "--tail", "2"])
    player.assert_called_once_with(str(media.resolve()), 1.75, 4)


@pytest.mark.parametrize("cues, intended", [
    (["We can’t box"], "stay_out"),
    (["We cannot box"], "stay_out"),
    (["We're not going to box"], "stay_out"),
    (["No need to box"], "stay_out"),
    (["Do not", "box", "box", "box"], "stay_out"),
    (["Box", "box", "box", "cancel that"], "cancel_stop"),
    (["Don’t", "BOX, BOX!", "box", "box", "box"], "stay_out"),
    (["Box", "box", "box", "box", "cancel the stop"], "cancel_stop"),
    (["Stay on the circuit instead of pitting"], "stay_out"),
    (["Abort our scheduled pit stop"], "cancel_stop"),
])
def test_qualified_pit_repetitions(store, cues, intended):
    add(store, 1, *cues)
    for encoder in (None, SameVectors()):
        assert ranked_search("box", embedder=encoder) == []
        query = "stay out" if intended == "stay_out" else "cancel the stop"
        assert intended in ranked_search(query, embedder=encoder)[0].concepts
    assert "pit_in" not in concepts(" ".join(cues))


def test_positive_repetition_is_local_to_adjacent_cues(store):
    record = add(store, 1, "Box", "box", "box")
    assert ranked_search("pit")[0].transcript == record
    store.review(record.transcript_id, [
        Caption(0, 1, "Don't"), Caption(1, 2, "box"), Caption(2, 3, "box"),
        Caption(7, 8, "Box"), Caption(8, 9, "box"), Caption(9, 10, "box"),
    ])
    hits = ranked_search("box")
    assert hits and all(hit.start >= 7 for hit in hits)


@pytest.mark.parametrize("query, match, decoy", [
    ("high brake temperatures", "Brakes are very hot.", "Brake temps are normal."),
    ("rubber wear", "The fronts are dead.", "Still have excellent traction."),
    ("activate DRS", "DRS will be enabled soon.", "No DRS this lap."),
    ("drag reduction system", "DRS off.", "We need to drag this stint out."),
    ("team orders", "Let your team mate through.", "The team will be ready."),
    ("power loss", "I am down on power.", "No loss of power."),
    ("engine issue", "Power cut after turn 7.", "We have full power again."),
    ("radio check", "Can you read me?", "Radio is all clear."),
    ("backup strategy", "Switch to plan B.", "We're staying with plan A."),
    ("plan B", "Switch to plan B.", "Plan C, driver confirmed."),
    ("wobble", "The steering is shaking.", "No vibrations."),
    ("vibration", "A judder under braking.", "The shake has stopped."),
    ("bouncing on the straight", "Porpoising is getting worse.", "Let him by on the straight."),
    ("porpoising", "Bottoming out under load.", "No bouncing at speed."),
    ("front wing damage", "Please inspect my nose.", "No front wing damage."),
    ("double stack", "Service both cars.", "Two cars just passed us."),
    ("stand down the pit crew", "Cancel this pit call.", "The pit crew is ready."),
    ("dry weather tyres", "Switch to slicks.", "We need full wets."),
])
def test_racing_topics_exclude_opposing_and_incidental_matches(store, query, match, decoy):
    add(store, 1, decoy)
    assert ranked_search(query) == []
    add(store, 2, match)
    hit, = ranked_search(query, embedder=SameVectors())
    assert hit.text == match


def test_related_evidence_preserves_order_and_plain_query_scores(store):
    add(store, 1, "Heavy spray and standing water.")
    add(store, 2, "No", "heavy spray.")
    add(store, 3, "Match the target delta.")
    add(store, 4, "Engine is misfiring.")
    add(store, 5, "Attack now.")
    hit, = ranked_search("rain")
    assert hit.reasons == ("related:rain<-spray", "related:rain<-standing_water")
    assert ranked_search("save fuel")[0].reasons == ("related:fuel_saving<-target_delta",)
    assert ranked_search("engine trouble")[0].text == "Engine is misfiring."
    assert ranked_search("overtake")[0].text == "Attack now."
    add(store, 6, "Understood")
    assert ranked_search("understood")[0].score == 1.5
