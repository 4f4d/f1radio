# Edit a shortlist offline

Use a project to put radio clips in a chosen order, repeat a pick or combine
sessions. The original timeline stays chronological. Every edit saves a new
JSON file and leaves the MP3s untouched.

## In the terminal browser

In a log, press Space to mark rows and **a** to append them in timeline
order. With no marks, **a** adds the current clip. Marks survive filters
and stay selected after adding. Press **u** in the log to clear them.
Lap-only bookmarks stay outside the project. You can open another session
and keep adding picks to the same project.

Press **c** to see the order. Use the arrow keys to select a pick,
**u** or **d** to move it, and **x** to remove it. Press **s** to save to
a new JSON file, **o** to open a project or Esc to return. The CLI below
can add notes and trims to that same file in a new copy.

## Start with two local timelines

Run `f1radio timeline race.json` to see the numbered rows. Row numbers start at
1. The first command below puts the third clip first and repeats it at the end.
The next command adds a clip from qualifying.

```sh
f1radio project create --title "Last laps" --timeline race.json \
  --pick 3 --pick 1 --pick 3 -o draft.json
f1radio project append draft.json --timeline qualifying.json --pick 1 -o longer.json
f1radio project inspect longer.json
```

You can also create an empty draft with just `--title` and `-o`. After picking
clips, refer to **project rows** when editing or playing. Change the second use
of clip 3 independently of the first.

```sh
f1radio project edit longer.json --row 3 --note "Repeat after qualifying" \
  --tag finish --tag reprise --favourite -o marked.json
f1radio project reorder marked.json 1 2 4 3 -o cut.json
f1radio project remove cut.json 2 -o shorter.json
```

Use `edit --title` to rename the project. Repeated `--tag` options replace the
tags on a row. Use `--clear-tags`, `--no-favourite`, `--note ""` or
`--clear-trim` to remove individual edits.

### Trim in media seconds

For a source segment running from 31 to 35 seconds, use
`--trim 32:34` to play two seconds beginning 32 seconds into the file.
The original date, timing basis and source bounds stay intact. The end is
exclusive. A trim must last at least one millisecond and fit inside the
original segment. For a standalone MP3, the duration is checked when known
and checked again against the local file during resolution. A marker without
audio can carry a proposed trim. Playback requires a matching file.

## Check local media

```sh
f1radio project resolve cut.json --timeline race.json --timeline qualifying.json
f1radio project resolve cut.json --timeline race.json --no-cache --json
f1radio project resolve cut.json --timeline race.json --play 1
```

Supply trusted timelines with local bindings. The resolver also checks owned
cache sessions identified by the picks unless you give `--no-cache`. It never
downloads recordings. Only `--play N` starts playback. Standalone clips use
the playback extra. Segments and trims require `ffplay` on PATH.

| Status | What to do |
| --- | --- |
| `ready` | One validated local path fits the pick. |
| `missing` | Supply a timeline with the corresponding media or restore your cache. |
| `ambiguous` | Multiple paths match. Narrow the supplied sources or use `--no-cache`. |
| `mismatched` | Check the recording edition, validity and source bounds. |

Exact clip IDs take priority. When saved, a fingerprint and duration must
also agree. If the ID has no usable match, the resolver can use an exact
SHA-256 match from the trusted sources. A bounded pick still needs a trusted
segment covering the original interval. A driver, timestamp or filename
alone never selects an MP3.

`inspect --json` returns the portable project. `resolve --json` returns a
report with `kind` set to `project_resolution` and a `status` on each entry.
Both omit playback paths. Review titles, tags, race labels and notes before
sharing. Keep personal details and file references out of free text.
Project JSON uses schema version 1 and has an 8 MiB limit. Opening a project
reads only its metadata.

## Python

```python
from dataclasses import replace

from f1radio import Project, RadioTimeline

race = RadioTimeline.from_file("race.json")
project = Project("Last laps")
project.add(race, race.clips[2], tags=["finish"], favourite=True)
project.add(race, race.clips[2], note="Reprise")
project.entries[1] = replace(project.entries[1], tags=("repeat",))
project.save("edits.json")

reopened = Project.from_file("edits.json")
for result in reopened.resolve([race], use_cache=False):
    source = result.source
    if source is not None:
        # Pass source.path privately to a local player with source.start and source.end.
        # An end of None means the entire standalone clip.
        print(result.entry.driver, source.start, source.end)
    else:
        print(result.entry.driver, result.status)
```

Python list indices start at zero. Use `entries.pop()`, `insert()` or
assignment to edit the list. Entries are immutable. Use `dataclasses.replace`
for per-pick changes, including `trim=Segment(start, end)`. Check
`result.source` just before playback. It returns `None` if the resolved file
has since changed. Resolve again after replacing local files.
