# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Search the local transcript library independently of the radio log."""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import replace
from difflib import SequenceMatcher

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Static, TextArea

from f1radio.playback import Preview
from f1radio.projects import Project
from f1radio.search import SearchHit, _record_filter, search_transcripts
from f1radio.transcripts import TranscriptStore
from f1radio.tui import ACCENT, BRIGHT, LOCAL, MUTED, ProjectScreen, keys, label


class PaddingScreen(ModalScreen):
    def __init__(self, lead, tail):
        super().__init__()
        self.lead, self.tail = lead, tail

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog", can_focus=False):
            yield Static(label("Preview and pick", "bold " + BRIGHT))
            yield Static("Lead-in (seconds before match)")
            yield Input(str(self.lead), id="lead")
            yield Static("Tail (seconds after match)")
            yield Input(str(self.tail), id="tail")
            yield Static(label("Limited to transcribed audio.", MUTED), id="padding-status")
            yield Static(keys(("Tab", "Next"), ("Enter", "Apply"), ("Esc", "Cancel")))

    def on_key(self, event):
        if event.key == "escape":
            event.stop()
            self.dismiss(None)

    def on_input_submitted(self, event):
        event.stop()
        try:
            values = tuple(float(field.value) for field in self.query(Input))
            if not all(math.isfinite(v) and v >= 0 for v in values):
                raise ValueError
        except ValueError:
            self.query_one("#padding-status", Static).update("Enter finite, nonnegative seconds.")
        else:
            self.dismiss(values)


class ReviewScreen(ModalScreen):
    """Review the entire transcript, retaining the original cue boundaries."""

    def __init__(self, store, hit):
        super().__init__()
        self.store, self.hit = store, hit

    def compose(self) -> ComposeResult:
        t = self.hit.transcript
        yield Static(label(f"Review  /  {t.entry.driver}  /  {t.model}  /  {t.language}",
                           "bold " + BRIGHT), id="review-title")
        with VerticalScroll(id="captions", can_focus=False):
            for i, cue in enumerate(t.cues):
                span = f"{t.start + cue.start:.3f}–{t.start + cue.end:.3f} s"
                yield Static(label(f"{i + 1}   /   {span}", MUTED))
                yield TextArea(cue.text, id=f"caption-{i}", highlight_cursor_line=False)
        yield Static(label("Source times fixed. Saving marks all captions reviewed.", MUTED),
                     id="review-status")
        yield Static(keys(("Tab", "Next"), ("Ctrl+S", "Save review"), ("Esc", "Cancel")), id="review-keys")

    def on_mount(self):
        for i, cue in enumerate(self.hit.transcript.cues):
            if cue.start <= self.hit.start < cue.end:
                self.query_one(f"#caption-{i}", TextArea).focus()
                break

    def on_key(self, event):
        if event.key == "escape":
            self.dismiss(False)
        elif event.key == "ctrl+s":
            t = self.hit.transcript
            try:
                cues = [cue if field.text == cue.text else replace(cue, text=field.text, words=())
                        for cue, field in zip(t.cues, self.query(TextArea))]
                if self.store.get(t.transcript_id) != t:
                    raise ValueError("Transcript changed. Cancel and search again.")
                self.store.review(t.transcript_id, cues)
            except KeyError:
                self.query_one("#review-status", Static).update("Transcript unavailable. Cancel and search again.")
            except (ValueError, OSError, RuntimeError) as error:
                self.query_one("#review-status", Static).update(label(error, ACCENT))
            else:
                self.dismiss(True)
        else:
            return
        event.stop()


class PreviewScreen(ModalScreen):
    """Resolve only the selected trim and stop it when leaving the view."""

    def __init__(self):
        super().__init__()
        self.playing = None

    def _message(self, message="", *, error=False):
        status = self.query_one("#speech-status", Static)
        status.display = bool(message)
        status.update(label(message, ACCENT if error else MUTED) if message else "")

    def _stop(self):
        if self.playing:
            self.playing[1].stop()
            self.playing = None
            self._message()

    def on_unmount(self):
        if self.playing:
            self.playing[1].stop()

    def _play(self, hit, pick):
        if self.app.demo_query:
            self._message("These fictional calls have no audio.")
            return
        timelines = [self.app.data.timeline] if self.app.data else []
        player = Preview()
        self.playing = (hit, player)
        self._message("Checking local audio…   p  Stop")

        async def play():
            message = ""
            try:
                result, = await asyncio.to_thread(Project(entries=[pick]).resolve, timelines)
                if not self.playing or self.playing[1] is not player:
                    return
                source = result.source
                if source is None:
                    raise ValueError(f"Local audio unavailable ({result.status}). Open the matching timeline.")
                self._message("Playing selection…   p  Stop")
                await asyncio.to_thread(player.play, source)
            except Exception as error:
                message = str(error)
            if self.playing and self.playing[1] is player:
                self.playing = None
                self._message(message, error=bool(message))

        self.run_worker(play())


def _comparison(active, candidate):
    """Highlight changed words on both sides, keeping the complete texts."""
    left, right = label(active.text or "(no speech)"), label(candidate.text or "(no speech)")
    a, b = left.plain.split(), right.plain.split()
    # Bound diff work on unusually long imported captions.
    if a != b and len(a) * len(b) <= 1_000_000:
        left_words = list(re.finditer(r"\S+", left.plain))
        right_words = list(re.finditer(r"\S+", right.plain))
        for tag, i, j, k, n in SequenceMatcher(None, a, b).get_opcodes():
            if tag == "equal":
                continue
            for text, spans, start, stop, color in ((left, left_words, i, j, ACCENT),
                                                     (right, right_words, k, n, LOCAL)):
                if start < stop:
                    text.stylize("bold " + color, spans[start].start(), spans[stop - 1].end())
    return left, right


class CompareScreen(PreviewScreen):
    def __init__(self, store, item, pick):
        super().__init__()
        self.store, self.item, self.pick = store, item, pick
        self.choices = (item.transcript, *item.alternatives)
        self.position = 0

    def compose(self) -> ComposeResult:
        yield Static(id="review-title")
        with VerticalScroll(id="captions", can_focus=True):
            yield Static(id="comparison")
        yield Static(id="speech-status")
        yield Static(keys(("← →", "Choose"), ("p", "Play/stop"),
                          ("Ctrl+S", "Accept all cues"), ("Esc", "Cancel")), id="review-keys")

    def on_mount(self):
        self._choose(0)

    def _choose(self, delta):
        self.position = (self.position + delta) % len(self.choices)
        active, selected = self.item.transcript, self.choices[self.position]
        title = f"{active.entry.driver}  /  Compare  /  {self.position + 1} of {len(self.choices)}"
        self.query_one("#review-title", Static).update(label(title, "bold " + BRIGHT))
        left, right = _comparison(active, selected)
        trim = self.pick.trim
        preview = f"Preview {trim.start_seconds:.3f}–{trim.end_seconds:.3f} s"
        body = Text.assemble(label(preview, LOCAL), "\n", label(", ".join(self.item.reasons), MUTED),
                             "\n\n", label(f"Active   {active.model} · {active.transcript_id[-8:]}",
                                           "bold " + BRIGHT), "\n", left)
        if self.position:
            body.append_text(Text.assemble("\n\n", label(
                f"Selected   {selected.model} · {selected.transcript_id[-8:]}", "bold " + LOCAL),
                "\n", right))
        chosen = "selected" if self.position else "active"
        body.append(f"\n\nCtrl+S saves the {chosen} version as the full review.", MUTED)
        self.query_one("#comparison", Static).update(body)
        self.query_one(VerticalScroll).scroll_home(animate=False)

    def on_key(self, event):
        if event.key == "escape":
            self._stop()
            self.dismiss(False)
        elif event.key in ("left", "right"):
            self._choose(1 if event.key == "right" else -1)
        elif event.key == "p":
            if self.playing:
                self._stop()
            else:
                self._play(self.item, self.pick)
        elif event.key == "ctrl+s":
            self._stop()
            try:
                self.item.accept(self.store, self.choices[self.position])
            except (KeyError, ValueError, RuntimeError, OSError) as error:
                self._message(error, error=True)
            else:
                self.dismiss(True)
        else:
            return
        event.stop()


class SpeechScreen(PreviewScreen):
    def __init__(self):
        super().__init__()
        self.hits = []
        self.context = {}
        self.reviewed_only = False
        self.lead = self.tail = 0.0
        self.review_padding = (0.75, 0.75)
        self.mode = "Literal"
        self.view = self.mode
        self.seed = None
        self.embedder = None

    def compose(self) -> ComposeResult:
        yield Static(id="speech-title")
        with Horizontal(id="speech-filters"):
            yield Input(placeholder="Search spoken words", id="phrase")
            yield Input(placeholder="Driver", id="speech-driver")
        yield DataTable(id="hits", cursor_type="row", cursor_foreground_priority="renderable")
        yield Static(id="speech-detail")
        yield Static(id="speech-status")
        yield Static(id="speech-keys")

    def on_mount(self):
        self.table = self.query_one(DataTable)
        self.phrase = self.query_one("#phrase", Input)
        self.driver = self.query_one("#speech-driver", Input)
        self.store = TranscriptStore(getattr(self.app.args, "library", None))
        self.model_dir = getattr(self.app.args, "model_dir", None)
        self.timeline = self.app.data.timeline if self.app.data else None
        self._render_hits()
        self.phrase.focus()
        self._message("Search local transcripts. Leave driver blank for all cars.")

    def on_resize(self, event):
        if hasattr(self, "table") and (self.width, self.height) != (event.size.width, event.size.height):
            self._render_hits(self.table.cursor_row)
            self._hints(self.focused)

    def on_descendant_focus(self, event):
        if not hasattr(self, "table"):
            return
        if isinstance(event.widget, Input):
            self._stop()
        self._hints(event.widget)

    def _hints(self, widget):
        toggle = "Semantic" if self.mode == "Literal" else "Literal"
        if isinstance(widget, Input):
            actions = [("Enter", "Search"), ("Tab", "Next"), ("Esc", "Back")]
        else:
            actions = [("/", "Find"), ("p", "Play"), ("i", "In/out"), ("e", "Edit")]
            if self.view == "Review":
                actions.append(("v", "Compare"))
            else:
                actions.extend([("s", "Similar"), ("r", "Reviewed")])
            if self.view == "Conversations":
                actions.append(("A", "Add group"))
            actions.extend([("a", "Add"), ("c", "Project"), ("Esc", "Back")])
        actions.extend([("F2", toggle), ("F3", "Review"), ("F4", "Groups" if self.width < 70 else "Conversations")])
        hint = Text()
        used = 0
        for pair in actions:
            key = keys(pair)
            if used and used + key.cell_len > self.width - 2:
                hint.append("\n")
                used = 0
            hint.append_text(key)
            used += key.cell_len
        self.query_one("#speech-keys", Static).update(hint)

    def on_input_changed(self, event):
        # A pending query must never operate on the previous search's picks.
        if self.hits:
            self._stop()
            self.hits = []
            self.context = {}
            self._render_hits()
        self._message("Press Enter to search.")

    async def on_input_submitted(self, event):
        event.stop()
        await self._search()

    def _lookup(self, phrase, driver):
        options = dict(store=self.store, driver=driver, reviewed_only=self.reviewed_only)
        if self.view == "Literal":
            return search_transcripts(phrase, **options), {}
        if self.view in ("Semantic", "Similar"):
            from f1radio.ranked import ranked_search, similar

            if self.model_dir is not None and self.embedder is None:
                from f1radio.embeddings import MiniLM

                self.embedder = MiniLM(self.model_dir)
            if self.view == "Semantic":
                return ranked_search(phrase, embedder=self.embedder, **options), {}
            return similar(self.seed.transcript.transcript_id, start=self.seed.start, end=self.seed.end,
                           embedder=self.embedder, **options), {}

        hits, context = [], {}
        if self.view == "Review":
            from f1radio.quality import review_queue

            selected = _record_filter(driver=driver)
            for item in review_queue(self.store):
                t = item.transcript
                if not selected(t):
                    continue
                context[t.transcript_id] = item
                hits.append(SearchHit(t, item.start, item.end, item.focus or "(no speech)"))
        else:
            from f1radio.conversations import radio_conversations

            for number, group in enumerate(radio_conversations(timeline=self.timeline, **options), 1):
                for call in group.calls:
                    t = call.transcript
                    context[t.transcript_id] = (number, group, call.context)
                    hits.append(SearchHit(t, 0, t.duration, t.text))
        return hits, context

    async def _search(self, *, saved=False):
        self._stop()
        self._message("Searching local transcripts…")
        try:
            self.hits, self.context = await asyncio.to_thread(
                self._lookup, self.phrase.value.strip(), self.driver.value.strip() or None,
            )
        except (ValueError, OSError, RuntimeError, KeyError, ImportError) as error:
            self.hits, self.context = [], {}
            self._render_hits()
            self._message(error, error=True)
            (self.phrase if self.view == self.mode else self.table).focus()
            self._hints(self.focused)
            return
        self._render_hits()
        self.table.focus()
        self._hints(self.table)
        message = "Review saved. " if saved else ""
        if not self.hits:
            message += "No matches. Press / to search again."
        self._message(message)

    def _render_hits(self, row=0):
        self.width, self.height = self.app.size
        self.set_class(self.height < 18, "short")
        scope = "Reviewed only" if self.reviewed_only else "Drafts + reviewed"
        if self.width < 52:
            scope = "Reviewed" if self.reviewed_only else "All"
        name = self.view
        if self.view in ("Semantic", "Similar"):
            if self.model_dir is None:
                name += " · Rules"
            elif self.embedder is not None:
                name += " · Hybrid"
        if self.view == "Review":
            scope = "Uncertain drafts"
        if self.view != self.mode and self.driver.value.strip():
            scope = f"{self.driver.value.strip()} · {scope}"
        if self.width >= 64:
            name = f"Speech  /  {name}"
        count = len(self.hits)
        title = Text.assemble(label(name, "bold " + BRIGHT), label(f"   {count}   ", "bold " + LOCAL),
                              label(scope, MUTED))
        self.query_one("#speech-title", Static).update(title)
        self.query_one("#speech-filters").display = self.view == self.mode
        self.phrase.placeholder = "Search spoken words" if self.mode == "Literal" else "Search by meaning"
        self.table.clear(columns=True)
        columns = []
        if self.view == "Conversations":
            columns.append(("Group", 5))
        elif self.view in ("Semantic", "Similar"):
            columns.append(("Score", 6))
        columns.append(("Car", 6))
        if self.view == "Review":
            columns.append(("Risk", 14 if self.width >= 60 else 9))
        elif self.width >= 48 or self.view == "Literal":
            columns.append(("Review", 8))
        if self.width >= 72:
            columns.append(("Lap", 7))
        if self.width >= 100:
            columns.append(("Session", 26))
        remaining = self.width - sum(size + 2 for _, size in columns) - 5
        columns.append(("Caption", max(8, remaining)))
        for name, size in columns:
            self.table.add_column(name, width=size)
        for hit in self.hits:
            t = hit.transcript
            entry = t.entry
            cells = {
                "Car": label(entry.driver, "bold", 6),
                "Review": label("Reviewed", LOCAL) if t.reviewed else label("Draft", MUTED),
                "Lap": label(t.lap if t.lap is not None else "unknown"),
                "Session": label(f"{entry.year} {entry.race} / {entry.session_type}", width=26),
                "Caption": self._quote(hit, columns[-1][1]),
            }
            if self.view == "Review":
                cells["Risk"] = label(", ".join(self.context[t.transcript_id].reasons), ACCENT, columns[1][1])
            elif self.view == "Conversations":
                cells["Group"] = label(self.context[t.transcript_id][0], LOCAL)
            elif self.view in ("Semantic", "Similar"):
                cells["Score"] = label(f"{hit.score:.3f}", LOCAL, 6)
            self.table.add_row(*(cells[name] for name, _ in columns))
        if self.hits:
            self.table.move_cursor(row=row, animate=False)
        self._detail()

    @staticmethod
    def _quote(hit, width=None):
        quote = label(hit.text, BRIGHT, width)
        if getattr(hit, "highlights", ()):
            quote.highlight_words(hit.highlights, style="bold " + LOCAL, case_sensitive=False)
        return quote

    def _current(self):
        row = self.table.cursor_row
        return self.hits[row] if 0 <= row < len(self.hits) else None

    def on_data_table_row_highlighted(self, event):
        if event.data_table is self.table:
            self._detail()

    def _padding_values(self):
        return self.review_padding if self.view == "Review" else (self.lead, self.tail)

    def _detail(self):
        detail = self.query_one("#speech-detail", Static)
        hit = self._current()
        if not hit:
            detail.update("")
            return
        if self.playing and self.playing[0] is not hit:
            self._stop()
        t = hit.transcript
        entry = t.entry
        lap = t.lap if t.lap is not None else "unknown"
        session = f"Lap {lap}  ·  {entry.year} {entry.race} / {entry.session_type}"
        marker = f"{hit.marker_utc:%H:%M:%S} UTC · {entry.timing_basis}"
        source = f"{t.start + hit.start:.3f}–{t.start + hit.end:.3f} s"
        times = f"Source {source}"
        try:
            trim = hit.pick(*self._padding_values()).trim
            if self.width < 50 and self._padding_values() == (0, 0):
                times = f"Source / pick {source}"
            else:
                times += f"   Pick {trim.start_seconds:.3f}–{trim.end_seconds:.3f} s"
        except ValueError as error:
            self._message(error, error=True)
        info = ""
        if self.view == "Review":
            item = self.context[t.transcript_id]
            count = len(item.alternatives)
            info = f"{count} alternative{'s' if count != 1 else ''} · " + ", ".join(item.reasons)
        elif self.view == "Conversations":
            number, group, context = self.context[t.transcript_id]
            cars = " → ".join(r.entry.driver for r in group.transcripts)
            info = " · ".join(filter(None, (f"Group {number}", cars, ", ".join(group.concepts))))
            if context:
                nearby = [context.compound, context.gap_to_leader, *context.pit_stops, *context.events]
                if any(nearby):
                    marker += " · " + " · ".join(filter(None, nearby))
        elif self.view in ("Semantic", "Similar"):
            info = "Match · " + " · ".join(dict.fromkeys((*hit.reasons, *hit.concepts)))
        result = Text.assemble(label(session, MUTED, self.width - 4), "\n",
                               label(marker, MUTED, self.width - 4), "\n", label(times, LOCAL), "\n")
        if info:
            result.append_text(label(info.replace("_", " "), ACCENT, self.width - 4)).append("\n")
        detail.update(result.append_text(self._quote(hit)))

    def _padding(self, values):
        if values is not None:
            if self.view == "Review":
                self.review_padding = values
            else:
                self.lead, self.tail = values
            self._detail()

    async def _reviewed(self, saved):
        if saved:
            await self._search(saved=True)

    def _find(self):
        if self.view != self.mode:
            self._stop()
            self.hits, self.context = [], {}
            self.view = self.mode
            self._render_hits()
            self._message("Press Enter to search.")
        self.phrase.focus()

    def _append(self, entries):
        self.app.project.entries.extend(entries)
        self.app.project_dirty = True
        action = "view the temporary project" if self.app.demo_query else "save"
        self._message(f"Added to project ({len(self.app.project.entries)} total). Press c to {action}.")

    async def on_key(self, event):
        key = event.key
        hit = self._current()
        if key == "escape":
            self._stop()
            self.dismiss()
        elif key == "f2":
            self.mode = "Semantic" if self.mode == "Literal" else "Literal"
            if self.table.has_focus and self.phrase.value.strip():
                self.view = self.mode
                await self._search()
            else:
                self._find()
        elif key in ("f3", "f4"):
            self.view = "Review" if key == "f3" else "Conversations"
            await self._search()
        elif not self.table.has_focus:
            return
        elif key == "slash":
            self._find()
        elif hit and key == "s" and self.view != "Review":
            self.seed, self.view = hit, "Similar"
            await self._search()
        elif key == "r" and self.view != "Review":
            self.reviewed_only = not self.reviewed_only
            await self._search()
        elif key == "c":
            self._stop()
            self.app.push_screen(ProjectScreen())
        elif hit and key == "i":
            self._stop()
            self.app.push_screen(PaddingScreen(*self._padding_values()), self._padding)
        elif hit and key == "e":
            self._stop()
            if hit.transcript.cues:
                self.app.push_screen(ReviewScreen(self.store, hit), self._reviewed)
            else:
                self._message("No captions to edit. Use the review queue to compare versions.")
        elif hit and key == "v" and self.view == "Review":
            self._stop()
            item = self.context[hit.transcript.transcript_id]
            self.app.push_screen(CompareScreen(self.store, item, hit.pick(*self.review_padding)), self._reviewed)
        elif hit and event.character == "A" and self.view == "Conversations":
            _, group, _ = self.context[hit.transcript.transcript_id]
            self._append(group.project().entries)
        elif key == "p" and self.playing:
            self._stop()
        elif hit and key in ("a", "p"):
            try:
                pick = hit.pick(*self._padding_values())
            except ValueError as error:
                self._message(error, error=True)
            else:
                if key == "p":
                    self._play(hit, pick)
                else:
                    self._append([pick])
        else:
            return
        event.stop()
