# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Search the local transcript library independently of the radio log."""

from __future__ import annotations

import asyncio
import math
from dataclasses import replace

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Static, TextArea

from f1radio.playback import Preview
from f1radio.projects import Project
from f1radio.search import search_transcripts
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
            if cue.start == self.hit.start:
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


class SpeechScreen(ModalScreen):
    def __init__(self):
        super().__init__()
        self.hits = []
        self.reviewed_only = False
        self.lead = self.tail = 0.0
        self.playing = None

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
        self._render_hits()
        self.phrase.focus()
        self._message("Search all local transcripts. Leave driver blank for all cars.")

    def on_resize(self, event):
        if hasattr(self, "table") and self.width != event.size.width:
            self._render_hits(self.table.cursor_row)
            self._hints(self.focused)

    def on_descendant_focus(self, event):
        if not hasattr(self, "table"):
            return
        if isinstance(event.widget, Input):
            self._stop()
        self._hints(event.widget)

    def _hints(self, widget):
        if isinstance(widget, Input):
            hint = keys(("Enter", "Search"), ("Tab", "Next"), ("Esc", "Back"))
        elif self.width < 51:
            hint = Text.assemble(
                keys(("/", "Find"), ("r", "Reviewed"), ("e", "Edit")), "\n",
                keys(("p", "Play"), ("i", "In/out"), ("a", "Add")), "\n",
                keys(("c", "Project"), ("Esc", "Back")),
            )
        else:
            hint = Text.assemble(
                keys(("/", "Find"), ("r", "Reviewed only"), ("e", "Edit"), ("Esc", "Back")), "\n",
                keys(("p", "Play/stop"), ("i", "In/out"), ("a", "Add"), ("c", "Project")),
            )
        self.query_one("#speech-keys", Static).update(hint)

    def _message(self, message="", *, error=False):
        status = self.query_one("#speech-status", Static)
        status.display = bool(message)
        status.update(label(message, ACCENT if error else MUTED) if message else "")

    def on_input_changed(self, event):
        # A pending query must never operate on the previous search's picks.
        if self.hits:
            self._stop()
            self.hits = []
            self._render_hits()
        self._message("Press Enter to search.")

    async def on_input_submitted(self, event):
        event.stop()
        await self._search()

    async def _search(self, *, saved=False):
        self._stop()
        self._message("Searching local transcripts…")
        try:
            self.store = TranscriptStore(getattr(self.app.args, "library", None))
            self.hits = await asyncio.to_thread(
                search_transcripts, self.phrase.value.strip(), store=self.store,
                driver=self.driver.value.strip() or None, reviewed_only=self.reviewed_only,
            )
        except (ValueError, OSError, RuntimeError, KeyError) as error:
            self.hits = []
            self._render_hits()
            self._message(error, error=True)
            self.phrase.focus()
            return
        self._render_hits()
        self.table.focus()
        message = "Review saved. " if saved else ""
        if not self.hits:
            message += "No matches. Press / to search again."
        self._message(message)

    def _render_hits(self, row=0):
        self.width = self.app.size.width
        scope = "Reviewed only" if self.reviewed_only else "Drafts + reviewed"
        count = len(self.hits)
        title = f"Speech · {count} hit{'s' if count != 1 else ''} · {scope}"
        self.query_one("#speech-title", Static).update(label(title, "bold " + BRIGHT))
        self.table.clear(columns=True)
        columns = [("Car", 6), ("Review", 8)]
        if self.width >= 62:
            columns.append(("Lap", 7))
        if self.width >= 88:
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
                "Caption": label(hit.text, width=columns[-1][1]),
            }
            self.table.add_row(*(cells[name] for name, _ in columns))
        if self.hits:
            self.table.move_cursor(row=row, animate=False)
        self._detail()

    def _current(self):
        row = self.table.cursor_row
        return self.hits[row] if 0 <= row < len(self.hits) else None

    def on_data_table_row_highlighted(self, event):
        if event.data_table is self.table:
            self._detail()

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
        times = f"Source {t.start + hit.start:.3f}–{t.start + hit.end:.3f} s"
        try:
            trim = hit.pick(self.lead, self.tail).trim
            times += f"   Pick {trim.start_seconds:.3f}–{trim.end_seconds:.3f} s"
        except ValueError as error:
            self._message(error, error=True)
        detail.update(Text.assemble(label(session, MUTED, self.width - 4), "\n",
                                    label(times, LOCAL), "\n", label(hit.text, BRIGHT)))

    def _padding(self, values):
        if values is not None:
            self.lead, self.tail = values
            self._detail()

    async def _reviewed(self, saved):
        if saved:
            await self._search(saved=True)

    def _stop(self):
        if self.playing:
            self.playing[1].stop()
            self.playing = None
            self._message()

    def on_unmount(self):
        if self.playing:
            self.playing[1].stop()

    def _play(self, hit, pick):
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

    async def on_key(self, event):
        key = event.key
        hit = self._current()
        if key == "escape":
            self._stop()
            self.dismiss()
        elif not self.table.has_focus:
            return
        elif key == "slash":
            self.phrase.focus()
        elif key == "r":
            self.reviewed_only = not self.reviewed_only
            await self._search()
        elif key == "c":
            self._stop()
            self.app.push_screen(ProjectScreen())
        elif hit and key == "i":
            self._stop()
            self.app.push_screen(PaddingScreen(self.lead, self.tail), self._padding)
        elif hit and key == "e":
            self._stop()
            self.app.push_screen(ReviewScreen(self.store, hit), self._reviewed)
        elif key == "p" and self.playing:
            self._stop()
        elif hit and key in ("a", "p"):
            try:
                pick = hit.pick(self.lead, self.tail)
            except ValueError as error:
                self._message(error, error=True)
            else:
                if key == "p":
                    self._play(hit, pick)
                else:
                    self.app.project.entries.append(pick)
                    self.app.project_dirty = True
                    self._message(f"Added to project ({len(self.app.project.entries)} total). Press c to save.")
        else:
            return
        event.stop()
