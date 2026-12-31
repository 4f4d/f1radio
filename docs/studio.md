# Run Studio on your computer

The local browser workspace is included in f1radio 2.2.0 and later. Start it from
a terminal. The server binds to IPv4 loopback, asks the browser to open a
temporary capability URL and exits when you press **Ctrl+C**.

```sh
python -m pip install f1radio
f1radio studio
```

Without a selected race, the workspace opens as an empty local project. Use
the file chooser to select MP3 files, optionally with their JSON timeline. The
browser reads those files directly. Audio does not pass through the local
server or leave your device.

## Edit and replay

Select calls and choose **Add selected**. Drag the waveform handles or enter
in and out points in seconds. Edit the captions, then use **Save project** to
keep the cut. Reopen the source session before loading the project. Project
files contain text and clip identifiers, so inspect them before sharing.
Export captions as SRT or WebVTT, or send the cut to another tool as CSV,
JSON, a CMX edit list or Final Cut Pro 7 XML. The interchange files use 30 fps.
Relink the original audio in your editor.

Replay follows timestamps, with a relative clock for untimed MP3s. **Gap
speed** changes the time between calls. Compare two drivers or show upcoming
messages when the session supports it. Timing corrections are separate JSON
files that apply to the same source session. They do not rewrite the originals.
The circuit illustration follows elapsed time and does not show measured car
positions.

The file picker accepts up to 180 recordings and 256 MiB per import.
**Remember on this device** stores one session in this browser. **Forget saved
session** removes that saved copy. Browser storage is specific to the site
address, including the port. Save a project file before stopping the server.

## Open a cached timeline

Choose a timeline file that you trust. Its referenced MP3 files must be beside
it, in the timeline's own directory, and pass f1radio's validation.

```sh
f1radio studio --file replay.json
```

The server publishes only the selected timeline's local MP3s. It refuses
symbolic links, non-MP3 files, invalid audio and paths outside the timeline
directory or the f1radio cache. It never serves an arbitrary path supplied by
the browser. For segmented recordings, select the source MP3 and timeline
together in the browser. The server does not expose a whole private recording
to play a segment.

## Select a race

The command can load the session and context from an available source. Metadata
lookup may contact that source. It uses the normal f1radio cache. This default
does not download recordings. Add `--offline` to read existing cache only.

```sh
f1radio studio --year 2025 --race Australia --source merged --driver NOR
```

To authorize recordings for that selected session, explicitly add
`--download-audio`. Check each provider's current access and data terms before
using or sharing its results. This retrieves audio for the selected session.
Add `--driver NOR` to request recordings for Norris only. If a provider refuses
a request, Studio stops downloading and keeps the available metadata.

```sh
f1radio studio --year 2025 --race Australia --source merged --download-audio
f1radio studio --year 2025 --race Australia --source merged --offline
```

Use `--session Q` for qualifying. The supported sources are `openf1`,
`f1archive` and `merged`.

## Open a Race Replay cache

Point `--cache` at a single Race Replay session folder or its
`radio_index.json`. Studio applies the same checks as `import-cache` in memory.
It reads indexed recordings in place and leaves the original cache intact. For ambiguous or untimed
files, supply saved metadata or explicitly opt into F1Archive lookup.

```sh
f1radio studio --cache /path/to/session --f1archive
f1radio studio --cache /path/to/session --metadata /path/to/radio.json
```

The `--f1archive` option retrieves metadata only. Add `--offline` with a
saved `--metadata` file to keep timing recovery offline. Supply `--origin`
and optionally `--end` when the session cache needs a replay-window clock.
Use `--no-browser` to print the local address without launching a browser.

## Offline transcription

Install Whisper and its open-source dependencies separately. Provide a local
model directory. The CLI transcribes files locally and saves captions in the
transcript library before the site loads them.

```sh
python -m pip install 'f1radio[transcribe]'
f1radio transcribe replay.json --offline --model small.en --model-dir /models/whisper
f1radio studio --file replay.json
```

Whisper models can require several gigabytes of disk space and are downloaded
separately. Once installed, transcription does not require sending audio to a
remote service.

## Safety and privacy

The local URL contains a random launch token. It grants access only to the
listed website assets, the selected JSON summary and selected audio numbers.
The API is read-only, accepts no cross-origin requests, and has no
file-writing or arbitrary network-fetch route. It binds to `127.0.0.1`, adds
no CORS headers, and sends `no-store` and `no-referrer` headers. Stop the
server when you finish. Avoid sharing the temporary URL while it is running.

The public GitHub Pages site cannot read a computer's filesystem or contact
its local f1radio installation. Open it with the local CLI command to enable
local package integration.
