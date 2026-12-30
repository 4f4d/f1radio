"""Smoke-test the installed distribution outside the checkout, without network."""

import argparse
import json
import subprocess
import sys
import sysconfig
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory

import f1radio


def check(expected):
    dist = distribution("f1radio")
    imported = Path(f1radio.__file__).resolve()
    packaged = dist.locate_file("f1radio/__init__.py").resolve()
    if imported != packaged:
        raise SystemExit(f"Imported {imported} instead of installed package {packaged}")
    if not (dist.version == expected == f1radio.__version__):
        raise SystemExit("Installed metadata and module must match the requested version")
    name = "f1radio.exe" if sys.platform == "win32" else "f1radio"
    command = str(Path(sysconfig.get_path("scripts")) / name)

    with TemporaryDirectory() as folder:
        def cli(*args):
            return subprocess.check_output(
                [command, *args], cwd=folder, encoding="utf-8",
            ).strip()

        if cli("--version") != f"f1radio {expected}":
            raise SystemExit("CLI version mismatch")
        path = Path(folder) / "marker file.json"
        path.write_text(json.dumps({
            "year": 2026, "race": "Example Grand Prix", "session_type": "Race",
            "clips": [
                {"driver": "ABC", "date": "2026-06-01T13:00:00Z"},
                {"driver": "ABC", "date": "2026-06-01T13:00:00Z"},
                {"driver": "XYZ", "date": "2026-06-01T13:01:00Z"},
            ],
        }), encoding="utf-8")
        output = cli("timeline", str(path), "--at", "2026-06-01T13:00:00Z")
        if "ABC" not in output or "XYZ" in output:
            raise SystemExit("Installed CLI did not respect the replay timestamp")
        batch = json.loads(cli("timeline", str(path), "--at", "2026-06-01T13:00:00Z", "--jsonl"))
        if len({marker["clip_id"] for marker in batch["markers"]}) != 2:
            raise SystemExit("Equal-time markers lost their identities")
        if json.loads(cli("schema", "radio_batch")) != f1radio.json_schema("radio_batch"):
            raise SystemExit("Installed JSON schema mismatch")
        if json.loads(cli("schema", "--wire-version", "2")) != f1radio.json_schema(version=2):
            raise SystemExit("Installed ranked schema mismatch")
        ranked = json.loads(cli("search", "box", "--semantic", "--offline", "--library", folder, "--json"))
        if ranked["kind"] != "ranked_results" or ranked["hits"] or ranked["schema_version"] != 2:
            raise SystemExit("Empty local ranked search returned unexpected results")
        if "--year" not in cli("studio", "--help"):
            raise SystemExit("Missing Studio CLI options")
        web = imported.parent / "web"
        required = ("studio.html", "replay.html", "session.js", "studio.js", "replay.js",
                    "app.css", "app.js", "style.css", "theme.js", "assets/font.css", "assets/OFL.txt")
        if any(not (web / file).is_file() for file in required):
            raise SystemExit("Missing Studio web assets")
        if any(p.suffix.lower() in {".mp3", ".mp4"} for p in web.rglob("*")):
            raise SystemExit("Unexpected media in the local workspace")
        tour = cli("demo")
        if "Lift and coast through six." not in tour or "5 fictional calls" not in tour:
            raise SystemExit("Installed offline demo mismatch")
        cli("demo", "--output", "radio-demo")
        saved = Path(folder) / "radio-demo"
        cues = f1radio.parse_subtitles((saved / "fuel.srt").read_text(encoding="utf-8"), "srt")
        if len(cues) != 2 or [cue.start for cue in cues] != [0, 2.5]:
            raise SystemExit("Unexpected demo subtitle timings")
        if len(f1radio.Project.from_file(saved / "fuel.json").entries) != 2:
            raise SystemExit("Unexpected demo project")
    print(f"Passed installed package, CLI, schema, timeline and demo checks for {expected}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="Expected release version, without a v prefix")
    check(parser.parse_args().version)
