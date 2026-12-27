# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Tests for f1radio.cache."""

import json
import os
import time
import pytest
from unittest.mock import Mock

from f1radio.cache import CacheManager, _sanitize_name


class TestSanitizeName:
    def test_basic(self):
        assert _sanitize_name("Italian Grand Prix") == "italian_grand_prix"

    def test_special_chars(self):
        assert _sanitize_name("Spa-Francorchamps") == "spa-francorchamps"

    def test_numbers(self):
        assert _sanitize_name("Race 2024") == "race_2024"


class TestCacheManager:
    def test_is_cached_false(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path

        mgr = CacheManager()
        assert mgr.is_cached(2023, "Monza", "Race") is False

        cache._cache_dir = original

    def test_save_and_load_context(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path

        mgr = CacheManager()
        data = [{"key": "value"}, {"key": "value2"}]
        mgr.save_context(2023, "Monza", "Race", "position", data)

        loaded = mgr.load_context(2023, "Monza", "Race", "position")
        assert loaded == data

        cache._cache_dir = original

    def test_save_and_load_metadata(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path

        mgr = CacheManager()
        meta = {"session_key": 9158, "year": 2023}
        mgr.save_metadata(2023, "Monza", "Race", meta)

        loaded = mgr.load_metadata(2023, "Monza", "Race")
        assert loaded["session_key"] == 9158
        assert mgr.is_cached(2023, "Monza", "Race") is True

        cache._cache_dir = original

    def test_clear_cache(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path

        mgr = CacheManager()
        mgr.save_context(2023, "Monza", "Race", "test", [{"a": 1}])
        mgr.save_metadata(2023, "Monza", "Race", {"key": 1})

        count = mgr.clear_cache()
        assert count >= 1
        assert mgr.is_cached(2023, "Monza", "Race") is False

        cache._cache_dir = original

    def test_cache_info(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path

        mgr = CacheManager()
        mgr.save_metadata(2023, "Monza", "Race", {"key": 1})

        info = mgr.cache_info()
        assert "sessions" in info
        assert "total_size_mb" in info
        assert len(info["sessions"]) >= 1

        cache._cache_dir = original

    def test_load_context_missing(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path

        mgr = CacheManager()
        result = mgr.load_context(2023, "Nonexistent", "Race", "position")
        assert result is None

        cache._cache_dir = original

    def test_session_key_isolates_same_race_name(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            one = CacheManager(session_key=11286)
            two = CacheManager(session_key=11291)
            one.save_context(2026, "Canadian Grand Prix", "Race", "team_radio", [{"session_key": 11286}])
            assert one.load_context(2026, "Canadian Grand Prix", "Race", "team_radio") == [{"session_key": 11286}]
            assert two.load_context(2026, "Canadian Grand Prix", "Race", "team_radio") is None
            assert one.get_cache_path(2026, "Canadian Grand Prix", "Race") != two.get_cache_path(2026, "Canadian Grand Prix", "Race")
        finally:
            cache._cache_dir = original

    def test_cache_refuses_nonempty_unowned_root_and_keeps_neighbor(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        (tmp_path / "important.txt").write_text("keep")
        try:
            with pytest.raises(Exception, match="not owned by f1radio"):
                CacheManager().save_context(2026, "Monza", "Race", "position", [])
            assert (tmp_path / "important.txt").read_text() == "keep"
            assert list(tmp_path.iterdir()) == [tmp_path / "important.txt"]
        finally:
            cache._cache_dir = original

    def test_context_symlink_is_not_read_or_followed_for_write(self, tmp_path):
        from f1radio import cache
        from f1radio.exceptions import CacheError
        original = cache._cache_dir
        cache._cache_dir = tmp_path / "cache"
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "position.json").write_text('[{"unsafe": true}]')
        try:
            manager = CacheManager()
            manager.save_metadata(2026, "Monza", "Race", {"year": 2026})
            session = manager.get_cache_path(2026, "Monza", "Race")
            (session / "context").symlink_to(outside, target_is_directory=True)
            assert manager.load_context(2026, "Monza", "Race", "position") is None
            with pytest.raises(CacheError, match="symlink context directory"):
                manager.save_context(2026, "Monza", "Race", "position", [{"unsafe": False}])
            assert json.loads((outside / "position.json").read_text()) == [{"unsafe": True}]
        finally:
            cache._cache_dir = original

    def test_malformed_markers_are_not_trusted(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            tmp_path.mkdir(exist_ok=True)
            (tmp_path / cache.ROOT_MARKER).write_text("[]")
            manager = CacheManager()
            assert manager.iter_metadata() == []
            with pytest.raises(Exception, match="not owned by f1radio"):
                manager.save_metadata(2026, "Monza", "Race", {})
        finally:
            cache._cache_dir = original

    def test_metadata_symlink_is_neither_cached_nor_loaded(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path / "cache"
        outside = tmp_path / "outside.json"
        outside.write_text('{"session_key": 1}')
        try:
            manager = CacheManager()
            manager.save_context(2026, "Monza", "Race", "position", [])
            session = manager.get_cache_path(2026, "Monza", "Race")
            (session / "metadata.json").symlink_to(outside)
            assert not manager.is_cached(2026, "Monza", "Race")
            assert manager.load_metadata(2026, "Monza", "Race") is None
            assert json.loads(outside.read_text()) == {"session_key": 1}
        finally:
            cache._cache_dir = original

    def test_default_cache_is_outside_installed_package(self):
        from f1radio.cache import _default_cache_dir
        assert ".cache" not in _default_cache_dir().parts[-1:]
        assert "site-packages" not in str(_default_cache_dir())
        assert "f1radio" in _default_cache_dir().parts

    def test_clear_cache_rejects_partial_selector_and_preserves_foreign_content(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            manager = CacheManager()
            manager.save_metadata(2026, "Monza", "Race", {"year": 2026, "race": "Monza", "session_type": "Race"})
            foreign = tmp_path / "outside.txt"
            foreign.write_text("untouched")
            with pytest.raises(ValueError, match="provided together"):
                manager.clear_cache(year=2026)
            assert foreign.read_text() == "untouched"
            assert manager.is_cached(2026, "Monza", "Race")
            assert manager.clear_cache(year=2026, race="Monza", session_type="Race") == 1
            assert foreign.read_text() == "untouched"
            assert manager.clear_cache() == 0
        finally:
            cache._cache_dir = original

    def test_cleanup_only_removes_owned_session(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            manager = CacheManager(max_age_days=1)
            manager.save_metadata(2026, "Monza", "Race", {"year": 2026, "race": "Monza", "session_type": "Race"})
            owned = manager.get_cache_path(2026, "Monza", "Race")
            (owned / ".last_accessed").write_text("1")
            os.utime(owned / ".last_accessed", (1, 1))
            foreign = tmp_path / "someone-elses-data"
            foreign.mkdir()
            (foreign / "precious.txt").write_text("keep")
            os.utime(foreign, (1, 1))
            assert manager.cleanup_stale() == 1
            assert not owned.exists()
            assert (foreign / "precious.txt").read_text() == "keep"
        finally:
            cache._cache_dir = original

    def test_empty_cache_entry_expires_but_offline_can_read_it(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            manager = CacheManager()
            manager.save_context(2026, "Monza", "Race", "team_radio", [])
            path = manager.get_cache_path(2026, "Monza", "Race") / "context" / "team_radio.json"
            old = time.time() - cache.EMPTY_CACHE_TTL_SECONDS - 1
            os.utime(path, (old, old))
            assert manager.load_context(2026, "Monza", "Race", "team_radio") is None
            access = manager.get_cache_path(2026, "Monza", "Race") / ".last_accessed"
            access.write_text("123")
            assert CacheManager(offline=True).load_context(2026, "Monza", "Race", "team_radio") == []
            assert access.read_text() == "123"
        finally:
            cache._cache_dir = original

    def test_read_metadata_does_not_create_or_touch_cache(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            manager = CacheManager()
            assert manager.iter_metadata() == []
            assert list(tmp_path.iterdir()) == []
        finally:
            cache._cache_dir = original

    def test_keyed_clear_uses_metadata_alias(self, tmp_path):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            manager = CacheManager(session_key=11291)
            manager.save_metadata(2026, "Canadian Grand Prix", "Race", {
                "session_key": 11291, "year": 2026, "race": "Canadian Grand Prix", "session_type": "Race",
            })
            assert CacheManager().clear_cache(year=2026, race="Canadian Grand Prix", session_type="Race") == 1
        finally:
            cache._cache_dir = original

    def test_audio_download_cache_requires_validation_and_force_refresh(self, tmp_path, monkeypatch):
        from f1radio import cache
        original = cache._cache_dir
        cache._cache_dir = tmp_path
        try:
            client = Mock()
            client.download_file.return_value = True
            manager = CacheManager(client)
            dest = tmp_path / "clip.mp3"
            dest.write_bytes(b"truncated")
            monkeypatch.setattr(manager, "_valid_audio", lambda path: path.read_bytes() == b"valid")
            assert manager.download_mp3("https://example.test/clip", str(dest))
            assert client.download_file.call_count == 1
            dest.write_bytes(b"valid")
            assert manager.download_mp3("https://example.test/clip", str(dest))
            assert client.download_file.call_count == 1
            assert manager.download_mp3("https://example.test/clip", str(dest), force_refresh=True)
            assert client.download_file.call_count == 2
        finally:
            cache._cache_dir = original

    def test_audio_path_collision_is_rejected(self, tmp_path):
        manager = CacheManager()
        with pytest.raises(Exception, match="same cache path"):
            manager.download_all_mp3s([
                ("https://example.test/a.mp3", str(tmp_path / "same.mp3")),
                ("https://example.test/b.mp3", str(tmp_path / "same.mp3")),
            ], verbose=False)
