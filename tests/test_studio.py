"""Local Studio server stays on loopback and serves only explicit resources."""
import json
import hashlib
import threading
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import f1radio
from f1radio import studio


class _Server:
    def __init__(self, monkeypatch):
        self.temp = tempfile.TemporaryDirectory()
        monkeypatch.setattr("f1radio.cache._cache_dir", Path(self.temp.name))
        monkeypatch.setattr(studio, "valid_audio", lambda _path: True)

    def __enter__(self):
        self.token = "a" * 32
        self.audio = Path(self.temp.name) / "unused.mp3"
        self.audio.write_bytes(b"0123456789")
        self.web_root = Path(__file__).resolve().parents[1] / "site"
        self.session = {"year": None, "race": "Local", "session_type": "Race",
                        "replay_origin": None, "clips": []}
        self.media = [self.audio]
        self.server = studio._Server(("127.0.0.1", 0), studio._Handler, self.web_root,
                                     self.token, self.session, self.media)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:{}/s/{}/".format(
            self.server.server_port, self.token)
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.audio.unlink(missing_ok=True)
        self.temp.cleanup()

    def get(self, path, headers=None):
        request = urllib.request.Request(self.base + path, headers=headers or {})
        return urllib.request.urlopen(request, timeout=3)


def test_server_reads_capability_paths_and_applies_security_headers(monkeypatch):
    with _Server(monkeypatch) as local:
        response = local.get("session.json")
        assert json.load(response)["clips"] == []
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert local.get("").read() == local.get("studio.html").read()
        request = urllib.request.Request(local.base + "session.json", method="HEAD")
        with urllib.request.urlopen(request, timeout=3) as head:
            assert int(head.headers["Content-Length"]) > 0
            assert head.read() == b""


def test_server_rejects_wrong_token_traversal_and_undeclared_paths(monkeypatch):
    with _Server(monkeypatch) as local:
        for path in ("../session.json", "data/westhaven/calls.json", "media/9.mp3",
                     "media/0.mp3/extra", "assets/font.css/../../../../README.md"):
            with pytest.raises(urllib.error.HTTPError) as error:
                local.get(path)
            assert error.value.code == 404
        request = urllib.request.Request(
            local.base.replace(local.token, "b" * 32) + "studio.html")
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=3)
        assert error.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as error:
            local.get("studio.html", {"Origin": "https://attacker.invalid"})
        assert error.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(urllib.request.Request(
                local.base + "session.json", method="POST"), timeout=3)
        assert error.value.code == 405


def test_media_is_only_validated_local_data_with_bounded_byte_ranges(monkeypatch):
    monkeypatch.setattr(studio, "valid_audio", lambda _path: True)
    with _Server(monkeypatch) as local:
        response = local.get("media/0.mp3", {"Range": "bytes=2-5"})
        assert response.status == 206
        assert response.read() == b"2345"
        assert response.headers["Content-Range"] == "bytes 2-5/10"
        with pytest.raises(urllib.error.HTTPError) as error:
            local.get("media/0.mp3", {"Range": "bytes=80-100"})
        assert error.value.code == 416


def test_session_load_is_metadata_only_unless_audio_was_explicitly_requested(monkeypatch):
    calls = []
    loaded_clip = SimpleNamespace(
        driver="NOR", driver_number=4, date="2025-03-16T03:16:04+00:00",
        time="03:16:04", local_path=None, timing_basis="published", lap=6,
        context=SimpleNamespace(position=1, compound="MEDIUM", gap_to_leader="2.1",
                                events=["VSC"], pit_stops=[], overtakes=[]), note=None,
        segment=None)

    def load(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(year=args[0], race=args[1], session_type=args[2],
                               clips=[loaded_clip])

    monkeypatch.setattr(f1radio, "load", load)
    args = SimpleNamespace(file=None, year=2025, race="Australia", session="R",
                           source="merged", offline=False, download_audio=False, driver=None)
    payload, media = studio._session_data(args)
    assert calls[0][1]["audio"] is False
    assert payload["clips"][0]["driver"] == "NOR"
    assert payload["clips"][0]["position"] == 1
    assert payload["clips"][0]["local_path"] is None
    assert payload["clips"][0]["src"] is None
    assert payload["clips"][0]["duration_seconds"] == 0
    assert payload["clips"][0]["lap_number"] is None
    assert payload["clips"][0]["pit_stops"] == []
    assert payload["clips"][0]["overtakes"] == []
    assert payload["server"] is True
    assert media == []

    args.download_audio = True
    studio._session_data(args)
    assert calls[1][1]["audio"] is True
    downloaded = []
    loaded_clip.audio_available = False
    loaded_clip.download = lambda: downloaded.append("NOR")
    args.driver = "NOR"
    studio._session_data(args)
    assert calls[-1][1]["audio"] is False
    assert downloaded == ["NOR"]
    args.driver = "PIA"
    with pytest.raises(ValueError, match="No calls"):
        studio._session_data(args)
    assert downloaded == ["NOR"]


def test_no_selection_never_contacts_a_provider():
    args = SimpleNamespace(file=None, year=None, race=None, session="R", source="merged",
                           offline=False, download_audio=False, driver=None, cache=None)
    payload, media = studio._session_data(args)
    assert payload == {"year": None, "race": "Local recordings", "session_type": "Race",
                       "replay_origin": None, "clips": [], "server": True}
    assert media == []


def test_selected_race_replay_cache_is_imported_read_only_with_saved_metadata(
        monkeypatch, tmp_path):
    name = "TEST44_44_20210328_180000.mp3"
    audio = (bytes.fromhex("fffb9000") + bytes(413)) * 3
    session = tmp_path / "Race"
    clips = session / "clips"
    clips.mkdir(parents=True)
    (clips / name).write_bytes(audio)
    index = {"year": 2021, "event_name": "Bahrain Grand Prix", "session_type": "Race",
             "clips": [{"filename": name, "driver_number": "44", "driver_code": "HAM",
                        "session_time_s": -7000, "downloaded": True}]}
    index_path = session / "radio_index.json"
    index_path.write_text(json.dumps(index))
    original = index_path.read_bytes()
    metadata_path = tmp_path / "radio.json"
    metadata_path.write_text(json.dumps({
        "year": 2021, "race": "Bahrain Grand Prix", "session_type": "Race",
        "clips": [{"filename": name, "driver_number": "44", "driver": "HAM",
                   "date": "2021-03-28T15:00:00Z", "bytes": len(audio)}],
    }))
    monkeypatch.setattr(studio, "valid_audio", lambda _path: True)
    args = SimpleNamespace(
        cache=str(session), metadata=str(metadata_path), f1archive=False,
        utc_offset=None, origin=None, end=None,
    )
    timeline = studio._read_cache_timeline(args)
    assert index_path.read_bytes() == original
    assert len(timeline.clips) == 1
    assert timeline.clips[0].driver == "HAM"
    assert timeline.clips[0].local_path == str((clips / name).resolve())
    assert hashlib.sha256(Path(timeline.clips[0].local_path).read_bytes()).hexdigest() \
        == hashlib.sha256(audio).hexdigest()
    assert timeline.clips[0].playback_source() is not None

@pytest.mark.parametrize("options, message", [
    ({"year": 2025}, "--race"),
    ({"race": "Australia"}, "--year"),
    ({"file": "local.json", "download_audio": True}, "--download-audio"),
    ({"cache": "folder", "offline": True, "f1archive": True}, "--offline"),
    ({"cache": "folder", "file": "local.json"}, "--cache"),
    ({"origin": "2025-03-16T03:00:00Z"}, "--cache"),
])
def test_conflicting_flags_fail_before_serving_or_fetching(options, message, monkeypatch):
    def unexpected(*args):
        pytest.fail("Invalid options must fail before reading a session")
    monkeypatch.setattr(studio, "_session_data", unexpected)
    with pytest.raises(ValueError, match=message):
        studio.serve(SimpleNamespace(**options))


def test_offline_and_download_do_not_contact_providers(monkeypatch):
    monkeypatch.setattr(f1radio, "load", lambda *a, **kw: pytest.fail("Unexpected provider lookup"))
    with pytest.raises(ValueError, match="--offline"):
        studio._session_data(SimpleNamespace(year=2025, race="Australia", offline=True, download_audio=True))


def test_unavailable_playback_source_cannot_fall_back_to_a_path(monkeypatch):
    clip = SimpleNamespace(driver="NOR", date="2025-03-16T03:16:04Z",
                           local_path="/unused.mp3", playback_source=lambda: None)
    session = SimpleNamespace(year=2025, race="Australia", session_type="R", clips=[clip])
    monkeypatch.setattr(f1radio, "load", lambda *a, **kw: session)
    args = SimpleNamespace(year=2025, race="Australia", session="R", source="merged",
                           offline=True, download_audio=False, driver=None)
    data, media = studio._session_data(args)
    assert media == []
    assert data["clips"][0]["src"] is None
    assert "unused.mp3" not in json.dumps(data)
