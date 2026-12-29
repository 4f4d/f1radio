# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Optional keyboard-driven browser for sessions, local timelines and cue sheets."""

from __future__ import annotations

import asyncio
from datetime import date

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Select, Static

from f1radio import CacheError, Clip
from f1radio._browser import SOURCES, Lookup, context, library, open_log, state, utc
from f1radio.cli import _text
from f1radio.projects import Project
from f1radio.utils import SESSION_TYPES

ACCENT = "#ff735e"
BRIGHT = "#f2f5f8"
MUTED = "#93a3b6"
LOCAL = "#75d8b3"
TYRES = {"SOFT": "#ff8077", "MEDIUM": "#f5cc72", "HARD": BRIGHT,
         "INTERMEDIATE": LOCAL, "WET": "#78bfff"}


def label(value, style="", width=None):
    """Never interpret provider text as Rich markup or terminal controls."""
    text = Text(_text(value) if value is not None and value != "" else "–", style=style)
    if width:
        text.truncate(width, overflow="ellipsis")
    return text


def keys(*pairs):
    line = Text()
    for key, action in pairs:
        line.append(key, "bold " + BRIGHT).append(f" {action}   ", MUTED)
    return line


class Dialog(ModalScreen):
    def __init__(self, title, prompt, *, mode="path", source="openf1"):
        super().__init__()
        self.title_text, self.prompt, self.mode, self.source = title, prompt, mode, source

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog", can_focus=self.mode == "help"):
            yield Static(label(self.title_text, "bold " + BRIGHT))
            yield Static(label(self.prompt, MUTED), id="prompt")
            if self.mode == "session":
                with Horizontal(id="selectors"):
                    yield Input(str(date.today().year), id="year", max_length=4, type="integer")
                    yield Select([(v, k) for k, v in SESSION_TYPES.items()], id="kind",
                                 value="R", allow_blank=False)
                    yield Select([(v, k) for k, v in SOURCES.items()], id="source",
                                 value=self.source, allow_blank=False)
                yield Input(placeholder="Grand Prix or circuit", id="race")
            elif self.mode == "path":
                yield Input(placeholder="Path to a .json file", id="path")
            elif self.mode == "help":
                yield Static(Text.assemble(
                    keys(("n", "Session"), ("o", "Open JSON"), ("b", "Library")), "\n\n",
                    keys(("↑ ↓", "Move"), ("Enter", "Inspect"), ("Esc", "Back / clear")),
                    "\n", keys(("/", "Filter"), ("Space", "Mark"), ("u", "Unmark all")),
                    "\n", keys(("p", "Play / stop"), ("d", "Download one")),
                    "\n", keys(("a", "Add to project"), ("c", "Project"), ("t", "Speech")),
                    "\n", keys(("e", "Export JSON"), ("q", "Quit")), "\n\n",
                    "Search by driver, team, lap, event, source or audio state. ",
                    "Export includes marked rows across filters, or all visible rows if none are marked.\n\n",
                    "Add appends marked timed clips in log order across filters, or the current clip ",
                    "if none are marked. Repeats are allowed. Switch sessions to keep adding. ",
                    "In the project, use o to open or s to save a new file.\n\n",
                    "Speech searches local transcripts across sessions. F2 switches between literal ",
                    "and semantic search. F3 opens uncertain drafts and F4 groups calls across cars. ",
                    "Use s for similar calls, r for reviewed hits only, e to edit captions and ",
                    "i to adjust the preview and pick.\n\n",
                    "Local and Segment use your files. Indexed means listed by a provider. ",
                    "A reference or marker alone has no audio.",
                ))
            hint = {"confirm": "y  Confirm     n  Cancel", "help": "Esc  Close"}.get(
                self.mode, "Enter  Submit     Esc  Cancel")
            yield Static(label(hint, MUTED), id="hint")

    def on_mount(self):
        if self.mode in ("session", "path"):
            self.query_one("#race" if self.mode == "session" else "#path", Input).focus()

    def on_key(self, event):
        if event.key == "escape":
            self.dismiss(None)
        elif self.mode == "confirm" and event.key in ("y", "n"):
            self.dismiss(event.key == "y")
        elif self.mode == "help" and event.character in ("?", "q"):
            self.dismiss(None)
        else:
            return
        event.stop()

    def on_input_submitted(self, event):
        if event.input.id == "year":
            self.query_one("#race", Input).focus()
            return
        if self.mode == "session":
            year = self.query_one("#year", Input).value
            if len(year) != 4 or not year.isdecimal() or not event.value.strip():
                self.query_one("#hint", Static).update("Enter a four-digit year and a race name.")
                return
            self.dismiss((int(year), event.value.strip(), self.query_one("#kind", Select).value,
                          self.query_one("#source", Select).value))
        elif event.value.strip():
            self.dismiss(event.value.strip())


class ProjectScreen(ModalScreen):
    """Edit the running order independently of the active session and marks."""

    def compose(self) -> ComposeResult:
        yield Static(id="project-title")
        yield DataTable(id="entries", cursor_type="row", cursor_foreground_priority="renderable")
        yield Static(id="project-status")
        yield Static(Text.assemble(
            (keys(("Esc", "Back")) if self.app.demo_query else
             keys(("o", "Open"), ("s", "Save as"), ("Esc", "Back"))), "\n",
            keys(("↑↓", "Select"), ("u/d", "Move"), ("x", "Remove")),
        ), id="project-keys")

    def on_mount(self):
        self.table = self.query_one(DataTable)
        self._refresh_entries()

    def on_resize(self, event):
        if hasattr(self, "table") and self._project_width != event.size.width:
            self._refresh_entries(self.table.cursor_row)

    def _refresh_entries(self, row=0, message="", *, error=False):
        project = self.app.project
        state = "  •  Unsaved" if self.app.project_dirty else ""
        count = len(project.entries)
        title = f"Project  /  {count} clip{'s' if count != 1 else ''}{state}  /  {project.title}"
        self.query_one("#project-title", Static).update(label(title, "bold " + BRIGHT))
        # Textual can retain header-only widths after loading into an
        # initially empty table. Reserve a full UTC timestamp at every size.
        self._project_width = self.app.size.width
        number_width = max(2, len(str(count)))
        space = self._project_width - number_width - 32
        session_width = min(36, max(12, space - 14))
        note_width = min(40, max(5, space - session_width))
        self.table.clear(columns=True)
        for heading, width in (("#", number_width), ("Driver", 6), ("UTC", 12),
                               ("Session", session_width), ("Note", note_width)):
            self.table.add_column(heading, width=width)
        for number, entry in enumerate(project.entries, 1):
            session = f"{entry.year} {entry.race} / {entry.session_type}"
            self.table.add_row(str(number), label(entry.driver, "bold", 6),
                               utc(entry).strftime("%H:%M:%S.%f")[:-3],
                               label(session, width=session_width), label(entry.note, width=note_width))
        if project.entries:
            self.table.move_cursor(row=row)
        else:
            message = message or "Press Esc, then a in a radio log to add timed clips."
        status = label(message, ACCENT if error else MUTED) if message else ""
        self.query_one("#project-status", Static).update(status)

    def _open_project(self, path):
        if path:
            try:
                self.app.project = Project.from_file(path)
            except (ValueError, OSError, RuntimeError) as error:
                self._refresh_entries(self.table.cursor_row, error, error=True)
            else:
                self.app.project_dirty = False
                self._refresh_entries(message=f"Opened {path}")

    def _save_project(self, path):
        if path:
            try:
                self.app.project.save(path)
            except (ValueError, OSError, RuntimeError) as error:
                self._refresh_entries(self.table.cursor_row, error, error=True)
            else:
                self.app.project_dirty = False
                self._refresh_entries(self.table.cursor_row, f"Saved {path}")

    def _choose_project(self, confirmed=True):
        if confirmed:
            self.app.push_screen(Dialog("Open project", "Read a local project JSON file offline."),
                                 self._open_project)

    def on_key(self, event):
        key = event.key
        entries = self.app.project.entries
        row = self.table.cursor_row
        if self.app.demo_query and key in ("o", "s", "p"):
            message = ("These fictional calls have no audio." if key == "p" else
                       "Temporary edits. Run f1radio demo --output DIR for a fresh example.")
            self._refresh_entries(row, message)
            event.stop()
            return
        if key == "escape":
            self.dismiss()
        elif key == "o":
            if self.app.project_dirty:
                self.app.push_screen(Dialog("Replace unsaved project?", "Opening a project discards your changes.",
                                            mode="confirm"), self._choose_project)
            else:
                self._choose_project()
        elif key == "s":
            self.app.push_screen(Dialog("Save project as", "New JSON only. No audio or local paths."),
                                 self._save_project)
        elif entries and key in ("u", "d", "x"):
            target = row + (1 if key == "d" else -1)
            if key == "x":
                entries.pop(row)
                target = min(row, len(entries) - 1)
            elif 0 <= target < len(entries):
                entries.insert(target, entries.pop(row))
            else:
                return
            self.app.project_dirty = True
            self._refresh_entries(target)
        else:
            return
        event.stop()


class RadioApp(App):
    CSS_PATH = "tui.tcss"
    ENABLE_COMMAND_PALETTE = False
    TITLE = "f1radio"

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.demo_query = getattr(args, "demo_query", None)
        self.offline = args.offline or bool(args.file)
        self.data = None
        self.catalog = []
        self.row_ids = []
        self.busy = False
        self.preview = None
        self.narrow = False
        self.inspecting = False
        self.project = Project()
        self.project_dirty = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="bar"):
            yield Static(Text.assemble(("/// ", "bold " + ACCENT), ("F1RADIO", "bold " + BRIGHT)), id="brand")
            yield Static(id="title")
            yield Static(id="mode")
        with Horizontal(id="workspace"):
            with Vertical(id="listing"):
                yield Static(id="summary")
                yield Input(placeholder="Filter driver, team, lap, event or audio status", id="search")
                yield DataTable(id="table", cursor_type="row", cursor_foreground_priority="renderable")
                yield Static(id="empty")
            with VerticalScroll(id="inspector", can_focus=True):
                yield Static(id="detail")
        yield Static(id="notice")
        yield Static(id="shortcuts")

    def on_mount(self):
        self.table = self.query_one(DataTable)
        self.search = self.query_one("#search", Input)
        self.inspector = self.query_one("#inspector", VerticalScroll)
        self.notice = self.query_one("#notice", Static)
        self.narrow = self.size.width < 99
        self.inspector.set_class(self.narrow, "expanded")
        if self.demo_query:
            # A demo never opens the user's session catalog, even briefly.
            from f1radio.transcript_tui import SpeechScreen

            screen = SpeechScreen()
            self.push_screen(screen, self.exit)
            self.call_after_refresh(self._start_demo, screen)
            return
        self._library()
        args = self.args
        if args.file:
            self._open(args.file)
        elif args.session_key or args.year:
            self._open(Lookup(args.year, args.race, args.session, args.source,
                              self.offline, args.basic, args.session_key))

    async def _start_demo(self, screen):
        with screen.phrase.prevent(Input.Changed):
            screen.phrase.value = self.demo_query
        await screen._search()
        screen._message("Fictional calls, no audio. F2 ranks by meaning. Esc exits the demo.")

    def _library(self):
        self._stop()
        self.data = None
        self.search.value = ""
        self.search.display = False
        try:
            self.catalog = library(basic=self.args.basic)
        except (OSError, ValueError, CacheError) as error:
            self.catalog = []
            self._message(error, error=True)
        else:
            self._message("")
        self._render_table()
        self._show_details(False)

    def _message(self, text, *, error=False):
        self.notice.display = bool(text)
        self.notice.update(label(text, ACCENT if error else MUTED))

    def _open(self, target):
        if target is None or self.busy:
            return
        self._stop()
        self.busy = True
        self._message("Loading session…" if isinstance(target, Lookup) else "Reading timeline…")
        self.run_worker(self._read(target))

    async def _read(self, target):
        try:
            data = await asyncio.to_thread(open_log, target)
        except Exception as error:
            self._message(error, error=True)
            return
        finally:
            self.busy = False
        self.data = data
        self.search.value = ""
        self.search.display = False
        self._message(data.warning)
        self._render_table()
        self._show_details(False)

    def _session(self, result):
        if result:
            self._open(Lookup(*result, offline=self.offline, basic=self.args.basic))

    def _show_details(self, active):
        self.inspecting = active
        self.inspector.display = active or not self.narrow
        self.query_one("#listing").display = not (active and self.narrow)
        (self.inspector if active else self.table).focus()
        self._hints()

    def on_resize(self, event):
        if hasattr(self, "table"):
            narrow = event.size.width < 99
            if self.narrow != narrow:
                self.narrow = narrow
                self.inspector.set_class(narrow, "expanded")
                self.inspector.display = self.inspecting or not narrow
                self.query_one("#listing").display = not (self.inspecting and narrow)
            self._render_table(self._index())

    def _hints(self):
        if self.search.display:
            items = [("Enter", "Apply"), ("Esc", "Clear")]
        else:
            if self.inspecting:
                items = [("Esc", "Back"), ("↑↓", "Scroll"), ("a", "Add"), ("p", "Play / stop")]
            elif self.data is None:
                items = [("n", "Session"), ("o", "Open file"), ("Enter", "Browse")]
            elif not self.data.items:
                items = [("n", "Session"), ("b", "Library")]
                if self.data.references:
                    items.insert(0, ("r", "References"))
            else:
                items = [("/", "Find"), ("Space", "Mark"), ("a", "Add"), ("p", "Play"), ("e", "Export")]
                if self.data.allow_download:
                    items.append(("d", "Get"))
                items.extend([("Enter", "Details"), ("b", "Library")])
            items.append(("t", "Speech"))
            items.append(("c", "Project*" if self.project_dirty else "Project"))
            items.extend([("?", "Help"), ("q", "Quit")])
            for hide in ("b", "Enter", "d", "e", "Space", "↑↓", "p", "q", "o", "n", "r", "/"):
                if keys(*items).cell_len <= self.size.width - 1:
                    break
                items = [pair for pair in items if pair[0] != hide]
        self.query_one("#shortcuts", Static).update(keys(*items))

    def _index(self):
        pos = self.table.cursor_row
        return self.row_ids[pos] if 0 <= pos < len(self.row_ids) else None

    def _render_table(self, keep=None):
        data = self.data
        width = self.size.width - (0 if self.narrow else 37)
        if data is None:
            title, mode = "Library", "Offline" if self.offline else "On this device"
            self.row_ids = list(range(len(self.catalog)))
            columns = [("Year", 5), ("Grand Prix", max(11, width - 47)), ("Session", 12),
                       ("Source", 11), ("Rows", 5)]
            rows = [row[:5] for row in self.catalog]
        else:
            t = data.timeline
            title = f"{t.year}  /  {t.race}  /  {t.session_type}"
            if t.session_key and self.size.width >= 105:
                title += f"   #{t.session_key}"
            mode = data.source + ("" if data.allow_download else "  ·  Offline")
            self.row_ids = data.matches(self.search.value)
            columns = [("#", 4), ("UTC", 8), ("Driver", 6)]
            if any(item.lap is not None for item in data.items):
                columns.append(("Lap", 6 if t.bookmarks else 4))
            if width >= 60:
                if any(clip.context.position for clip in t.clips):
                    columns.append(("Pos", 4))
                if any(clip.context.compound for clip in t.clips):
                    columns.append(("Tyre", 7))
            columns.append(("Audio", 9))
            spare = width - sum(size + 2 for _, size in columns) - 6
            if spare >= 11:
                columns.append(("Team / note", spare))
            rows = [self._row(i, columns) for i in self.row_ids]
        self.query_one("#title", Static).update(label(title, "bold"))
        self.query_one("#mode", Static).update(label(mode, MUTED))
        self.table.clear(columns=True)
        for name, size in columns:
            self.table.add_column(name, width=size)
        for row in rows:
            self.table.add_row(*(value if isinstance(value, Text) else label(value, width=size)
                                 for (_, size), value in zip(columns, row)))
        if keep in self.row_ids:
            self.table.move_cursor(row=self.row_ids.index(keep), animate=False)
        empty = self.query_one("#empty", Static)
        empty.display = not rows
        if not rows:
            message = "No matching rows. Press Esc to clear the filter."
            if data and not data.items:
                message = ("Coverage incomplete. Try another source." if data.warning else
                           "No entries in this timeline. Press b to browse the library.")
                if data.references:
                    message = ("Coverage incomplete." if data.warning else "No recordings listed.")
                    message += " Press r for the edited video references for this race."
            empty.update(message)
        self.table.display = bool(rows)
        self._summary()
        self._detail()
        self._hints()

    def _row(self, i, columns):
        item, status = self.data.items[i], self.data.states[i]
        ctx = item.context if isinstance(item, Clip) else None
        stamp = utc(item)
        mark = i in self.data.marked
        row = {
            "#": label(("*" if mark else "") + f"{i+1:02}", ACCENT if mark else MUTED),
            "UTC": stamp.strftime("%H:%M:%S") if stamp else "Lap only",
            "Driver": label(item.driver, "bold " + BRIGHT, 6),
            "Lap": item.reference.lap_label if item.reference and not stamp else item.lap,
            "Pos": ctx.position if ctx else None,
            "Tyre": label(ctx.compound.title(), TYRES.get(ctx.compound, ""), 7) if ctx and ctx.compound else None,
            "Audio": label(status, LOCAL if status in ("Local", "Segment") else MUTED),
            "Team / note": item.reference.note if item.reference else item.note or getattr(item, "team", ""),
        }
        return [row[name] for name, _ in columns]

    def _summary(self):
        data = self.data
        if data is None:
            text = Text.assemble(("Sessions", "bold " + BRIGHT), ("   Cached indexes and video references", MUTED))
        else:
            local = sum(data.states[i] in ("Local", "Segment") for i in self.row_ids)
            size = len(data.items)
            count = str(size) if not self.search.value else f"{len(self.row_ids)}/{size}"
            drivers = len({item.driver for item in data.items if item.driver != "TRACK"})
            counts = f"   {count} rows   "
            if drivers and not self.search.value and self.size.width >= 78:
                counts += f"{drivers} driver{'s' if drivers != 1 else ''}   "
            text = Text.assemble(("Radio log", "bold " + BRIGHT), (counts, MUTED),
                                 (f"{local} local", LOCAL if local else MUTED))
            if data.marked:
                text.append(f"   {len(data.marked)} marked", ACCENT)
            if self.search.value and not self.search.display:
                text.append("   / " + _text(self.search.value), BRIGHT)
        self.query_one("#summary", Static).update(text)

    def on_data_table_row_highlighted(self, event):
        if event.data_table is self.table:
            self._detail()

    def _detail(self):
        i = self._index()
        if self.data is None:
            text = Text.assemble(("Open a session\n\n", "bold " + BRIGHT),
                                 ("n  ", ACCENT), "Look up a Grand Prix\n",
                                 ("o  ", ACCENT), "Open a local timeline\n\n",
                                 "Browse the library with the arrow keys and Enter.\n\n",
                                 ("Cached indexes open offline. Video references contain timing notes and links only.", MUTED))
        elif i is None:
            text = Text("No row selected", style=MUTED)
        else:
            text = details(self.data, i)
        self.query_one("#detail", Static).update(text)
        self.inspector.scroll_home(animate=False)

    def on_data_table_row_selected(self, event):
        if event.data_table is not self.table:
            return
        i = self._index()
        if i is not None and not self.busy:
            if self.data is None:
                self._open(self.catalog[i][-1])
            else:
                self._show_details(True)

    def on_input_changed(self, event):
        if event.input is self.search and self.data is not None:
            self._render_table()

    def on_input_submitted(self, event):
        if event.input is self.search:
            self.search.display = False
            self._show_details(False)
            self._summary()

    def _export(self, path):
        if path:
            try:
                self.data.export(path, self.row_ids)
            except (ValueError, OSError, RuntimeError) as error:
                self._message(error, error=True)
            else:
                self._message(f"Saved {path}")

    def _add_to_project(self, current):
        chosen = sorted(self.data.marked)
        if not chosen and current is not None:
            chosen.append(current)
        clips = [self.data.items[i] for i in chosen if isinstance(self.data.items[i], Clip)]
        if not clips:
            self._message("Select a timed clip. Lap-only references cannot be added.")
            return
        self.busy = True
        self._message("Adding clips to project…")
        self.run_worker(self._append_clips(clips, len(chosen) - len(clips)))

    async def _append_clips(self, clips, skipped):
        # Fingerprinting local tracks can take time. Append only if the entire batch succeeds.
        def snapshot():
            batch = Project()
            for clip in clips:
                batch.add(self.data.timeline, clip)
            return batch.entries

        try:
            entries = await asyncio.to_thread(snapshot)
        except (ValueError, OSError, RuntimeError) as error:
            self._message(error, error=True)
            return
        finally:
            self.busy = False
        self.project.entries.extend(entries)
        self.project_dirty = True
        message = f"Added {len(entries)} to project ({len(self.project.entries)} total)."
        if skipped:
            message += f" Skipped {skipped} lap-only."
        self._message(message + " Press c to review or save.")
        self._hints()

    def _project_closed(self, _):
        self._message(self.data.warning if self.data else "")
        self._hints()

    async def action_quit(self):
        if self.project_dirty:
            self.push_screen(Dialog("Quit without saving?", "This discards unsaved project changes.",
                                    mode="confirm"), lambda yes: self.exit() if yes else None)
        else:
            self.exit()

    def _download(self, i):
        if not self.data.allow_download or self.data.states[i] != "Indexed":
            self._message("Download requires an indexed row in an online session.")
            return
        item = self.data.items[i]

        def confirm(yes):
            if yes:
                self.busy = True
                self._message(f"Downloading {item.driver}…")
                self.run_worker(self._fetch(i))

        self.push_screen(Dialog(f"Download {item.driver}  /  row {i + 1}",
                                "Save one MP3 to your cache? Only download audio you may use.",
                                mode="confirm"), confirm)

    async def _fetch(self, i):
        item = self.data.items[i]
        try:
            await asyncio.to_thread(item.download)
        except Exception as error:
            self._message(error, error=True)
        else:
            self.data.states[i] = state(item)
            self._message(f"Saved {item.driver} to cache.")
            self._render_table(i)
        finally:
            self.busy = False

    def _stop(self):
        if self.preview:
            self.preview.stop()
            self.preview = None

    def on_unmount(self):
        self._stop()

    def _play(self, i):
        from f1radio.playback import Preview

        if self.preview:
            self._stop()
            self._message(self.data.warning)
            return
        if self.data.states[i] not in ("Local", "Segment"):
            can_get = self.data.allow_download and self.data.states[i] == "Indexed"
            self._message("Press d to download this clip first." if can_get else "No local audio for this row.")
            return
        item = self.data.items[i]
        self.preview = player = Preview()
        self._message(f"Playing {item.driver}  /  row {i + 1}     p  Stop")

        async def play():
            message = self.data.warning
            try:
                await asyncio.to_thread(player.play, item)
            except Exception as error:
                message = str(error)
            if self.preview is player:
                self.preview = None
                self._message(message)
        self.run_worker(play())

    async def on_key(self, event: events.Key):
        if isinstance(self.screen, ModalScreen):
            return  # Let the dialog's controls and focus traversal handle keys.
        key = event.key
        if self.search.has_focus:
            if key in ("escape", "tab", "shift+tab"):
                event.stop()
                if key == "escape":
                    self.search.value = ""
                self.search.display = False
                self._show_details(False)
                self._summary()
            return
        if key == "q":
            await self.action_quit()
        elif self.busy:
            return
        elif event.character == "?":
            self.push_screen(Dialog("Keyboard shortcuts", "Radio browser", mode="help"))
        elif key == "n":
            message = "Cache only" if self.offline else "Metadata only. Audio downloads are separate."
            self.push_screen(Dialog("Open session", message, mode="session", source=self.args.source), self._session)
        elif key == "o":
            self.push_screen(Dialog("Open timeline", "Read a local JSON file offline."), self._open)
        elif key == "t":
            from f1radio.transcript_tui import SpeechScreen

            self._stop()
            self.push_screen(SpeechScreen(), self._project_closed)
        elif key == "c":
            self._stop()
            self.push_screen(ProjectScreen(), self._project_closed)
        elif self.data is not None:
            self._log_key(key)

    def _log_key(self, key):
        i = self._index()
        if key == "r" and self.data.references:
            self._open(self.data.references)
        elif key == "b":
            self._library()
        elif key == "escape":
            if self.inspecting:
                self._show_details(False)
            elif self.search.value:
                self.search.value = ""
            elif self.preview:
                self._stop()
                self._message(self.data.warning)
            else:
                self._library()
        elif key == "slash":
            self._show_details(False)
            self.search.display = True
            self.search.focus()
            self._hints()
        elif key == "e" and (self.data.marked or self.row_ids):
            count = len(self.data.marked or self.row_ids)
            scope = "marked" if self.data.marked else "visible"
            self.push_screen(Dialog(f"Export {count} {scope} rows",
                                    "New JSON only. Keeps notes and links, omits audio and file paths."), self._export)
        elif key == "u":
            self.data.marked.clear()
            self._render_table(i)
        elif key == "a":
            self._add_to_project(i)
        elif key == "p" and (i is not None or self.preview):
            self._play(i)
        elif i is not None:
            if key == "space":
                self.data.marked.symmetric_difference_update({i})
                self._render_table(i)
            elif key == "d":
                self._download(i)
            elif key in ("j", "k"):
                self.table.move_cursor(row=max(0, self.table.cursor_row + (1 if key == "j" else -1)),
                                       animate=False)


def details(data, i):
    item = data.items[i]
    stamp = utc(item)
    text = Text()

    def field(name, value):
        if value is not None and value != "":
            text.append(f"{name:<11}", MUTED).append_text(label(value)).append("\n")

    def section(title):
        text.append("\n" + title + "\n", "bold " + BRIGHT)

    text.append_text(label(item.driver, "bold " + ACCENT))
    if isinstance(item, Clip):
        if item.driver_number:
            text.append(f"   #{item.driver_number}", MUTED)
        if item.driver_name and item.driver_name != item.driver:
            text.append("\n").append_text(label(item.driver_name, "bold " + BRIGHT))
        if item.team:
            text.append("\n").append_text(label(item.team, MUTED))
    text.append("\n")
    section("Recording")
    field("Audio", data.states[i])
    if stamp:
        field("UTC", stamp.strftime("%H:%M:%S.%f")[:-3])
        field("Date", stamp.date())
        field("Timing", item.timing_basis)
        if data.timeline.clock:
            clock = data.timeline.clock
            field("Replay", f"{clock.elapsed(stamp):+.3f} s ({clock.phase(stamp)})")
        field("Source", " + ".join(SOURCES.get(s, s.title()) for s in item.sources))
        if item.segment:
            field("Segment", f"{item.segment.start_seconds:g}–{item.segment.end_seconds:g} s")
        ctx = item.context
        if any((item.lap is not None, ctx.position, ctx.compound, ctx.gap_to_leader, ctx.last_lap_time)):
            section("Race context")
            field("Lap", item.lap)
            field("Position", ctx.position)
            field("Leader", ctx.gap_to_leader)
            field("Ahead", ctx.interval_ahead)
            field("Tyre", ctx.compound)
            field("Tyre age", ctx.tyre_age)
            field("Last lap", ctx.last_lap_time)
            field("Best lap", ctx.best_lap_time)
    else:
        field("Timing", "Lap only")
        field("Lap", item.reference.lap_label if item.reference else item.lap)
    if item.reference:
        section("Video reference")
        text.append_text(label(item.reference.note)).append("\n\n").append(item.reference.link, MUTED)
    elif item.note:
        section("Note")
        text.append_text(label(item.note))
    if context(item):
        section("Track activity")
        for note in context(item):
            text.append_text(label(note)).append("\n")
    if stamp:
        section("Clip ID")
        text.append_text(label(item.clip_id, MUTED))
    return text
