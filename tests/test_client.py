# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Tests for f1radio.client."""

import pytest
from unittest.mock import patch, MagicMock

from f1radio.client import OpenF1Client, _RateLimiter, RequestStats, stats, valid_audio
from f1radio.exceptions import APIError

AUDIO_URL = "https://livetiming.formula1.com/static/2026/practice/TeamRadio/mock.mp3"
FAKE_FRAMES = (bytes.fromhex("fffb9000") + bytes(413)) * 3


class TestRateLimiter:
    def test_creates_without_error(self):
        limiter = _RateLimiter(max_rps=10, max_rpm=100)
        limiter.wait()  # Should not raise


class TestRequestStats:
    def test_tracks_api_calls(self):
        s = RequestStats()
        s.log_api_call()
        s.log_api_call()
        assert s.api_calls == 2

    def test_tracks_cache_hits(self):
        s = RequestStats()
        s.log_cache_hit()
        assert s.cache_hits == 1

    def test_tracks_rate_limited(self):
        s = RequestStats()
        s.log_rate_limited()
        assert s.rate_limited == 1

    def test_summary(self):
        s = RequestStats()
        s.log_api_call()
        summary = s.summary()
        assert "API calls: 1" in summary

    def test_reset(self):
        s = RequestStats()
        s.log_api_call()
        s.log_error()
        s.reset()
        assert s.api_calls == 0
        assert s.errors == 0


class TestOpenF1Client:
    @patch("f1radio.client.requests.Session")
    def test_get_sessions(self, mock_session_cls):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = [{"session_key": 9158}]
        mock_response.headers = {}
        mock_response.content = b'[{"session_key": 9158}]'

        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_session_cls.return_value = mock_session

        client = OpenF1Client()
        client._session = mock_session

        result = client.get_sessions(year=2023)
        assert len(result) == 1
        assert result[0]["session_key"] == 9158

    @patch("f1radio.client.requests.Session")
    def test_404_returns_empty(self, mock_session_cls):
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_response.text = '{"detail":"No results found."}'
        mock_response.headers = {}
        mock_response.content = b"Not found"

        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_session_cls.return_value = mock_session

        client = OpenF1Client()
        client._session = mock_session

        result = client.get_team_radio(session_key=99999)
        assert result == []

    @patch("f1radio.client.requests.Session")
    def test_get_team_radio(self, mock_session_cls):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = [
            {"driver_number": 1, "recording_url": "https://example.com/test.mp3"}
        ]
        mock_response.headers = {}
        mock_response.content = b'[{"driver_number": 1}]'

        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_session_cls.return_value = mock_session

        client = OpenF1Client()
        client._session = mock_session

        result = client.get_team_radio(session_key=9158)
        assert len(result) == 1
        assert result[0]["driver_number"] == 1

    @patch("f1radio.client.requests.Session")
    def test_etag_304_returns_cached(self, mock_session_cls):
        """Test that ETag conditional requests return cached data on 304."""
        mock_response_200 = MagicMock()
        mock_response_200.status_code = 200
        mock_response_200.json.return_value = [{"data": "test"}]
        mock_response_200.headers = {"ETag": '"abc123"', "Last-Modified": "Thu, 01 Jan 2024"}
        mock_response_200.content = b'[{"data": "test"}]'

        mock_response_304 = MagicMock()
        mock_response_304.status_code = 304
        mock_response_304.headers = {}
        mock_response_304.content = b""

        mock_session = MagicMock()
        mock_session.get.side_effect = [mock_response_200, mock_response_304]
        mock_session_cls.return_value = mock_session

        client = OpenF1Client()
        client._session = mock_session

        # First call — 200, stores ETag
        result1 = client.get_drivers(session_key=9158)
        assert result1 == [{"data": "test"}]

        # Second call — 304, returns cached
        result2 = client.get_drivers(session_key=9158)
        assert result2 == [{"data": "test"}]

    @patch("f1radio.client.requests.Session")
    def test_circuit_breaker_on_429(self, mock_session_cls):
        """Test that 3 consecutive 429s triggers circuit breaker."""
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.headers = {}
        mock_response.text = "Too many requests"
        mock_response.content = b"Too many requests"

        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_session_cls.return_value = mock_session

        client = OpenF1Client(max_retries=5)  # More retries than circuit breaker limit
        client._session = mock_session

        with patch("f1radio.client.time.sleep"), pytest.raises(APIError) as failure:
            client.get_drivers(session_key=9158)
        assert failure.value.status_code == 429
        assert mock_session.get.call_count == 3

    @patch("f1radio.client.requests.Session")
    def test_download_file(self, mock_session_cls, tmp_path):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.headers = {}
        mock_response.iter_content.return_value = [FAKE_FRAMES]

        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_session_cls.return_value = mock_session

        client = OpenF1Client()
        client._session = mock_session

        dest = str(tmp_path / "test.mp3")
        result = client.download_file(AUDIO_URL, dest)
        assert result is True
        assert valid_audio(dest)

    def test_context_manager(self):
        with OpenF1Client() as client:
            assert client is not None

    def test_global_stats_accessible(self):
        """Test that the global stats object is accessible."""
        assert hasattr(stats, "api_calls")
        assert hasattr(stats, "summary")


@pytest.mark.parametrize("code", [401, 403, 404, 500, 503])
def test_failed_endpoint_is_not_empty_data(code):
    with OpenF1Client(max_retries=0) as client:
        with patch.object(client._session, "get", return_value=MagicMock(
            status_code=code, text="provider unavailable"
        )), patch.object(client._rate_limiter, "wait"):
            with pytest.raises(APIError) as failure:
                client.get_team_radio(1)
        assert failure.value.status_code == code


@pytest.mark.parametrize("bad", [b"error", b"ID3", b"<html/>", FAKE_FRAMES[:-2], b""])
def test_bad_refresh_preserves_playable_file(tmp_path, bad):
    dest = tmp_path / "old.mp3"
    dest.write_bytes(FAKE_FRAMES)
    with OpenF1Client() as client:
        resp = MagicMock(status_code=200, headers={})
        resp.iter_content.return_value = [bad]
        with patch.object(client._session, "get", return_value=resp):
            assert not client.download_file(AUDIO_URL, str(dest))
    assert dest.read_bytes() == FAKE_FRAMES
    assert list(tmp_path.iterdir()) == [dest]


def test_decline_non_provider_audio_without_network(tmp_path):
    with OpenF1Client() as client, patch.object(client._session, "get") as get:
        assert not client.download_file("https://example.org/file.mp3", str(tmp_path / "m.mp3"))
        get.assert_not_called()


def test_invalid_response_shape():
    with OpenF1Client() as client, patch.object(client._session, "get") as get:
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"detail": "upstream unavailable"}
        with pytest.raises(APIError):
            client.get_team_radio(555)


@pytest.mark.parametrize("response", [401, 403, 429])
def test_denied_media_stops_pending_downloads(tmp_path, response):
    from f1radio.cache import CacheManager
    mirror = "https://f1archive.org/media/radio/2024/canadian/race/457.mp3"
    with OpenF1Client() as client, patch("f1radio.archive._limiter.wait"):
        def denied(url, **kwargs):
            return MagicMock(status_code=response if url == mirror else 404)

        with patch.object(client._session, "get", side_effect=denied) as get:
            downloads = [(AUDIO_URL, str(tmp_path / f"{i}.mp3")) for i in range(12)]
            assert CacheManager(client).download_all_mp3s(
                downloads, verbose=False, mirrors={AUDIO_URL: mirror},
            ) == 0
            assert 1 <= sum(call.args[0] == mirror for call in get.call_args_list) <= 4
            assert get.call_count <= 8  # Up to four workers already in flight.
            assert not client.download_file(AUDIO_URL, str(tmp_path / "more.mp3"))
            assert not list(tmp_path.iterdir())


def test_mirror_only_on_missing_original(tmp_path):
    mirror = "https://f1archive.org/media/radio/2024/canadian/race/457.mp3"
    with OpenF1Client() as client, patch("f1radio.archive._limiter.wait"):
        resp = MagicMock(status_code=200, headers={})
        resp.iter_content.return_value = [FAKE_FRAMES]
        dest = tmp_path / "restored.mp3"
        with patch.object(client._session, "get", side_effect=[MagicMock(status_code=404), resp]) as get:
            assert client.download_file(AUDIO_URL, str(dest), mirror=mirror)
            assert [c.args[0] for c in get.call_args_list] == [AUDIO_URL, mirror]
            assert all(c.kwargs["allow_redirects"] is False for c in get.call_args_list)
            assert dest.read_bytes() == FAKE_FRAMES
        with patch.object(client._session, "get", return_value=MagicMock(status_code=404)) as get:
            assert not client.download_file(AUDIO_URL, str(dest), mirror=mirror+"?bad=1")
            assert get.call_count == 1
            assert dest.read_bytes() == FAKE_FRAMES
