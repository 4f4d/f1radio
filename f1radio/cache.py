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

"""Owned, user-writable cache for session metadata, context, and audio."""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tqdm import tqdm

from f1radio.client import OpenF1Client
from f1radio.exceptions import CacheError

logger = logging.getLogger("f1radio")

DEFAULT_MAX_AGE_DAYS = 30
EMPTY_CACHE_TTL_SECONDS = 300
ROOT_MARKER = ".f1radio-cache-root.json"
SESSION_MARKER = ".f1radio-session.json"
CACHE_FORMAT_VERSION = 2


def _default_cache_dir() -> Path:
    """Return a per-user cache location outside the installed package."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "f1radio" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "f1radio"
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "f1radio"


_cache_dir: Optional[Path] = None


def set_cache_dir(path: str) -> None:
    """Use a dedicated, empty or f1radio-owned directory for cache files.

    Existing non-empty directories without an f1radio ownership marker are
    deliberately rejected when a write is attempted.
    """
    global _cache_dir
    _cache_dir = Path(path).expanduser()


def get_cache_dir() -> Path:
    return _cache_dir or _default_cache_dir()


def _sanitize_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name).strip("_").lower()


def _metadata_path(session_dir: Path) -> Path:
    # Versions through 1.3.0 assume every metadata.json has an OpenF1 key.
    # Keep archive manifests invisible to their numeric session lookup.
    archive = session_dir / "archive.json"
    return archive if archive.is_symlink() or archive.is_file() else session_dir / "metadata.json"


def _atomic_json(path: Path, value: Any, *, indent: Optional[int] = None) -> None:
    """Write JSON without exposing a truncated cache file after interruption."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=indent, default=str, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


class CacheManager:
    """Cache manager restricted to directories created and marked by f1radio."""

    def __init__(
        self,
        client: Optional[OpenF1Client] = None,
        max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        session_key: Optional[int] = None,
        offline: bool = False,
    ):
        self._client = client or OpenF1Client()
        self._root = get_cache_dir()
        self._max_age_days = max_age_days
        self._session_key = session_key
        self._offline = offline

    def _assert_root_not_symlink(self) -> None:
        if self._root.is_symlink():
            raise CacheError(f"Refusing to use symlink as cache root: {self._root}")

    def _root_owned(self) -> bool:
        self._assert_root_not_symlink()
        marker = self._root / ROOT_MARKER
        if self._root.is_dir() and not marker.is_symlink() and marker.is_file():
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
                return isinstance(data, dict) and data.get("owner") == "f1radio" and data.get("format") == CACHE_FORMAT_VERSION
            except (OSError, json.JSONDecodeError):
                return False
        return False

    def _ensure_root(self) -> None:
        self._assert_root_not_symlink()
        if not self._root.exists():
            self._root.mkdir(parents=True, exist_ok=False)
        if self._root.is_symlink() or not self._root.is_dir():
            raise CacheError(f"Cache root is not a safe directory: {self._root}")
        if self._root_owned():
            return
        entries = list(self._root.iterdir())
        if entries:
            raise CacheError(
                f"Cache directory is not owned by f1radio and is not empty: {self._root}. "
                "Choose a dedicated empty directory with set_cache_dir()."
            )
        _atomic_json(self._root / ROOT_MARKER, {
            "owner": "f1radio",
            "format": CACHE_FORMAT_VERSION,
            "created_at": time.time(),
        })

    def _session_name(self, year: int, race: str, session_type: str) -> str:
        if self._session_key is not None:
            return f"v{CACHE_FORMAT_VERSION}_session_{int(self._session_key)}"
        return f"v{CACHE_FORMAT_VERSION}_{int(year)}_{_sanitize_name(race)}_{_sanitize_name(session_type)}"

    def _session_dir(self, year: int, race: str, session_type: str) -> Path:
        return self._root / self._session_name(year, race, session_type)

    def _session_owned(self, session_dir: Path) -> bool:
        if session_dir.is_symlink() or not self._root_owned():
            return False
        marker = session_dir / SESSION_MARKER
        if marker.is_symlink() or not marker.is_file():
            return False
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, dict) or data.get("owner") != "f1radio" or data.get("format") != CACHE_FORMAT_VERSION:
            return False
        if data.get("directory") != session_dir.name:
            return False
        marker_key = data.get("session_key")
        if marker_key is not None and type(marker_key) is not int:
            return False
        return self._session_key is None or marker_key == int(self._session_key)

    def _ensure_session(self, year: int, race: str, session_type: str) -> Path:
        self._ensure_root()
        session_dir = self._session_dir(year, race, session_type)
        if session_dir.is_symlink():
            raise CacheError(f"Refusing to use symlink as session cache: {session_dir}")
        if session_dir.exists():
            if not self._session_owned(session_dir):
                raise CacheError(f"Session cache is not owned by f1radio: {session_dir}")
            return session_dir
        session_dir.mkdir()
        try:
            _atomic_json(session_dir / SESSION_MARKER, {
                "owner": "f1radio",
                "format": CACHE_FORMAT_VERSION,
                "directory": session_dir.name,
                "session_key": int(self._session_key) if self._session_key is not None else None,
            })
        except Exception:
            session_dir.rmdir()
            raise
        return session_dir

    def is_cached(self, year: int, race: str, session_type: str) -> bool:
        session_dir = self._session_dir(year, race, session_type)
        metadata_path = _metadata_path(session_dir)
        return (
            self._session_owned(session_dir)
            and not metadata_path.is_symlink()
            and metadata_path.is_file()
        )

    def get_cache_path(self, year: int, race: str, session_type: str) -> Path:
        return self._session_dir(year, race, session_type)

    def _touch_session(self, year: int, race: str, session_type: str) -> None:
        if self._offline:
            return
        session_dir = self._ensure_session(year, race, session_type)
        access_file = session_dir / ".last_accessed"
        if access_file.is_symlink():
            logger.warning("Refusing to update symlink cache access marker: %s", access_file)
            return
        try:
            access_file.write_text(str(time.time()), encoding="ascii")
        except OSError as exc:
            logger.warning("Could not update cache access time: %s", exc)

    def _get_last_accessed(self, session_dir: Path) -> float:
        access_file = session_dir / ".last_accessed"
        if access_file.is_file() and not access_file.is_symlink():
            try:
                return float(access_file.read_text(encoding="ascii").strip())
            except (ValueError, OSError):
                pass
        try:
            return session_dir.stat().st_mtime
        except OSError:
            return 0.0

    def cleanup_stale(self) -> int:
        if not self._root_owned() or self._offline:
            return 0
        cutoff = time.time() - self._max_age_days * 86400
        cleaned = 0
        for session_dir in list(self._root.iterdir()):
            if session_dir.is_symlink() or not session_dir.is_dir() or not self._session_owned(session_dir):
                continue
            if self._get_last_accessed(session_dir) < cutoff:
                logger.info("Auto-cleaning stale f1radio session: %s", session_dir.name)
                shutil.rmtree(session_dir)
                cleaned += 1
        return cleaned

    def iter_metadata(self) -> List[Dict[str, Any]]:
        """Return readable owned session metadata without touching cache files."""
        if not self._root_owned():
            return []
        records = []
        for session_dir in sorted(self._root.iterdir()):
            if session_dir.is_symlink() or not session_dir.is_dir() or not self._session_owned(session_dir):
                continue
            path = _metadata_path(session_dir)
            if path.is_symlink() or not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                records.append(data)
        return records

    def save_metadata(self, year: int, race: str, session_type: str, metadata: Dict[str, Any]) -> None:
        session_dir = self._ensure_session(year, race, session_type)
        filename = "archive.json" if metadata.get("archive_key") else "metadata.json"
        metadata_path = session_dir / filename
        if metadata_path.is_symlink():
            raise CacheError(f"Refusing to overwrite symlink cache file: {metadata_path}")
        try:
            _atomic_json(metadata_path, metadata, indent=2)
        except (OSError, TypeError, ValueError) as exc:
            raise CacheError(f"Failed to save metadata: {exc}") from exc
        self._touch_session(year, race, session_type)

    def load_metadata(self, year: int, race: str, session_type: str) -> Optional[Dict[str, Any]]:
        session_dir = self._session_dir(year, race, session_type)
        if not self._session_owned(session_dir):
            return None
        path = _metadata_path(session_dir)
        if path.is_symlink() or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load metadata: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        self._touch_session(year, race, session_type)
        return data

    def save_context(
        self,
        year: int,
        race: str,
        session_type: str,
        endpoint: str,
        data: List[Dict],
    ) -> None:
        if not endpoint or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in endpoint):
            raise CacheError("Invalid context endpoint name")
        session_dir = self._ensure_session(year, race, session_type)
        context_dir = session_dir / "context"
        if context_dir.is_symlink():
            raise CacheError(f"Refusing to use symlink context directory: {context_dir}")
        context_dir.mkdir(exist_ok=True)
        path = context_dir / f"{endpoint}.json"
        if path.is_symlink():
            raise CacheError(f"Refusing to overwrite symlink cache file: {path}")
        try:
            _atomic_json(path, data)
        except (OSError, TypeError, ValueError) as exc:
            raise CacheError(f"Failed to save context data for {endpoint}: {exc}") from exc

    def load_context(
        self,
        year: int,
        race: str,
        session_type: str,
        endpoint: str,
    ) -> Optional[List[Dict]]:
        session_dir = self._session_dir(year, race, session_type)
        if not self._session_owned(session_dir):
            return None
        path = session_dir / "context" / f"{endpoint}.json"
        if path.parent.is_symlink():
            return None
        if path.is_symlink() or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load context for %s: %s", endpoint, exc)
            return None
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            return None
        if not data and not self._offline:
            try:
                if time.time() - path.stat().st_mtime > EMPTY_CACHE_TTL_SECONDS:
                    return None
            except OSError:
                return None
        self._touch_session(year, race, session_type)
        return data

    @staticmethod
    def _valid_audio(path: Path) -> bool:
        from f1radio.audio import valid_audio
        try:
            return valid_audio(path)
        except (OSError, ValueError):
            return False

    def download_mp3(self, url: str, dest_path: str, force_refresh: bool = False, *,
                     mirror: Optional[str] = None) -> bool:
        dest = Path(dest_path)
        if dest.is_symlink() or dest.parent.is_symlink() or dest.parent.parent.is_symlink():
            logger.warning("Refusing to overwrite symlink audio destination: %s", dest)
            return False
        if not force_refresh and dest.is_file() and self._valid_audio(dest):
            return True
        dest.parent.mkdir(parents=True, exist_ok=True)
        if mirror:
            return self._client.download_file(url, str(dest), mirror=mirror)
        return self._client.download_file(url, str(dest))

    def download_all_mp3s(
        self,
        downloads: List[Tuple[str, str]],
        verbose: bool = True,
        force_refresh: bool = False,
        mirrors: Optional[Dict[str, str]] = None,
    ) -> int:
        if not downloads:
            return 0
        by_dest: Dict[str, str] = {}
        for url, dest in downloads:
            key = str(Path(dest).absolute())
            if key in by_dest and by_dest[key] != url:
                raise CacheError(f"Multiple audio recordings target the same cache path: {dest}")
            by_dest[key] = url
        unique = [(url, dest) for dest, url in by_dest.items()]
        pending = [
            (url, dest) for url, dest in unique
            if force_refresh or not self._valid_audio(Path(dest))
        ]
        success_count = len(unique) - len(pending)
        if not pending:
            if verbose:
                logger.info("All %s audio files are already cached", len(unique))
            return success_count
        progress = tqdm(total=len(pending), desc="Downloading audio", unit="file", disable=not verbose)
        try:
            with ThreadPoolExecutor(max_workers=4) as executor:
                futures = {
                    executor.submit(self.download_mp3, url, dest, force_refresh,
                                    mirror=(mirrors or {}).get(url)): (url, dest)
                    for url, dest in pending
                }
                for future in as_completed(futures):
                    url, _dest = futures[future]
                    try:
                        if future.result():
                            success_count += 1
                    except Exception as exc:
                        logger.warning("Failed to download %s: %s", url, exc)
                    progress.update(1)
        finally:
            progress.close()
        return success_count

    def _owned_sessions(self) -> List[Path]:
        if not self._root_owned():
            return []
        return [
            path for path in self._root.iterdir()
            if not path.is_symlink() and path.is_dir() and self._session_owned(path)
        ]

    def clear_cache(
        self,
        year: Optional[int] = None,
        race: Optional[str] = None,
        session_type: Optional[str] = None,
    ) -> int:
        if any(value is not None for value in (year, race, session_type)) and not all(
            value is not None for value in (year, race, session_type)
        ):
            raise ValueError("year, race, and session_type must be provided together")
        if not self._root_owned():
            return 0
        targets = self._owned_sessions()
        if year is not None:
            targets = [
                path for path in targets
                if path.name == self._session_name(year, race, session_type)
                or (
                    (metadata := self.load_metadata_from_dir(path)) is not None
                    and metadata.get("year") == year
                    and (
                        _sanitize_name(str(metadata.get("race", ""))) == _sanitize_name(race)
                        or (
                            isinstance(metadata.get("aliases"), list)
                            and any(
                                isinstance(alias, str) and _sanitize_name(alias) == _sanitize_name(race)
                                for alias in metadata["aliases"]
                            )
                        )
                    )
                    and _sanitize_name(str(metadata.get("session_type", ""))) == _sanitize_name(session_type)
                )
            ]
        for session_dir in targets:
            if self._session_owned(session_dir):
                shutil.rmtree(session_dir)
        return len(targets)

    def cache_info(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "cache_dir": str(self._root),
            "sessions": {},
            "total_size_mb": 0.0,
            "max_age_days": self._max_age_days,
        }
        total_bytes = 0
        now = time.time()
        for session_dir in self._owned_sessions():
            session_bytes = 0
            for file in session_dir.rglob("*"):
                if file.is_symlink():
                    continue
                try:
                    if file.is_file():
                        session_bytes += file.stat().st_size
                except OSError:
                    continue
            total_bytes += session_bytes
            audio_dir = session_dir / "audio"
            mp3_count = 0
            if audio_dir.is_dir() and not audio_dir.is_symlink():
                mp3_count = sum(1 for f in audio_dir.glob("*.mp3") if f.is_file() and not f.is_symlink())
            last_access = self._get_last_accessed(session_dir)
            metadata = self.load_metadata_from_dir(session_dir)
            label = (
                f"{metadata.get('year')}_{_sanitize_name(str(metadata.get('race', 'unknown')))}_"
                f"{_sanitize_name(str(metadata.get('session_type', 'unknown')))}"
            ) if metadata else session_dir.name
            if metadata and metadata.get("session_key") is not None:
                label += f" [{metadata['session_key']}]"
            elif metadata and metadata.get("archive_key"):
                label += " [F1Archive]"
            info["sessions"][label] = {
                "size_mb": round(session_bytes / (1024 * 1024), 2),
                "mp3_count": mp3_count,
                "last_used_days_ago": round((now - last_access) / 86400, 1) if last_access else None,
                "path": str(session_dir),
                "session_key": metadata.get("session_key") if metadata else None,
            }
        info["total_size_mb"] = round(total_bytes / (1024 * 1024), 2)
        return info

    @staticmethod
    def load_metadata_from_dir(session_dir: Path) -> Optional[Dict[str, Any]]:
        path = _metadata_path(session_dir)
        if path.is_symlink() or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None
