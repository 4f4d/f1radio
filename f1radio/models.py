# Copyright 2026 4f4d
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Core data models."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict, replace
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from f1radio.highlights import Highlight, RadioMoment
    from f1radio.cues import Cue
    from f1radio.recording import Recording, Segment


@dataclass
class ClipContext:
    """Race context snapshot at the moment a radio clip was recorded.

    Fields are optional since context data isn't always available
    (formation lap, incomplete API data, etc.).
    """

    # Position & gaps
    position: Optional[int] = None
    gap_to_leader: Optional[str] = None
    interval_ahead: Optional[str] = None

    # Tyre info
    compound: Optional[str] = None
    stint_number: Optional[int] = None
    tyre_age: Optional[int] = None

    # Lap performance
    last_lap_time: Optional[str] = None
    best_lap_time: Optional[str] = None
    lap_number: Optional[int] = None

    # Nearby events (within ±10 seconds of the radio clip)
    events: List[str] = field(default_factory=list)

    # Nearby overtakes (within ±15 seconds)
    overtakes: List[str] = field(default_factory=list)

    # Nearby pit stops (within ±15 seconds)
    pit_stops: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert context to a flat dictionary."""
        return asdict(self)

    def __repr__(self) -> str:
        parts = []
        if self.position is not None:
            parts.append(f"P{self.position}")
        if self.compound:
            age_str = f" L{self.tyre_age}" if self.tyre_age is not None else ""
            parts.append(f"{self.compound}{age_str}")
        if self.gap_to_leader:
            parts.append(f"gap={self.gap_to_leader}")
        if self.events:
            parts.append(f"{len(self.events)} events")
        if self.overtakes:
            parts.append(f"{len(self.overtakes)} overtakes")
        return f"<ClipContext: {' | '.join(parts)}>" if parts else "<ClipContext: no data>"


@dataclass(frozen=True)
class PlaybackSource:
    """A private local MP3 with optional half-open playback bounds in seconds."""

    path: str = field(repr=False)
    start: float = 0.0
    end: Optional[float] = None

    @classmethod
    def _local(cls, path: Optional[str]) -> Optional[PlaybackSource]:
        from pathlib import Path
        from f1radio.audio import valid_audio

        if not path or Path(path).is_symlink() or not valid_audio(path):
            return None
        return cls(str(Path(path).resolve()))


@dataclass
class Clip:
    """A single team radio clip with metadata and race context."""

    driver: str
    driver_number: int
    driver_name: str
    team: str
    time: str
    date: str
    lap: Optional[int]
    recording_url: str
    local_path: Optional[str]
    context: ClipContext = field(default_factory=ClipContext)

    _download_target: Optional[str] = field(default=None, repr=False, compare=False)
    _session_key: Optional[int] = field(default=None, repr=False, compare=False)

    sources: tuple[str, ...] = ()
    archive_id: Optional[int] = None
    note: Optional[str] = None
    _archive_key: Optional[str] = field(default=None, repr=False, compare=False)
    _mirror_url: Optional[str] = field(default=None, repr=False, compare=False)
    timing: Optional[str] = None
    reference: Optional[Cue] = None
    segment: Optional[Segment] = None
    _recording: Optional[Recording] = field(default=None, repr=False, compare=False)

    _local_media: Optional[Recording] = field(default=None, repr=False, compare=False)
    _cache_path: Optional[str] = field(default=None, repr=False, compare=False)
    clip_id: str = field(default="", compare=False)

    def __post_init__(self):
        from f1radio.identity import recording_id, validate_clip_id
        if self.clip_id == "":
            self.clip_id = recording_id(self.recording_url)
        else:
            validate_clip_id(self.clip_id)

    @property
    def timing_basis(self) -> str:
        """How to interpret this marker's UTC, independently of playback time."""
        if self.timing:
            return self.timing
        published = self.recording_url or any(s in ("openf1", "f1archive") for s in self.sources)
        return "published" if published else "marker"

    def playback_source(self) -> Optional[PlaybackSource]:
        """Return a validated source for an embedded player, without fetching or playing."""
        from pathlib import Path
        if not self.segment:
            if self._local_media:
                path = self._local_media.path
                return PlaybackSource(path) if path and path == self.local_path else None
            return PlaybackSource._local(self.local_path)
        path = self.recording_path
        if not path or not self._recording or self.segment.end_seconds > self._recording.duration_seconds:
            return None
        return PlaybackSource(str(Path(path).resolve()), self.segment.start_seconds, self.segment.end_seconds)

    @property
    def recording_path(self) -> Optional[str]:
        """Only a matching local file can supply a bounded segment."""
        return self._recording.path if self.segment and self._recording else None

    @property
    def audio_available(self) -> bool:
        """Whether this clip has a complete playable local file."""
        from f1radio.audio import valid_audio
        if self.segment:
            return self.recording_path is not None
        if self._local_media:
            return self.playback_source() is not None
        return bool(self.local_path and valid_audio(self.local_path))

    def download(self, *, force_refresh: bool = False) -> str:
        """Fetch just this public recording when authorized by its owner."""
        from pathlib import Path
        from f1radio.cache import CacheManager
        from f1radio.client import OpenF1Client
        from f1radio.exceptions import CacheError, PlaybackError

        if self.segment:
            raise CacheError("A recording segment cannot be downloaded")
        if not force_refresh and self.audio_available:
            return self.local_path
        if not self._download_target or not (self._session_key or self._archive_key):
            raise CacheError("This offline or imported clip cannot be downloaded")
        with OpenF1Client() as client:
            cache = CacheManager(client, session_key=self._session_key)
            meta = next((item for item in cache.iter_metadata()
                         if item.get("session_key") == self._session_key
                         and item.get("archive_key") == self._archive_key), None)
            if not meta or Path(self._download_target).parent != (
                cache.get_cache_path(meta["year"], self._archive_key or meta["race"],
                                     meta["session_type"]) / "audio"
            ):
                raise CacheError("The cache changed. Reload the session first.")
            if not cache.download_mp3(self.recording_url, self._download_target, force_refresh,
                                      mirror=self._mirror_url):
                raise PlaybackError("Recording unavailable. No local file was replaced.",
                                    status_code=getattr(client, "_media_stop_status", None))
        self.local_path = self._download_target
        return self.local_path

    def play(self, block: bool = True) -> None:
        """Play the audio clip. Requires the [playback] extra."""
        from pathlib import Path
        from f1radio.exceptions import PlaybackError
        from f1radio.playback import play_audio, play_segment

        if self.segment:
            path = self.recording_path
            if not path:
                raise PlaybackError("No matching recording for this segment. Use f1radio attach")
            play_segment(path, self.segment.start_seconds, self.segment.end_seconds, block=block)
            return

        if not self.local_path or not Path(self.local_path).is_file():
            raise FileNotFoundError("No local audio for this marker. Attach a local MP3 first.")
        if not self.audio_available:
            raise PlaybackError("The local MP3 is invalid or incomplete. Replace it before playback.")
        play_audio(self.local_path, block=block)

    def to_dict(self) -> Dict[str, Any]:
        """Flatten clip + context into a single dict."""
        d = {
            "clip_id": self.clip_id,
            "driver": self.driver,
            "driver_number": self.driver_number,
            "driver_name": self.driver_name,
            "team": self.team,
            "time": self.time,
            "date": self.date,
            "lap": self.lap,
            "recording_url": self.recording_url,
            "local_path": self.local_path,
        }
        if self.sources:
            d["sources"] = list(self.sources)
        if self.archive_id is not None:
            d["archive_id"] = self.archive_id
        if self.note is not None:
            d["note"] = self.note
        if self.timing is not None:
            d["timing"] = self.timing
        if self.reference:
            d["reference"] = self.reference.to_dict()
        if self.segment:
            d["segment"] = self.segment.to_dict()
        # Flatten context into the dict
        ctx = self.context.to_dict()
        for key, value in ctx.items():
            d[f"context_{key}"] = value
        return d

    def __repr__(self) -> str:
        pos = f" P{self.context.position}" if self.context.position else ""
        compound = f" {self.context.compound}" if self.context.compound else ""
        tyre_age = f" L{self.context.tyre_age}" if self.context.tyre_age is not None else ""
        return f"<Clip: {self.driver} @ {self.time}{pos}{compound}{tyre_age}>"


class ClipList(list):
    """A list of Clips with chainable filtering."""

    def filter(
        self,
        driver: Optional[Any] = None,
        after: Optional[str] = None,
        before: Optional[str] = None,
        lap: Optional[int] = None,
        event: Optional[str] = None,
    ) -> "ClipList":
        """Filter by driver (code or number), time window, or lap. Returns a new ClipList."""
        from f1radio.utils import parse_time

        result = list(self)

        if driver is not None:
            if isinstance(driver, int):
                result = [c for c in result if c.driver_number == driver]
            else:
                driver_str = str(driver).upper().strip()
                result = [c for c in result if c.driver == driver_str]

        if after is not None:
            after_td = parse_time(after)
            result = [c for c in result if parse_time(c.time) >= after_td]

        if before is not None:
            before_td = parse_time(before)
            result = [c for c in result if parse_time(c.time) <= before_td]

        if lap is not None:
            result = [c for c in result if c.lap == lap]

        if event is not None:
            query = event.strip().casefold()
            if not query:
                raise ValueError("Provide an event, pit or overtake filter")
            result = [
                c for c in result
                if any(query in text.casefold() for text in
                       c.context.events + c.context.overtakes + c.context.pit_stops)
                or (query in ("overtake", "overtakes") and c.context.overtakes)
                or (query in ("pit", "pit stop") and c.context.pit_stops)
            ]
        return ClipList(result)

    def __repr__(self) -> str:
        return f"<ClipList: {len(self)} clips>"


@dataclass
class Session:
    """A loaded F1 session with enriched team radio clips."""

    year: int
    race: str
    session_type: str
    session_key: Optional[int]
    meeting_key: Optional[int]
    clips: ClipList = field(default_factory=ClipList)
    event_log: List[Dict[str, Any]] = field(default_factory=list)
    _highlight_data: Optional[Dict[str, List[Dict]]] = field(default=None, repr=False, compare=False)
    _spoiler_free: bool = field(default=False, repr=False, compare=False)
    archive_key: Optional[str] = None
    source_report: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def drivers(self) -> List[str]:
        """Unique driver codes with radio clips, in order of first appearance."""
        seen = []
        for clip in self.clips:
            if clip.driver not in seen:
                seen.append(clip.driver)
        return seen

    @property
    def driver_counts(self) -> Dict[str, int]:
        """Counts of published clips, highest first."""
        counts: Dict[str, int] = {}
        for clip in self.clips:
            counts[clip.driver] = counts.get(clip.driver, 0) + 1
        return dict(sorted(counts.items(), key=lambda x: x[1], reverse=True))

    @property
    def time_range(self) -> Optional[tuple]:
        """Tuple of (first_clip_time, last_clip_time), or None if no clips."""
        if not self.clips:
            return None
        times = [c.time for c in self.clips]
        return (times[0], times[-1])

    def summary(self) -> Dict[str, Any]:
        """Count published clips and local files, without contacting the provider."""
        return {"year": self.year, "race": self.race, "session_type": self.session_type,
                "session_key": self.session_key, "total_clips": len(self.clips),
                "driver_counts": self.driver_counts, "time_range": self.time_range,
                "with_lap": sum(c.lap is not None for c in self.clips),
                "local_audio": sum(c.audio_available for c in self.clips),
                "near_pit": sum(bool(c.context.pit_stops) for c in self.clips),
                "near_overtake": sum(bool(c.context.overtakes) for c in self.clips),
                "near_race_control": sum(bool(c.context.events) for c in self.clips)}

    def highlights(self, events=None, window=30, *, spoiler_free=False) -> list[Highlight]:
        """Match selected clips with timestamped events. Positive offsets follow a clip."""
        from f1radio.highlights import highlights

        if self.archive_key and not self.session_key and not self.event_log:
            raise ValueError("Highlights require race events. Use an enriched OpenF1 or merged session.")
        if self.clips and self._highlight_data is None and not self.event_log:
            raise ValueError("Highlights need event data. Load the session with enrich=True.")
        rows = self._highlight_data or {}
        matches = highlights(
            self.clips, race_control=self.event_log, pit=rows.get("pit", []),
            overtakes=rows.get("overtakes", []), drivers=rows.get("drivers", []),
            events=events, window=window, spoiler_free=self._spoiler_free or spoiler_free,
        )
        if matches and spoiler_free and not self._spoiler_free:
            # The original context can also contain upcoming events. Rebuild
            # just those lists without changing the session or its clips.
            from f1radio.context import ContextEnricher

            past = ContextEnricher([], [], [], [], self.event_log, rows.get("overtakes", []),
                                   rows.get("pit", []), rows.get("drivers", []), spoiler_free=True)
            for i, match in enumerate(matches):
                clip = match.clip
                nearby = past.enrich(clip.date, clip.driver_number)
                context = replace(clip.context, events=nearby.events, pit_stops=nearby.pit_stops,
                                  overtakes=nearby.overtakes)
                matches[i] = replace(match, clip=replace(clip, context=context))
        return matches

    def moments(self, window=0) -> list[RadioMoment]:
        """Find clips from different drivers at the same UTC instant or within a window."""
        from f1radio.highlights import moments
        return moments(self.clips, window=window)

    def select(self, **filters) -> "Session":
        """Keep session metadata and export only the clips matching the filters."""
        return replace(self, clips=self.clips.filter(**filters))

    def export_json(self, path: str, *, portable: bool = False) -> None:
        """Export session data to JSON."""
        from f1radio.export import export_json

        export_json(self, path, portable=portable)

    def export_csv(self, path: str, *, portable: bool = False) -> None:
        """Export session data to CSV."""
        from f1radio.export import export_csv

        export_csv(self, path, portable=portable)

    def __len__(self) -> int:
        return len(self.clips)

    def __repr__(self) -> str:
        n_drivers = len(self.drivers)
        return (
            f"<Session: {self.year} {self.race} — {self.session_type} | "
            f"{len(self.clips)} clips | {n_drivers} drivers>"
        )
