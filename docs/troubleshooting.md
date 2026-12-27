# Troubleshooting historical radio

Start with a session key from `f1radio coverage 2026`. The key in these examples is the 2026 Canadian Grand Prix. Each season scan can use most of a minute's free request budget, so reuse the cached index while diagnosing a problem.

## Did the provider publish clips?

```sh
f1radio coverage 2026 --offline
f1radio info --session-key 11291
```

- An offline list contains only sessions indexed on this computer. An absent row means there is no matching local index.
- A count of zero means the last successful lookup returned no usable clips. Empty results are checked again after five minutes online. Some races have no published clips.
- A question mark means the count is unknown. Check the status next to the count. A failed request is different from an empty result.
- If a meeting name matches more than one race, use the circuit or an exact session key. Sprint and Race have different keys.

## Why does an offline export fail after a successful lookup?

Coverage stores the index. The info command also loads driver labels. An export with lap or event filters needs additional context. To export what info loaded, use the basic mode.

```sh
f1radio export --session-key 11291 --offline --basic -o markers.json
f1radio timeline markers.json
```

For lap and event filters, make a full metadata export online once before going offline.

```sh
f1radio export --session-key 11291 --spoiler-free -o radio.json
f1radio export --session-key 11291 --offline --spoiler-free --driver NOR -o driver.json
```

If a particular dataset is missing, a normal online load can reuse the other cached components. Keep the same cache directory and session key. A missing lap value can also mean the supplied timing data cannot establish the lap at that timestamp.

## Why do I see a marker but hear nothing?

The CLI exports portable metadata without local file paths. Use `f1radio timeline markers.json --details` to see numbered rows. Playback requires an attached MP3 and an explicit choice such as `--play 2`. For playback, install the optional player, use a local MP3 you have permission to use, and follow the [local replay instructions](../README.md#local-replay). Never put a remote URL in the local path field.

## What if access is restricted?

Wait until the historical window opens 30 minutes after the session ends. Stop on HTTP 401 or 403 and check [OpenF1 availability](https://openf1.org/). For HTTP 429, wait for the provider's retry interval before another attempt. Other processes on the same network can share the quota. An offline read of an existing index or your own local marker file works without provider access.

## What should I include in an issue?

Include the output of `f1radio --version`, the Python version, your operating system, the session key, the command, and the error message. Remove personal paths and account details. Use fictional examples when sharing a file. Leave out credentials, cache contents, recordings and transcripts.
