"""Try seeking and rewinding a fictional session without network or audio."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from f1radio import RadioTimeline


def main():
    # The second timestamp is two seconds after the first, across UTC midnight.
    data = {
        "year": 2026,
        "race": "Example Grand Prix",
        "session_type": "Race",
        "clips": [
            {"driver": "ABC", "date": "2026-06-01T23:59:59Z", "lap": 2},
            {"driver": "XYZ", "date": "2026-06-02T02:00:01+02:00", "lap": 3},
        ],
    }
    with TemporaryDirectory() as folder:
        path = Path(folder) / "radio.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        timeline = RadioTimeline.from_file(path)

        origin = datetime(2026, 6, 1, 23, 59, 58, tzinfo=timezone.utc)
        for seconds in (0, 1, 3, 1):
            now = origin + timedelta(seconds=seconds)
            visible = [clip.driver for clip in timeline.visible_at(now)]
            print(f"{seconds}s  {', '.join(visible) or 'No markers yet'}")


if __name__ == "__main__":
    main()
