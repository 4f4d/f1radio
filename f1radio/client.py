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

"""Rate-limited HTTP client for the OpenF1 API."""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from email.utils import parsedate_to_datetime
import time
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

from f1radio.exceptions import APIError
from f1radio._version import __version__
from f1radio.audio import valid_audio, MAX_AUDIO_BYTES

logger = logging.getLogger("f1radio")

BASE_URL = "https://api.openf1.org/v1"

# abort after this many consecutive 429s to avoid getting blocked
MAX_CONSECUTIVE_429 = 3


@dataclass
class RequestStats:
    """Tracks API usage for transparency."""

    api_calls: int = 0
    cache_hits: int = 0
    retries: int = 0
    rate_limited: int = 0
    errors: int = 0
    bytes_downloaded: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def log_api_call(self) -> None:
        with self._lock:
            self.api_calls += 1

    def log_cache_hit(self) -> None:
        with self._lock:
            self.cache_hits += 1

    def log_retry(self) -> None:
        with self._lock:
            self.retries += 1

    def log_rate_limited(self) -> None:
        with self._lock:
            self.rate_limited += 1

    def log_error(self) -> None:
        with self._lock:
            self.errors += 1

    def log_download(self, size: int) -> None:
        with self._lock:
            self.bytes_downloaded += size

    def summary(self) -> str:
        return (
            f"API calls: {self.api_calls} | "
            f"Cache hits: {self.cache_hits} | "
            f"Retries: {self.retries} | "
            f"Rate-limited: {self.rate_limited} | "
            f"Errors: {self.errors} | "
            f"Downloaded: {self.bytes_downloaded / (1024 * 1024):.1f} MB"
        )

    def reset(self) -> None:
        with self._lock:
            self.api_calls = 0
            self.cache_hits = 0
            self.retries = 0
            self.rate_limited = 0
            self.errors = 0
            self.bytes_downloaded = 0


class _RateLimiter:
    """Token-bucket rate limiter.

    Conservative defaults: 2.5 req/s and 28 req/min
    against OpenF1's limits of 3 req/s and 30 req/min.
    """

    def __init__(self, max_rps: float = 2.5, max_rpm: float = 28):
        self._min_interval = 1.0 / max_rps
        self._minute_limit = int(max_rpm)
        self._lock = threading.Lock()
        self._last_request_time = 0.0
        self._minute_timestamps: List[float] = []

    def wait(self) -> None:
        """Block until the next request is safe to send."""
        with self._lock:
            now = time.monotonic()

            elapsed = now - self._last_request_time
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
                now = time.monotonic()

            cutoff = now - 60.0
            self._minute_timestamps = [
                t for t in self._minute_timestamps if t > cutoff
            ]
            if len(self._minute_timestamps) >= self._minute_limit:
                oldest = self._minute_timestamps[0]
                wait = 60.0 - (now - oldest) + 0.1
                if wait > 0:
                    logger.debug(f"minute rate limit hit, sleeping {wait:.1f}s")
                    time.sleep(wait)
                    now = time.monotonic()

            self._last_request_time = now
            self._minute_timestamps.append(now)


# shared across all client instances so multiple clients
# can't accidentally exceed the rate limit together
_global_rate_limiter = _RateLimiter()
stats = RequestStats()


def _retry_delay(value, default):
    if not value:
        return default
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            return default
    return max(0, seconds) if seconds == seconds else default


class OpenF1Client:
    """HTTP client for the OpenF1 API.

    Uses a global rate limiter shared across all instances, ETag
    caching for conditional requests, and automatic retries with
    backoff on transient errors.
    """

    def __init__(self, max_retries: int = 3, timeout: int = 30):
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": f"f1radio/{__version__} (https://github.com/4f4d/f1radio)",
            "Accept": "application/json",
        })
        self._media_stopped = threading.Event()
        self._media_stop_status: Optional[int] = None
        self._rate_limiter = _global_rate_limiter
        self._max_retries = max(0, max_retries)
        self._timeout = timeout
        self._etag_cache: Dict[str, tuple] = {}

    def _get(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> List[Dict]:
        """Rate-limited GET with retries, ETag support, and circuit breaker."""
        url = f"{BASE_URL}/{endpoint.lstrip('/')}"
        if params:
            params = {k: v for k, v in params.items() if v is not None}

        cache_key = f"{url}?{sorted(params.items()) if params else ''}"
        logger.debug(f"GET {endpoint} {params or ''}")

        consecutive_429 = 0
        for attempt in range(self._max_retries + 1):
            self._rate_limiter.wait()
            stats.log_api_call()
            headers = {}
            if cache_key in self._etag_cache:
                etag, modified, _ = self._etag_cache[cache_key]
                if etag:
                    headers["If-None-Match"] = etag
                if modified:
                    headers["If-Modified-Since"] = modified
            retry = True
            delay = 2 ** attempt
            try:
                resp = self._session.get(url, params=params, timeout=self._timeout,
                                         headers=headers, allow_redirects=False, auth=lambda request: request)
            except requests.exceptions.RequestException as exc:
                error = APIError(408 if isinstance(exc, requests.Timeout) else 0, str(exc))
                consecutive_429 = 0
            else:
                code = resp.status_code
                if code == 304 and cache_key in self._etag_cache:
                    stats.log_cache_hit()
                    return self._etag_cache[cache_key][2]
                if code == 200:
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        stats.log_error()
                        raise APIError(200, f"Invalid JSON from {endpoint}") from exc
                    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                        stats.log_error()
                        raise APIError(200, f"Invalid response from {endpoint}")
                    etag, modified = resp.headers.get("ETag"), resp.headers.get("Last-Modified")
                    if etag or modified:
                        self._etag_cache[cache_key] = (etag, modified, data)
                    return data
                if code == 404 and "no results found" in resp.text.lower():
                    return []
                error = APIError(code, f"{endpoint}: {resp.text[:180]}")
                if code == 429:
                    stats.log_rate_limited()
                    consecutive_429 += 1
                    delay = _retry_delay(resp.headers.get("Retry-After"), 4 * delay)
                    retry = consecutive_429 < MAX_CONSECUTIVE_429 and delay <= 60
                    if not retry or attempt == self._max_retries:
                        error = APIError(429, f"{endpoint} throttled. Retry after {delay:g} seconds")
                else:
                    consecutive_429 = 0
                    retry = code >= 500 or code == 408
            if not retry or attempt >= self._max_retries:
                stats.log_error()
                raise error
            stats.log_retry()
            time.sleep(delay)

    # -- endpoints --

    def get_sessions(self, year=None, country_name=None, session_type=None, session_key=None):
        return self._get("sessions", {
            "year": year, "country_name": country_name,
            "session_type": session_type, "session_key": session_key,
        })

    def get_meetings(self, year=None, meeting_key=None):
        return self._get("meetings", {"year": year, "meeting_key": meeting_key})

    def get_team_radio(self, session_key: int, driver_number=None):
        return self._get("team_radio", {
            "session_key": session_key, "driver_number": driver_number,
        })

    def get_drivers(self, session_key: int):
        return self._get("drivers", {"session_key": session_key})

    def get_race_control(self, session_key: int, flag=None):
        return self._get("race_control", {"session_key": session_key, "flag": flag})

    def get_overtakes(self, session_key: int):
        return self._get("overtakes", {"session_key": session_key})

    def get_pit(self, session_key: int):
        return self._get("pit", {"session_key": session_key})

    def get_stints(self, session_key: int):
        return self._get("stints", {"session_key": session_key})

    def get_intervals(self, session_key: int):
        return self._get("intervals", {"session_key": session_key})

    def get_position(self, session_key: int):
        return self._get("position", {"session_key": session_key})

    def get_laps(self, session_key: int, driver_number=None):
        return self._get("laps", {
            "session_key": session_key, "driver_number": driver_number,
        })

    def download_file(self, url: str, dest_path: str, *, mirror: Optional[str] = None) -> bool:
        """Save a public recording atomically. Never follow redirects or send logins."""
        dest = Path(dest_path)
        tmp = None
        if self._media_stopped.is_set():
            return False
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc != "livetiming.formula1.com"
                    or not parsed.path.startswith("/static/") or "/TeamRadio/" not in parsed.path
                    or not parsed.path.lower().endswith(".mp3") or ".." in parsed.path
                    or parsed.query or parsed.fragment):
                raise ValueError("Unsupported recording URL")

            def fetch(target):
                if self._media_stopped.is_set():
                    raise ValueError("Audio requests stopped for this batch")
                response = self._session.get(target, timeout=self._timeout, stream=True,
                                             allow_redirects=False, headers={"Accept": "audio/mpeg"},
                                             auth=lambda request: request)
                if response.status_code in (401, 403, 429):
                    self._media_stop_status = response.status_code
                    self._media_stopped.set()
                    if response.status_code == 429:
                        stats.log_rate_limited()
                return response

            time.sleep(0.1)
            resp = fetch(url)
            # Only use an independently indexed mirror for a missing file.
            # Never turn an access denial, quota response or redirect into a retry.
            if resp.status_code in (404, 410) and mirror and re.fullmatch(
                r"https://f1archive\.org/media/radio/[0-9]{4}/[a-z0-9-]+/[a-z0-9-]+/[1-9][0-9]*\.mp3",
                mirror,
            ):
                from f1radio.archive import _limiter
                resp.close()
                if self._media_stopped.is_set():
                    return False
                _limiter.wait()
                resp = fetch(mirror)
            try:
                if resp.status_code != 200:
                    raise ValueError(f"Recording HTTP {resp.status_code}")
                expected = int(resp.headers.get("Content-Length", "0"))
                if expected > MAX_AUDIO_BYTES:
                    raise ValueError("Recording too large")
                with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
                    tmp = Path(out.name)
                    total = 0
                    for chunk in resp.iter_content(chunk_size=8192):
                        total += len(chunk)
                        if total > MAX_AUDIO_BYTES:
                            raise ValueError("Recording too large")
                        out.write(chunk)
                if (expected and total != expected) or not valid_audio(tmp):
                    raise ValueError("Incomplete or invalid recording")
                os.replace(tmp, dest)
                tmp = None
                stats.log_download(total)
                return True
            finally:
                resp.close()
        except (requests.exceptions.RequestException, OSError, ValueError) as exc:
            logger.warning("Audio unavailable: %s", exc)
            stats.log_error()
            return False
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def close(self):
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
