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

"""f1radio — F1 team radio with race context.

Historical indexes from OpenF1 and F1Archive. See NOTICE for data and media rights.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from f1radio._version import __version__
from f1radio.cache import CacheManager, set_cache_dir, get_cache_dir
from f1radio.client import stats
from f1radio.catalog import coverage, load_by_key
from f1radio.exceptions import (
    F1RadioError, SessionNotFoundError, APIError, CacheError, PlaybackError,
)
from f1radio.highlights import Highlight, RaceEvent, RadioMoment
from f1radio.loader import load, _build_clips
from f1radio.models import Clip, ClipContext, ClipList, PlaybackSource, Session
from f1radio.providers import sources
from f1radio.replay import LapBookmark, RadioTimeline
from f1radio.queries import EventMatch
from f1radio.availability import availability
from f1radio.projects import Project, ProjectEntry, Resolution
from f1radio.schema import json_schema
from f1radio.embeddings import Embedder, MiniLM
from f1radio.benchmark import run_benchmark
from f1radio.conversations import Conversation, radio_conversations, duplicate_recordings
from f1radio.index import sync_index
from f1radio.quality import ReviewItem, aliases, remove_alias, review_queue, risks, set_alias, uncertain_words
from f1radio.strategy import concepts
from f1radio.ranked import RankedHit, ranked_search, similar
from f1radio.transcripts import Caption, Transcript, TranscriptStore, Word
from f1radio.transcription import TranscriptionResult, iter_transcribe, transcribe
from f1radio.search import SearchHit, search_transcripts
from f1radio.speech import WhisperEngine
from f1radio.subtitles import edit_list, parse_subtitles, render_subtitles, subtitle_cues
from f1radio.clock import ReplayClock, RecordingCalibration, filename_utc
from f1radio.cues import Cue, CueSheet
from f1radio.recording import Segment, attach_recording
from f1radio.sync import sync_timeline
from f1radio.timing import RaceTiming, TimingEvent, load_timing
from f1radio.resolver import resolve_session as _resolve_session

__all__ = [
    "load",
    "load_by_key",
    "coverage",
    "sources",
    "LapBookmark",
    "EventMatch",
    "PlaybackSource",
    "Project",
    "ProjectEntry",
    "Resolution",
    "json_schema",
    "Embedder",
    "MiniLM",
    "run_benchmark",
    "Conversation",
    "radio_conversations",
    "duplicate_recordings",
    "sync_index",
    "ReviewItem",
    "aliases",
    "remove_alias",
    "review_queue",
    "risks",
    "uncertain_words",
    "set_alias",
    "concepts",
    "RankedHit",
    "ranked_search",
    "similar",
    "Caption",
    "Word",
    "Transcript",
    "TranscriptStore",
    "TranscriptionResult",
    "iter_transcribe",
    "transcribe",
    "SearchHit",
    "search_transcripts",
    "WhisperEngine",
    "edit_list",
    "parse_subtitles",
    "render_subtitles",
    "subtitle_cues",
    "availability",
    "clear_cache",
    "cache_info",
    "set_cache_dir",
    "get_cache_dir",
    "stats",
    "Session",
    "RadioTimeline",
    "ReplayClock",
    "RecordingCalibration",
    "filename_utc",
    "Cue",
    "CueSheet",
    "Segment",
    "attach_recording",
    "sync_timeline",
    "load_timing",
    "RaceTiming",
    "TimingEvent",
    "Highlight",
    "RaceEvent",
    "RadioMoment",
    "Clip",
    "ClipList",
    "ClipContext",
    "F1RadioError",
    "SessionNotFoundError",
    "APIError",
    "CacheError",
    "PlaybackError",
    "__version__",
]


def clear_cache(
    year: Optional[int] = None,
    race: Optional[str] = None,
    session_type: Optional[str] = None,
) -> int:
    """Clear cached session data.

    Args:
        year: If all three provided, clear specific session. Omit all three to clear owned sessions.
        race: Race name.
        session_type: Session type.

    Returns:
        Number of sessions cleared.
    """
    return CacheManager().clear_cache(year, race, session_type)


def cache_info() -> Dict[str, Any]:
    """Get information about cached sessions.

    Returns:
        Dict with cache directory, session list, and total size.
    """
    return CacheManager().cache_info()
