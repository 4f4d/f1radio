// Pipe a synchronized file through: f1radio timeline picks.json --jsonl | node examples/playhead.mjs
import {createInterface} from "node:readline";

const groups = [];
for await (const line of createInterface({input: process.stdin, crlfDelay: Infinity})) {
  const group = JSON.parse(line);
  if (group.schema_version !== 1 || group.kind !== "radio_batch") {
    throw new Error("Expected f1radio marker batches, schema version 1.");
  }
  if (!Number.isFinite(group.elapsed_seconds)) {
    throw new Error("This example needs a replay origin. Synchronize the timeline first.");
  }
  if (group.phase === "race") groups.push(group);
}

// A forward seek is an explicit signal from the host player.
let cursor = 0;
let previous = -Infinity;
function frame(seconds, {seek = false} = {}) {
  const reset = seek || seconds < previous;
  previous = seconds;
  if (reset) cursor = 0;
  const rows = [];
  while (cursor < groups.length && groups[cursor].elapsed_seconds <= seconds) {
    rows.push(...groups[cursor++].markers);
  }
  return {action: reset ? "replace" : "append", rows};
}

// Replace these sample calls with the player's frame and seek callbacks.
for (const [time, seek] of [[0], [2.5], [2.5], [8], [1], [8, true]]) {
  const {action, rows} = frame(time, {seek});
  const labels = rows.map(row => row.driver + "#" + row.row);
  console.log(time + "s", action, labels.join(" ") || "(none)");
}
