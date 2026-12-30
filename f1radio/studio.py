# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Loopback-only server for the local Radio Studio and Race Replay."""

from __future__ import annotations

import json
import mimetypes
import re
import secrets
import sys
import warnings
import webbrowser
from datetime import timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from f1radio.audio import inspect_recording, valid_audio


_ASSETS = {
    "studio.html", "replay.html", "studio.css", "replay.css", "style.css",
    "app.css", "theme.js", "app.js", "session.js", "studio.js",
    "replay.js", "assets/font.css", "assets/mark.svg", "data/coverage.json",
}
_TOKEN = re.compile(r"/s/([0-9a-f]{32})/(.*)\Z")
_MEDIA = re.compile(r"media/([0-9]{1,8})\.mp3\Z")
_MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".woff2": "font/woff2", ".mp3": "audio/mpeg"}


def _read_cache_timeline(args):
    """Reuse import-cache validation without copying recordings or writing a timeline."""
    from types import SimpleNamespace
    from f1radio.cli import _offset
    from f1radio.clock import ReplayClock
    from f1radio.local_cache import _session
    from f1radio.replay import RadioTimeline, _read_json, _timestamp

    supplied = Path(args.cache).expanduser()
    if supplied.is_symlink():
        raise ValueError("--cache must name a local folder or index, not a symbolic link.")
    supplied = supplied.resolve(strict=True)
    index = supplied / "radio_index.json" if supplied.is_dir() else supplied
    if index.is_symlink() or not index.is_file() or index.name != "radio_index.json":
        raise ValueError("--cache must point to one Race Replay radio_index.json or its folder.")
    options = SimpleNamespace(command="import-cache", metadata=args.metadata, f1archive=args.f1archive)
    clock = None
    if args.origin:
        clock = ReplayClock(_timestamp(args.origin), _timestamp(args.end) if args.end else None)
    offset = _offset(args.utc_offset) if args.utc_offset is not None else None
    report, manifest = _session(index.parent, _read_json(index), options, clock, offset,
                                indexed_only=True)
    if not report["counts"]["ready"]:
        raise ValueError("No playable timed clips. Supply --metadata, --f1archive or --utc-offset.")
    return RadioTimeline._from_data(manifest, index.parent)


def _web_root() -> Path:
    """Use packaged web files, with a checkout-site fallback for development."""
    package = Path(__file__).resolve().parent
    for candidate in (package / "web", package.parent / "site"):
        if (candidate / "studio.html").is_file() and not candidate.is_symlink():
            return candidate
    raise RuntimeError("Studio web files are missing from this installation.")


def _iso_utc(value: str) -> str:
    from f1radio.utils import _parse_iso_datetime
    parsed = _parse_iso_datetime(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _audio_path(path: Path, roots) -> Path:
    from f1radio.cache import get_cache_dir
    raw = Path(path)
    if raw.is_symlink():
        raise ValueError("Symbolic links are not served by the local browser.")
    candidate = path.resolve(strict=True)
    if candidate.suffix.lower() != ".mp3" or not candidate.is_file() or candidate.is_symlink():
        raise ValueError("Audio source is not a safe local MP3.")
    trusted_roots = [Path(root).resolve() for root in roots]
    trusted_roots.append(get_cache_dir().resolve())
    if not any(root == candidate.parent or root in candidate.parents for root in trusted_roots):
        raise ValueError("Only a recording in the selected timeline or f1radio cache can be served.")
    if not valid_audio(str(candidate)):
        raise ValueError("Audio source failed f1radio's MP3 validation.")
    return candidate


def _context_value(context, name):
    if context is None:
        return None
    return getattr(context, name, None)


def _session_data(args):
    """Load only a CLI-selected race or file and keep media behind capabilities."""
    clips = []
    media = []
    trusted_roots = []
    meta = {"year": None, "race": "Local recordings", "session_type": "Race",
            "replay_origin": None, "clips": clips, "server": True}
    timeline_file = getattr(args, "file", None)
    if getattr(args, "cache", None):
        session = _read_cache_timeline(args)
        cache_root = Path(args.cache).expanduser().resolve()
        trusted_roots.append(cache_root if cache_root.is_dir() else cache_root.parent)
        meta.update(year=session.year, race=session.race, session_type=session.session_type,
                    replay_origin=session.clock.origin.isoformat() if session.clock else None)
        source_clips = session.clips
    elif timeline_file:
        from f1radio.replay import RadioTimeline
        session = RadioTimeline.from_file(timeline_file)
        trusted_roots.append(Path(timeline_file).expanduser().resolve().parent)
        meta.update(year=session.year, race=session.race, session_type=session.session_type,
                    replay_origin=session.clock.origin.isoformat() if session.clock else None)
        source_clips = session.clips
    elif getattr(args, "year", None) is not None and getattr(args, "race", None):
        if args.offline and args.download_audio:
            raise ValueError("--offline cannot be combined with --download-audio.")
        import f1radio
        loaded = f1radio.load(args.year, args.race, args.session,
                              audio=args.download_audio and not args.driver,
                              enrich=True, offline=args.offline, source=args.source, verbose=False)
        if args.driver and args.download_audio:
            from f1radio.exceptions import F1RadioError
            for clip in loaded.clips:
                if clip.driver.upper() == args.driver.upper() and not clip.audio_available:
                    try:
                        clip.download()
                    except F1RadioError:
                        warnings.warn("Audio unavailable. Stopped downloads and kept the session metadata.",
                                      stacklevel=2)
                        break
        meta.update(year=loaded.year, race=loaded.race, session_type=loaded.session_type)
        source_clips = loaded.clips
    else:
        if getattr(args, "driver", None):
            raise ValueError("--driver needs --file, --cache or a race selection.")
        if getattr(args, "download_audio", False):
            raise ValueError("--download-audio requires --year and --race.")
        source_clips = ()

    transcripts = {}
    if source_clips:
        try:
            from f1radio.transcripts import TranscriptStore
            store = TranscriptStore()
            records = store.all()
        except (OSError, ValueError):
            records = []
        for record in records:
            transcripts.setdefault((record.clip_id, record.entry.sha256), []).append(record)

    driver = getattr(args, "driver", None)
    for clip in source_clips:
        if driver and clip.driver.upper() != driver.upper():
            continue
        playable = clip.playback_source() if hasattr(clip, "playback_source") else None
        segment = getattr(clip, "segment", None)
        # Serving a segment's full parent recording would disclose other audio.
        path = playable.path if playable and not segment else None
        url = None
        if path:
            candidate = _audio_path(Path(path), trusted_roots)
            media.append(candidate)
            url = "media/{}.mp3".format(len(media) - 1)
        context = getattr(clip, "context", None)
        digest, frame_duration = inspect_recording(path) if path else ("", None)
        duration = (max(0, segment.end_seconds - segment.start_seconds) if segment
                    else frame_duration or getattr(clip, "duration_seconds", 0) or 0)
        entry = {
            "driver": clip.driver,
            "driver_number": getattr(clip, "driver_number", None),
            "clip_id": getattr(clip, "clip_id", "") or "",
            "date": _iso_utc(clip.date),
            "local_path": url,
            "src": url,
            "sha256": digest,
            "duration_seconds": duration,
            "time": getattr(clip, "time", ""),
            "timing": getattr(clip, "timing_basis", None),
            "lap": getattr(clip, "lap", None) or _context_value(context, "lap_number"),
            "position": _context_value(context, "position"),
            "lap_number": _context_value(context, "lap_number"),
            "compound": _context_value(context, "compound"),
            "gap": _context_value(context, "gap_to_leader"),
            "events": [item for name in ("events", "pit_stops", "overtakes")
                       for item in (_context_value(context, name) or [])],
            "pit_stops": list(_context_value(context, "pit_stops") or []),
            "overtakes": list(_context_value(context, "overtakes") or []),
            "text": getattr(clip, "note", None) or "",
        }
        # A clip ID alone cannot establish which edition was transcribed.
        candidates = transcripts.get((entry["clip_id"], digest), [])
        transcript = None
        if candidates and not segment:
            try:
                transcript = store.for_entry(candidates[0].entry, records=candidates)
            except ValueError:
                warnings.warn("Multiple matching transcripts. Review the editions before editing.",
                              stacklevel=2)
        if transcript:
            entry["reviewed"] = transcript.reviewed
            entry["text"] = " ".join(caption.text for caption in transcript.cues)
            entry["captions"] = [caption.to_dict() for caption in transcript.cues]
        if segment:
            entry["segment"] = {"start": segment.start_seconds, "end": segment.end_seconds}
        clips.append(entry)
        if len(clips) > 180:
            raise ValueError("Studio supports 180 calls at a time. Select a driver with --driver.")
    if driver and not clips:
        raise ValueError("No calls for that driver in this session.")
    if getattr(args, "year", None) is not None:
        meta["year"] = args.year
    return meta, media


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, handler, web_root, token, session, media):
        self.web_root = web_root
        self.token = token
        self.session = session
        self.media = media
        super().__init__(address, handler)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "f1radio Studio"
    sys_version = ""

    def log_message(self, format, *args):
        # Avoid recording the capability, request paths, and query strings.
        if format.startswith('"') and len(args) >= 2:
            sys.stderr.write("f1radio studio: HTTP {}\n".format(args[1]))

    def _headers(self, status, mime, length, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' blob:; "
            "font-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()

    def _valid_origin(self):
        host = self.headers.get("Host", "")
        expected = "{}:{}".format(*self.server.server_address)
        if host not in (expected, "localhost:" + str(self.server.server_port)):
            return False
        origin = self.headers.get("Origin")
        return not origin or origin in ("http://" + expected,
                                        "http://localhost:" + str(self.server.server_port))

    def do_GET(self):
        match = _TOKEN.fullmatch(unquote(urlsplit(self.path).path))
        if not match or not secrets.compare_digest(match.group(1), self.server.token):
            self._headers(404, "text/plain; charset=utf-8", 0)
            return
        if not self._valid_origin():
            self._headers(403, "text/plain; charset=utf-8", 0)
            return
        path = match.group(2) or "studio.html"
        if path == "session.json":
            body = json.dumps(self.server.session, ensure_ascii=False,
                              allow_nan=False, separators=(",", ":")).encode("utf-8")
            self._headers(200, _MIME[".json"], len(body))
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        media_match = _MEDIA.fullmatch(path)
        if media_match:
            index = int(media_match.group(1))
            if index >= len(self.server.media):
                self._headers(404, "text/plain; charset=utf-8", 0)
                return
            source = self.server.media[index]
            try:
                safe = _audio_path(source, (source.parent,))
            except (OSError, ValueError):
                self._headers(410, "text/plain; charset=utf-8", 0)
                return
            size = safe.stat().st_size
            start, end, status = 0, size - 1, 200
            wanted = self.headers.get("Range")
            if wanted:
                found = re.fullmatch(r"bytes=([0-9]{1,19})-([0-9]{0,19})", wanted.strip())
                if not found:
                    self._headers(416, "text/plain; charset=utf-8", 0,
                                  (("Content-Range", "bytes */{}".format(size)),))
                    return
                start = int(found.group(1))
                end = min(int(found.group(2)) if found.group(2) else size - 1, size - 1)
                if start >= size or end < start:
                    self._headers(416, "text/plain; charset=utf-8", 0,
                                  (("Content-Range", "bytes */{}".format(size)),))
                    return
                status = 206
            count = end - start + 1
            extras = [("Accept-Ranges", "bytes")]
            if status == 206:
                extras.append(("Content-Range", "bytes {}-{}/{}".format(start, end, size)))
            self._headers(status, "audio/mpeg", count, extras)
            if self.command != "HEAD":
                with safe.open("rb") as stream:
                    stream.seek(start)
                    remaining = count
                    while remaining:
                        block = stream.read(min(65536, remaining))
                        if not block:
                            break
                        self.wfile.write(block)
                        remaining -= len(block)
            return
        if path not in _ASSETS:
            self._headers(404, "text/plain; charset=utf-8", 0)
            return
        root = self.server.web_root
        target = root.joinpath(*PurePosixPath(path).parts)
        if target.is_symlink() or not target.is_file() or root not in target.resolve().parents:
            self._headers(404, "text/plain; charset=utf-8", 0)
            return
        mime = _MIME.get(target.suffix.lower(),
                         mimetypes.guess_type(str(target))[0] or "application/octet-stream")
        size = target.stat().st_size
        self._headers(200, mime, size)
        if self.command != "HEAD":
            with target.open("rb") as stream:
                while True:
                    block = stream.read(65536)
                    if not block:
                        break
                    self.wfile.write(block)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self._headers(405, "text/plain; charset=utf-8", 0, (("Allow", "GET, HEAD"),))

    def do_PUT(self):
        self.do_POST()

    def do_DELETE(self):
        self.do_POST()


def serve(args):
    """Serve the selected local workspace over loopback only."""
    if getattr(args, "file", None) and any(
            getattr(args, name, None) is not None for name in ("year", "race")):
        raise ValueError("--file cannot be combined with a race selector.")
    if getattr(args, "file", None) and getattr(args, "download_audio", False):
        raise ValueError("--file cannot be combined with --download-audio.")
    if getattr(args, "year", None) is not None and not getattr(args, "race", None):
        raise ValueError("--year requires --race.")
    if getattr(args, "race", None) and getattr(args, "year", None) is None:
        raise ValueError("--race requires --year.")
    cache_options = ("metadata", "f1archive", "utc_offset", "origin", "end")
    if any(getattr(args, name, None) for name in cache_options) and not getattr(args, "cache", None):
        raise ValueError("Race Replay timing options require --cache.")
    if getattr(args, "cache", None) and any(
            getattr(args, name, None) is not None for name in ("file", "year", "race")):
        raise ValueError("--cache cannot be combined with a timeline file or race selector.")
    if getattr(args, "cache", None) and getattr(args, "download_audio", False):
        raise ValueError("--cache already contains local audio; omit --download-audio.")
    if getattr(args, "offline", False) and getattr(args, "f1archive", False):
        raise ValueError("--offline cannot be combined with the online --f1archive lookup.")
    if getattr(args, "end", None) and not getattr(args, "origin", None):
        raise ValueError("--end requires --origin.")
    token = secrets.token_hex(16)
    session, media = _session_data(args)
    server = _Server(("127.0.0.1", 0), _Handler, _web_root(), token, session, media)
    server.daemon_threads = True
    address = "http://127.0.0.1:{}/s/{}/".format(server.server_port, token)
    print("Radio Studio is running at " + address + "studio.html", flush=True)
    print("Open the browser link above. Press Ctrl+C to stop.", flush=True)
    if not getattr(args, "no_browser", False):
        try:
            webbrowser.open(address + "studio.html", new=2)
        except Exception:
            pass
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
