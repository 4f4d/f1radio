"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const query = $("query");
  const scrub = $("scrub");
  const play = $("studio-play");
  const seconds = (ms) => (ms / 1000).toFixed(2);
  const millis = (value) => Math.round(value * 1000);
  let calls = [],
    cut = [],
    duration = 0,
    session = null,
    speed = 1;
  let context, playback;
  const buffers = new Map(),
    decodeWaiters = [];
  let pending = new WeakMap();
  let decoding = 0;
  const undoStack = [],
    redoStack = [],
    selected = new Set();

  function snapshot() {
    return cut.map((item) => ({
      id: item.id,
      clip_id: item.call.clip_id,
      start: item.start,
      end: item.end,
      text: item.text,
      gain: item.gain || 1,
    }));
  }
  function historyButtons() {
    if ($("undo")) $("undo").disabled = !undoStack.length;
    if ($("redo")) $("redo").disabled = !redoStack.length;
  }
  function remember() {
    undoStack.push(snapshot());
    if (undoStack.length > 60) undoStack.shift();
    redoStack.length = 0;
    historyButtons();
  }
  function restore(rows, message) {
    const byId = new Map(calls.map((call) => [call.clip_id, call]));
    cut = rows
      .map((row) =>
        byId.has(row.clip_id)
          ? {
              ...pick(byId.get(row.clip_id)),
              id: row.id,
              start: row.start,
              end: row.end,
              text: row.text,
              gain: row.gain || 1,
            }
          : null,
      )
      .filter(Boolean);
    selected.clear();
    render(message);
    historyButtons();
  }
  function undo() {
    if (!undoStack.length) return;
    redoStack.push(snapshot());
    restore(undoStack.pop(), "Undo");
  }
  function redo() {
    if (!redoStack.length) return;
    undoStack.push(snapshot());
    restore(redoStack.pop(), "Redo");
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function button(text, label, handler) {
    const action = element("button", text);
    action.setAttribute("aria-label", label);
    action.addEventListener("click", handler);
    return action;
  }

  // Literal, consecutive words as in f1radio search. Each sample has one cue.
  function words(text) {
    return [...text.matchAll(/[\p{L}\p{N}]+/gu)];
  }

  function match(text, terms) {
    const tokens = words(text);
    const first = tokens.findIndex((_, i) =>
      terms.every((term, j) => tokens[i + j]?.[0].toLowerCase() === term),
    );
    if (first < 0 || !terms.length) return null;
    const last = tokens[first + terms.length - 1];
    return [tokens[first].index, last.index + last[0].length];
  }

  function search() {
    if (!calls.length) return;
    const value = query.value.trim();
    const terms = words(value.normalize("NFC").toLowerCase()).map(
      (token) => token[0],
    );
    const url = new URL(location.href);
    if (session.demo && url.searchParams.get("q") !== query.value) {
      $("share").removeAttribute("data-success");
      url.searchParams.set("q", query.value);
      history.replaceState(null, "", url);
    }
    for (const example of $("examples").children) {
      const sample = example.hasAttribute("data-all")
        ? ""
        : example.textContent;
      example.setAttribute("aria-pressed", sample === value.toLowerCase());
    }
    const results = $("studio-results");
    results.replaceChildren();
    for (const call of calls) {
      const range = match(call.text, terms);
      if (value && !range) continue;
      const row = element("li", undefined, "library-row");
      const info = element("div", undefined, "studio-line");
      const check = element("input");
      check.type = "checkbox";
      check.checked = selected.has(call.clip_id);
      check.setAttribute(
        "aria-label",
        "Select " + call.driver + " call at " + call.time,
      );
      check.onchange = () => {
        if (check.checked) selected.add(call.clip_id);
        else selected.delete(call.clip_id);
        updateSelected();
      };
      const add = button("+ Add", "Add call at " + call.time, () =>
        addCalls([call]),
      );
      if (cut.some((item) => item.call === call)) {
        add.disabled = true;
        add.textContent = "In cut";
        add.setAttribute("aria-label", call.time + " in cut");
      }
      check.disabled = add.disabled || !call.src || !call.duration_seconds;
      if (!call.src || !call.duration_seconds) {
        add.disabled = true;
        add.textContent = "No audio";
      }
      const choice = element("label");
      choice.append(check);
      info.append(
        choice,
        element(
          "span",
          (["silent", "corrupt", "missing"].includes(call.quality)
            ? call.quality + " · "
            : "") +
            call.time +
            " · " +
            (call.driver ? call.driver + " · " : "") +
            seconds(call.duration_seconds * 1000) +
            " s",
          "studio-meta",
        ),
        add,
      );
      const line = element("p");
      if (range) {
        const [start, end] = range;
        line.append(
          call.text.slice(0, start),
          element("mark", call.text.slice(start, end)),
          call.text.slice(end),
        );
      } else line.textContent = call.text || call.filename || "No transcript";
      row.append(info, line, element("p", callContext(call), "studio-meta"));
      results.append(row);
    }
    const count = results.childElementCount;
    $("count").textContent = count + " of " + calls.length + " calls";
    $("no-results").hidden = count > 0;
    updateSelected();
  }

  function callContext(call) {
    const parts = [];
    if (call.lap !== undefined && call.lap !== null)
      parts.push("Lap " + call.lap);
    if (call.position !== undefined && call.position !== null)
      parts.push("P" + call.position);
    if (call.compound) parts.push(call.compound);
    if (call.gap) parts.push(call.gap);
    if (call.events?.length) parts.push(...call.events);
    if (!session.demo && call.text)
      parts.push(call.reviewed ? "Reviewed" : "Draft");
    if (call.timing !== "published") parts.push(call.timing || "time unknown");
    return parts.join(" · ");
  }
  function updateSelected() {
    const action = $("add-selected");
    if (action) {
      action.textContent = selected.size
        ? "Add " + selected.size + " selected"
        : "Add selected";
      action.disabled = !selected.size;
      $("clear-selected").hidden = !selected.size;
    }
  }
  function addCalls(items) {
    const fresh = items.filter(
      (call) => !cut.some((item) => item.call.clip_id === call.clip_id),
    );
    if (!fresh.length) return;
    remember();
    selected.clear();
    cut.push(...fresh.map(pick));
    render("Added " + fresh.length + " call" + (fresh.length === 1 ? "" : "s"));
  }

  function pick(call) {
    const cue =
      Number.isFinite(call.cue) && call.cue > 0
        ? call.cue
        : Number(call.end) > 0
          ? call.end * 1000
          : call.duration_seconds * 1000;
    return {
      id:
        "edit-" +
        Date.now().toString(36) +
        "-" +
        Math.random().toString(36).slice(2, 10),
      call,
      start: 0,
      end: Math.min(call.duration_seconds * 1000, cue + 400),
      text: call.text || "",
      gain: 1,
    };
  }

  function reset() {
    remember();
    cut = session?.demo
      ? calls.filter((call) => match(call.text, ["back", "straight"])).map(pick)
      : [];
    render(session.demo ? "Sample cut restored" : "Cut cleared");
  }

  function adjust(item, action) {
    remember();
    const index = cut.indexOf(item);
    const target = index + action;
    cut.splice(index, 1);
    if (action) cut.splice(target, 0, item);
    render(
      action
        ? "Moved to position " + (target + 1)
        : "Removed " + item.call.time,
    );
    const row = $("sequence").children[Math.min(target, cut.length - 1)];
    if (!row) return query.focus();
    const control =
      row.querySelectorAll("button")[action === -1 ? 0 : action === 1 ? 1 : 2];
    (control.disabled ? row : control).focus();
  }

  function trimInput(item, key, label) {
    const wrapper = element("label", label);
    const input = element("input");
    input.type = "number";
    input.step = "0.01";
    item[key + "Input"] = input;
    input.value = seconds(item[key]);
    input.setAttribute("aria-label", label + " seconds for " + item.call.time);
    input.addEventListener("change", () => {
      const min = key === "start" ? 0 : item.start + 20;
      const max =
        key === "start" ? item.end - 20 : item.call.duration_seconds * 1000;
      const next = Math.round(input.valueAsNumber * 100) * 10;
      if (Number.isFinite(next) && next !== item[key]) {
        remember();
        item[key] = Math.max(min, Math.min(max, next));
      }
      input.value = seconds(item[key]);
      layout();
      drawWave(item, wrapper.closest("li").querySelector("canvas"));
      $("notice").textContent = label + " set to " + input.value + " seconds";
    });
    wrapper.append(input);
    return wrapper;
  }

  function drawWave(item, canvas) {
    if (!canvas) return;
    const ratio = window.devicePixelRatio || 1,
      box = canvas.getBoundingClientRect();
    const width = Math.max(1, Math.round(box.width * ratio)),
      height = Math.round(58 * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const g = canvas.getContext("2d");
    g.clearRect(0, 0, width, height);
    g.fillStyle = "#202a31";
    g.fillRect(0, 0, width, height);
    const peaks = item.call.waveform;
    if (peaks) {
      g.fillStyle = "#82dabb";
      const step = Math.max(1, Math.floor(peaks.length / (width / 3)));
      for (let x = 0; x < peaks.length; x += step) {
        const h = Math.max(1, (peaks[x] / 255) * height * 0.86);
        g.fillRect(
          (x / peaks.length) * width,
          (height - h) / 2,
          Math.max(1, 2 * ratio),
          h,
        );
      }
    }
    const left = (item.start / (item.call.duration_seconds * 1000)) * width;
    const right = (item.end / (item.call.duration_seconds * 1000)) * width;
    g.fillStyle = "#07101499";
    g.fillRect(0, 0, left, height);
    g.fillRect(right, 0, width - right, height);
    g.strokeStyle = "#f47561";
    g.lineWidth = 2 * ratio;
    g.beginPath();
    g.moveTo(left, 0);
    g.lineTo(left, height);
    g.moveTo(right, 0);
    g.lineTo(right, height);
    g.stroke();
  }

  function waveform(item) {
    const wrap = element("div", undefined, "wave-wrap"),
      canvas = element("canvas");
    canvas.setAttribute("aria-hidden", "true");
    wrap.append(canvas);
    for (const key of ["start", "end"]) {
      const input = element("input");
      input.type = "range";
      input.min = key === "start" ? "0" : seconds(item.start + 20);
      input.max =
        key === "start"
          ? seconds(item.end - 20)
          : seconds(item.call.duration_seconds * 1000);
      input.step = "0.01";
      input.value = seconds(item[key]);
      input.setAttribute(
        "aria-label",
        (key === "start" ? "In" : "Out") +
          " point for " +
          item.call.driver +
          " at " +
          item.call.time,
      );
      item[key + "Range"] = input;
      let dragging = false;
      input.addEventListener("change", () => {
        dragging = false;
      });
      input.addEventListener("input", () => {
        const value = millis(input.valueAsNumber);
        const next =
          key === "start"
            ? Math.min(value, item.end - 20)
            : Math.max(value, item.start + 20);
        if (next !== item[key]) {
          if (!dragging) remember();
          dragging = true;
          item[key] = next;
          layout();
          drawWave(item, canvas);
        }
      });
      wrap.append(input);
    }
    drawWave(item, canvas);
    if (item.call.src)
      buffer(item.call)
        .then(() => drawWave(item, canvas))
        .catch(() => {
          if (item.call.quality !== "missing") item.call.quality = "corrupt";
          search();
        });
    return wrap;
  }

  function render(message) {
    search();
    const sequence = $("sequence");
    sequence.replaceChildren();
    cut.forEach((item, i) => {
      const { call } = item;
      const row = element("li");
      row.tabIndex = -1;
      const head = element("div", undefined, "studio-line");
      const actions = element("div", undefined, "studio-tools");
      const up = button("↑", "Move " + call.time + " earlier", () =>
        adjust(item, -1),
      );
      const down = button("↓", "Move " + call.time + " later", () =>
        adjust(item, 1),
      );
      up.disabled = i === 0;
      down.disabled = i === cut.length - 1;
      actions.append(
        up,
        down,
        button("Remove", "Remove " + call.time, () => adjust(item, 0)),
      );
      head.append(element("strong", i + 1 + " / " + call.time), actions);
      const trim = element("div", undefined, "studio-tools trim");
      item.span = element("span", "", "studio-meta");
      trim.append(
        trimInput(item, "start", "In"),
        trimInput(item, "end", "Out"),
        item.span,
      );
      const transcript = element("textarea");
      transcript.value = item.text ?? call.text;
      transcript.rows = 2;
      transcript.placeholder = "Type a caption for this call";
      transcript.maxLength = 3000;
      transcript.setAttribute(
        "aria-label",
        "Transcript for " + call.driver + " at " + call.time,
      );
      transcript.addEventListener("change", () => {
        remember();
        item.text = transcript.value;
        layout();
        for (const action of document.querySelectorAll(
          '[data-format="srt"],[data-format="vtt"]',
        )) {
          action.disabled = !cut.some((row) => row.text.trim());
          action.title = action.disabled
            ? "Enter a caption to export subtitles"
            : "";
        }
        $("notice").textContent = "Transcript updated";
      });
      row.append(head, transcript, waveform(item), trim);
      sequence.append(row);
    });
    $("empty").hidden = !!cut.length;
    $("downloads").hidden = !cut.length;
    for (const action of document.querySelectorAll(
      '[data-format="srt"],[data-format="vtt"]',
    )) {
      action.disabled = !cut.some((item) => item.text.trim());
      action.title = action.disabled
        ? "Enter a caption to export subtitles"
        : "";
    }
    play.disabled = scrub.disabled = !cut.length;
    $("notice").textContent = message;
    layout();
    historyButtons();
  }

  // Work in integer milliseconds. The film's 400 ms tail is part of the
  // source trim, so adjacent edit rows share a boundary.
  function layout() {
    pause();
    duration = 0;
    $("segments").replaceChildren();
    for (const item of cut) {
      item.startInput.min = "0";
      item.startInput.max = seconds(item.end - 20);
      item.endInput.min = seconds(item.start + 20);
      item.endInput.max = seconds(item.call.duration_seconds * 1000);
      if (item.startRange) {
        item.startRange.min = "0";
        item.startRange.max = seconds(item.call.duration_seconds * 1000);
        item.startRange.value = seconds(item.start);
      }
      if (item.endRange) {
        item.endRange.min = "0";
        item.endRange.max = seconds(item.call.duration_seconds * 1000);
        item.endRange.value = seconds(item.end);
      }
      item.startInput.value = seconds(item.start);
      item.endInput.value = seconds(item.end);
      item.at = duration;
      duration += item.end - item.start;
      item.until = duration;
      const cue = Number.isFinite(item.call.cue)
        ? item.call.cue
        : item.call.end * 1000;
      item.captionEnd =
        item.at + Math.max(0, Math.min(cue, item.end) - item.start);
      item.span.textContent = seconds(item.at) + "–" + seconds(duration) + " s";
      const segment = element("span");
      segment.style.flex = String(item.end - item.start);
      $("segments").append(segment);
    }
    scrub.max = seconds(duration);
    $("duration").textContent = seconds(duration) + " s";
    seek(0);
  }

  function seek(ms) {
    const index = cut.findIndex((item) => item.at <= ms && ms < item.until);
    const active = cut[index];
    $("caption").textContent =
      active && ms < active.captionEnd ? active.text : "";
    $("position").textContent = seconds(ms) + " s";
    scrub.value = seconds(ms);
    Array.from($("segments").children).forEach((node, i) =>
      node.classList.toggle("current", i === index),
    );
  }

  function pause() {
    if (!playback) return;
    cancelAnimationFrame(playback.frame);
    for (const node of playback.sources) node.stop();
    playback = null;
    play.textContent = "Play";
  }

  async function buffer(call) {
    if (buffers.has(call)) {
      const audio = buffers.get(call);
      buffers.delete(call);
      buffers.set(call, audio);
      return audio;
    }
    if (pending.has(call)) return pending.get(call);
    context ??= new AudioContext();
    const needsDuration = !(call.duration_seconds > 0);
    const slot = async () => {
      if (decoding >= 3)
        await new Promise((resolve) => decodeWaiters.push(resolve));
      decoding++;
    };
    const release = () => {
      decoding--;
      decodeWaiters.shift()?.();
    };
    const task = (async () => {
      await slot();
      try {
        return await window.radioSession.buffer(call, context);
      } finally {
        release();
      }
    })();
    pending.set(call, task);
    let audio;
    try {
      audio = await task;
    } finally {
      pending.delete(call);
    }
    buffers.set(call, audio);
    while (buffers.size > 10) buffers.delete(buffers.keys().next().value);
    let peak = 0;
    const samples = audio.getChannelData(0),
      stride = Math.max(1, Math.floor(samples.length / 16000));
    for (let i = 0; i < samples.length; i += stride)
      peak = Math.max(peak, Math.abs(samples[i]));
    const waveform = new Uint8Array(384),
      waveStep = Math.max(1, Math.floor(samples.length / waveform.length));
    for (let bucket = 0; bucket < waveform.length; bucket++) {
      let value = 0;
      for (
        let at = bucket * waveStep;
        at < Math.min(samples.length, (bucket + 1) * waveStep);
        at += 3
      )
        value = Math.max(value, Math.abs(samples[at]));
      waveform[bucket] = Math.round(Math.min(1, value) * 255);
    }
    call.waveform = waveform;
    if (needsDuration) {
      call.duration_seconds = audio.duration;
      call.end = audio.duration;
      for (const item of cut.filter((row) => row.call === call))
        item.end = audio.duration * 1000;
      layout();
    }
    call.quality = peak < 0.002 ? "silent" : "ok";
    search();
    return audio;
  }

  async function preview() {
    if (playback) return pause();
    const session = { sources: [] };
    playback = session;
    play.textContent = "Pause";
    $("audio-error").textContent = "";
    try {
      context ??= new AudioContext();
      await context.resume();
      const start = millis(scrub.value) >= duration ? 0 : millis(scrub.value);
      const queue = cut.filter((item) => item.until > start);
      const decoded = await Promise.all(queue.map((item) => buffer(item.call)));
      if (session !== playback) return;
      const origin = context.currentTime + 0.03;
      for (const [index, item] of queue.entries()) {
        const node = context.createBufferSource();
        node.buffer = decoded[index];
        node.playbackRate.value = speed;
        node.connect(context.destination);
        const from = Math.max(start, item.at);
        node.start(
          origin + (from - start) / 1000 / speed,
          (item.start + from - item.at) / 1000,
          (item.until - from) / 1000,
        );
        session.sources.push(node);
      }
      function tick() {
        const now =
          start + Math.max(0, millis(context.currentTime - origin) * speed);
        seek(Math.min(now, duration));
        if (now >= duration) pause();
        else session.frame = requestAnimationFrame(tick);
      }
      tick();
    } catch {
      if (session !== playback) return;
      pause();
      $("audio-error").textContent =
        "Audio unavailable. Try again or use the slider to preview captions.";
    }
  }

  function captions(format) {
    const vtt = format === "vtt";
    function stamp(ms) {
      const iso = new Date(ms).toISOString().slice(11, 23);
      return vtt ? iso : iso.replace(".", ",");
    }
    const cues = cut
      .filter((item) => item.text.trim() && item.captionEnd > item.at)
      .map(
        (item, i) =>
          (vtt ? "" : i + 1 + "\n") +
          stamp(item.at) +
          " --> " +
          stamp(item.captionEnd) +
          "\n" +
          item.text
            .replaceAll("&", "&amp;")
            .replaceAll("<", "&lt;")
            .replaceAll(">", "&gt;"),
      );
    return (vtt ? "WEBVTT\n\n" : "") + cues.join("\n\n") + "\n";
  }

  function editList(format) {
    const entries = cut.map(({ call, start, end, at, until }, i) => ({
      row: i + 1,
      clip_id: call.clip_id,
      sha256: call.sha256,
      driver: call.driver,
      source_start: (call.offset || 0) + start / 1000,
      source_end: (call.offset || 0) + end / 1000,
      timeline_start: at / 1000,
      timeline_end: until / 1000,
      note: cut[i].text === call.text ? "" : cut[i].text,
    }));
    if (format === "json") {
      return (
        JSON.stringify(
          {
            schema_version: 1,
            kind: "edit_list",
            title: "Untitled",
            gap_seconds: 0,
            entries,
          },
          null,
          2,
        ) + "\n"
      );
    }
    const rows = [
      Object.keys(entries[0]),
      ...entries.map((entry) =>
        Object.entries(entry).map(([key, value]) =>
          key !== "row" && Number.isInteger(value) ? value.toFixed(1) : value,
        ),
      ),
    ];
    return (
      rows
        .map((row) =>
          row
            .map((value) => '"' + String(value).replaceAll('"', '""') + '"')
            .join(","),
        )
        .join("\n") + "\n"
    );
  }

  function xmlEscape(value) {
    return String(value).replace(
      /[<>&'"]/g,
      (char) =>
        ({
          "<": "&lt;",
          ">": "&gt;",
          "&": "&amp;",
          "'": "&apos;",
          '"': "&quot;",
        })[char],
    );
  }
  function xmeml() {
    let offset = 0;
    const clips = cut
      .map((item, i) => {
        const rate = 30,
          sourceOffset = (item.call.offset || 0) * 1000,
          inFrame = Math.round((sourceOffset + item.start) * 0.03),
          outFrame = Math.max(
            inFrame + 1,
            Math.round((sourceOffset + item.end) * 0.03),
          ),
          frames = outFrame - inFrame,
          at = offset;
        offset += frames;
        const path =
          item.call.filename || "media/" + item.call.clip_id + ".mp3";
        return (
          '<clipitem id="clip-' +
          (i + 1) +
          '"><name>' +
          xmlEscape(item.call.driver + " " + item.call.time) +
          "</name><duration>" +
          frames +
          "</duration><rate><timebase>30</timebase><ntsc>FALSE</ntsc></rate><start>" +
          at +
          "</start><end>" +
          (at + frames) +
          "</end><in>" +
          inFrame +
          "</in><out>" +
          outFrame +
          '</out><file id="file-' +
          (i + 1) +
          '"><name>' +
          xmlEscape(path.split("/").pop()) +
          "</name><pathurl>" +
          xmlEscape(path) +
          "</pathurl><duration>" +
          Math.max(
            outFrame,
            Math.round(
              (item.call.duration_seconds + (item.call.offset || 0)) * rate,
            ),
          ) +
          "</duration><rate><timebase>30</timebase><ntsc>FALSE</ntsc></rate><media><audio><channelcount>1</channelcount></audio></media></file><logginginfo><description>" +
          xmlEscape(item.text) +
          "</description></logginginfo></clipitem>"
        );
      })
      .join("");
    return (
      '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE xmeml><xmeml version="5"><sequence id="sequence-1"><name>f1radio edit</name><duration>' +
      offset +
      "</duration><rate><timebase>30</timebase><ntsc>FALSE</ntsc></rate><media><audio><track>" +
      clips +
      "</track></audio></media></sequence></xmeml>"
    );
  }
  function edl() {
    const timecode = (value) => {
      const frame = value;
      return [
        Math.floor(frame / 108000),
        Math.floor(frame / 1800) % 60,
        Math.floor(frame / 30) % 60,
        frame % 30,
      ]
        .map((x) => String(x).padStart(2, "0"))
        .join(":");
    };
    let cursor = 0;
    return (
      [
        "TITLE: F1RADIO SESSION CUT",
        "FCM: NON-DROP FRAME",
        ...cut.map((item, i) => {
          const reel =
            (item.call.filename || "F1RADIO")
              .replace(/[^a-z0-9]/gi, "")
              .slice(0, 8)
              .toUpperCase() || "F1RADIO";
          const sourceOffset = (item.call.offset || 0) * 1000;
          const from = Math.round((sourceOffset + item.start) * 0.03);
          const to = Math.max(
            from + 1,
            Math.round((sourceOffset + item.end) * 0.03),
          );
          const line =
            String(i + 1).padStart(3, "0") +
            "  " +
            reel.padEnd(8) +
            " A    C        " +
            timecode(from) +
            " " +
            timecode(to) +
            " " +
            timecode(cursor) +
            " " +
            timecode(cursor + to - from);
          cursor += to - from;
          return (
            line +
            "\n* " +
            item.call.driver +
            " " +
            item.call.time +
            "\n* " +
            item.text.replace(/[\r\n]+/g, " ") +
            "\n* FROM CLIP NAME: " +
            (item.call.filename || "recording.mp3").replace(/[\r\n]+/g, "")
          );
        }),
      ].join("\n") + "\n"
    );
  }

  function download(format) {
    const text =
      format === "srt" || format === "vtt"
        ? captions(format)
        : format === "xml"
          ? xmeml()
          : editList(format);
    const link = element("a");
    link.href = URL.createObjectURL(
      new Blob([text], { type: "application/octet-stream" }),
    );
    link.download = "f1radio-cut." + format;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }

  $("copy-commands").onclick = (event) =>
    window.siteCopy(event.currentTarget, $("commands").textContent);
  $("add-selected").onclick = () =>
    addCalls(calls.filter((call) => selected.has(call.clip_id)));
  $("clear-selected").onclick = () => {
    selected.clear();
    search();
  };
  $("undo").onclick = undo;
  $("redo").onclick = redo;
  $("speed").onchange = (event) => {
    speed = Number(event.target.value) || 1;
    if (playback) {
      pause();
      preview();
    }
  };
  $("edl").onclick = () => {
    const link = element("a");
    link.href = URL.createObjectURL(new Blob([edl()], { type: "text/plain" }));
    link.download = "f1radio-cut.edl";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  $("save-project").onclick = () => {
    const project = {
      schema_version: 1,
      kind: "f1radio_studio_project",
      session: {
        id: session?.id || "",
        year: session?.year ?? null,
        race: session?.race || "",
        session_type: session?.session_type || "",
      },
      saved_at: new Date().toISOString(),
      clips: cut.map((item, i) => ({
        order: i + 1,
        id: item.id,
        clip_id: item.call.clip_id,
        start_ms: item.start,
        end_ms: item.end,
        text: item.text,
        gain: item.gain || 1,
      })),
    };
    const link = element("a");
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify(project, null, 2)], {
        type: "application/json",
      }),
    );
    link.download = "f1radio-project.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  $("open-project-file").onchange = async (event) => {
    try {
      const file = event.target.files[0];
      if (!file) return;
      if (file.size > 4 * 1024 * 1024)
        throw Error("Choose a project under 4 MB");
      const data = JSON.parse(await file.text());
      if (
        data.kind !== "f1radio_studio_project" ||
        data.schema_version !== 1 ||
        !Array.isArray(data.clips) ||
        data.clips.length > 180
      )
        throw Error("Unsupported project file");
      const ids = new Set(calls.map((call) => call.clip_id));
      if (data.clips.some((item) => !ids.has(item.clip_id)))
        throw Error("Open the source session first, then reopen this project");
      const rows = data.clips.map((item) => {
        const source = calls.find((c) => c.clip_id === item.clip_id);
        if (
          !source.src ||
          item.start_ms < 0 ||
          item.end_ms > source.duration_seconds * 1000 + 5 ||
          !Number.isFinite(item.start_ms) ||
          !Number.isFinite(item.end_ms) ||
          item.end_ms - item.start_ms < 20 ||
          item.text?.length > 3000 ||
          typeof item.text !== "string"
        )
          throw Error("Invalid edit range");
        return {
          id: String(item.id || "edit-" + Math.random().toString(36).slice(2)),
          clip_id: item.clip_id,
          start: item.start_ms,
          end: item.end_ms,
          text: item.text,
          gain: item.gain || 1,
        };
      });
      remember();
      $("audio-error").textContent = "";
      restore(rows, "Project opened. Audio stays with its source session.");
    } catch (error) {
      $("audio-error").textContent = "Couldn’t open project. " + error.message;
    } finally {
      event.target.value = "";
    }
  };
  $("share").onclick = (event) => {
    if (session && !session.demo) {
      $("notice").textContent =
        "Private local sessions cannot be shared as a link.";
      return;
    }
    const url = new URL(location.pathname, location.origin);
    url.searchParams.set("q", query.value);
    window.siteCopy(event.currentTarget, url.href);
  };
  $("examples").onclick = (event) => {
    if (!event.target.matches("button")) return;
    query.value = event.target.hasAttribute("data-all")
      ? ""
      : event.target.textContent;
    search();
  };
  query.oninput = search;
  $("reset").onclick = reset;
  play.onclick = preview;
  scrub.oninput = () => {
    pause();
    seek(millis(scrub.value));
  };
  window.addEventListener("pagehide", pause);
  for (const action of document.querySelectorAll("[data-format]")) {
    action.onclick = () => download(action.dataset.format);
  }
  window.addEventListener("radio:stop", pause);
  window.addEventListener("keydown", (event) => {
    if (
      event.defaultPrevented ||
      event.target.closest(
        "dialog,input,textarea,select,[contenteditable=true]",
      )
    )
      return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "z") {
      event.preventDefault();
      event.shiftKey ? redo() : undo();
    }
    if (event.target.closest("button,a")) return;
    if (event.key === " ") {
      event.preventDefault();
      preview();
    }
  });

  function ready(data) {
    pause();
    session = data;
    cut = [];
    buffers.clear();
    pending = new WeakMap();
    calls = (data?.calls || [])
      .filter((call) => !data.driver || call.driver === data.driver)
      .map((call, i) => ({
        ...call,
        clip_id: call.clip_id || "session-" + i + "-" + call.date,
        cue: Number.isFinite(call.end)
          ? call.end * 1000
          : call.duration_seconds * 1000,
        duration_seconds: Number.isFinite(Number(call.duration_seconds))
          ? Math.max(0, Number(call.duration_seconds))
          : 0,
        time: call.date
          ? new Date(call.date).toISOString().slice(11, 19)
          : "+" + seconds(call.start * 1000) + " s",
        text: call.text || "",
        quality: call.quality || (call.src ? "unchecked" : "missing"),
      }));
    selected.clear();
    undoStack.length = 0;
    redoStack.length = 0;
    query.value = data?.demo
      ? (
          new URLSearchParams(location.search).get("q") ?? "back straight"
        ).slice(0, 120)
      : "";
    $("share").hidden = !data.demo;
    document.querySelector(".studio-cli").hidden = !data.demo;
    $("audio-error").textContent = "";
    if (!data.demo) {
      const url = new URL(location.href);
      url.searchParams.delete("q");
      url.searchParams.delete("demo");
      history.replaceState(null, "", url);
    }
    if (!calls.length) {
      $("loading").hidden = false;
      $("loading").textContent =
        "Choose a local session or open recordings to begin editing.";
      document.querySelector(".workbench").hidden = true;
      return;
    }
    $("loading").hidden = true;
    document.querySelector(".workbench").hidden = false;
    $("session-meta").textContent = data.demo
      ? "Fictional sample"
      : calls.filter((c) => c.src && c.duration_seconds).length + " with audio";
    $("examples").hidden = !data.demo;
    $("reset").textContent = data.demo ? "Restore sample cut" : "Clear cut";
    render("Loaded " + calls.length + " calls");
    if (data.demo) reset();
  }
  window.radioSession.onChange(ready);
})();
