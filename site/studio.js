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
    if (playback?.button) pause();
    const results = $("studio-results");
    const from = document.activeElement?.closest(".library-row");
    const focused = from && Array.from(results.children).indexOf(from);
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
        check.checked = true;
        check.setAttribute("aria-label", "Already in cut at " + call.time);
        add.disabled = true;
        add.textContent = "In cut";
        add.setAttribute("aria-label", call.time + " in cut");
      }
      check.disabled = add.disabled || !call.src || !call.duration_seconds;
      if (!call.src || !call.duration_seconds) {
        add.disabled = true;
        add.textContent = "No audio";
      }
      const audition = button(
        "",
        "Listen to original call at " + call.time,
        (event) => listen(call, event.currentTarget),
      );
      audition.className = "audition";
      audition.title = "Play or stop original recording";
      audition.disabled = !call.src;
      audition.setAttribute("aria-pressed", "false");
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
            "\u00a0s",
          "studio-meta",
        ),
        audition,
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
    if (from) {
      const target =
        results.children[focused]?.querySelector(".audition:enabled");
      (target || query).focus({ preventScroll: true });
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
      action.disabled = action.hidden = !selected.size;
      $("session-meta").hidden = !!selected.size;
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
      end: Math.round(Math.min(call.duration_seconds * 1000, cue + 400)),
      text: call.text || "",
      gain: 1,
    };
  }

  function reset(initial = false) {
    if (!initial) remember();
    position = 0;
    active = null;
    cut = session?.demo
      ? calls.filter((call) => match(call.text, ["back", "straight"])).map(pick)
      : [];
    render(
      initial
        ? "Loaded " + calls.length + " calls"
        : session.demo
          ? "Sample cut restored"
          : "Cut cleared",
    );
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
    const control = row.querySelectorAll(".studio-tools button")[
      action === -1 ? 0 : action === 1 ? 1 : 2
    ];
    (control.disabled ? row : control).focus();
  }

  // The canvas, grips, masks and playhead all use the same source interval.
  // Native ranges handle keyboard/AT input. Their browser-specific thumb
  // travel must never determine a cut point's position on the waveform.
  const waveObserver = new ResizeObserver((entries) => {
    for (const { target } of entries) drawWave(target);
  });
  const sourceLength = (item) => millis(item.call.duration_seconds);
  const percent = (value, total) => (total ? (value * 100) / total : 0) + "%";

  function drawWave(canvas) {
    if (!canvas.isConnected) return;
    const box = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(box.width * dpr);
    canvas.height = Math.round(box.height * dpr);
    const g = canvas.getContext("2d");
    const peaks = canvas.peaks;
    if (!peaks || !canvas.width) return;
    g.scale(dpr, dpr);
    const max = Math.max(1, ...peaks);
    const columns = Math.max(1, Math.floor(box.width / 3));
    g.fillStyle = "#8de3c2";
    for (let i = 0; i < columns; i++) {
      const from = Math.floor((i * peaks.length) / columns);
      const to = Math.ceil(((i + 1) * peaks.length) / columns);
      let peak = 0;
      for (let j = from; j < to; j++) peak = Math.max(peak, peaks[j]);
      const height = Math.max(2, ((box.height - 6) * peak) / max);
      g.fillRect(
        (i * box.width) / columns,
        (box.height - height) / 2,
        2,
        height,
      );
    }
  }

  function setTrim(item, key, value, first) {
    if (!Number.isFinite(value)) return false;
    const low = key === "start" ? 0 : item.start + 20;
    const high = key === "start" ? item.end - 20 : sourceLength(item);
    const next = Math.max(low, Math.min(high, Math.round(value)));
    if (next === item[key]) return false;
    if (first) remember();
    item[key] = next;
    layout(item);
    return true;
  }

  // Preserve full file lengths (MP3s often end between hundredths) without
  // adding an extra digit to every time label.
  const trimSeconds = (ms) => (ms / 1000).toFixed(ms % 10 ? 3 : 2);
  function nudge(item, key, control) {
    control.addEventListener("keydown", (event) => {
      const sign = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[
        event.key
      ];
      if (
        !sign ||
        (control.type === "number" &&
          ["ArrowRight", "ArrowLeft"].includes(event.key))
      )
        return;
      event.preventDefault();
      const current =
        control.type === "number" ? millis(control.valueAsNumber) : item[key];
      setTrim(item, key, current + sign * (event.shiftKey ? 100 : 10), true);
    });
  }
  function trimInput(item, key, label) {
    const wrapper = element("label", label);
    const input = element("input");
    input.type = "number";
    input.step = "0.001";
    input.inputMode = "decimal";
    input.setAttribute("aria-label", label + " seconds for " + item.call.time);
    item[key + "Input"] = input;
    nudge(item, key, input);
    input.onchange = () => {
      setTrim(item, key, millis(input.valueAsNumber), true);
      input.value = trimSeconds(item[key]);
      $("notice").textContent = label + " set to " + input.value + " seconds";
    };
    wrapper.append(input);
    return wrapper;
  }

  function syncTrim(item) {
    const total = sourceLength(item);
    for (const key of ["start", "end"]) {
      const start = key === "start";
      const min = start ? 0 : item.start + 20;
      const max = start ? item.end - 20 : total;
      for (const control of [item[key + "Input"], item[key + "Range"]]) {
        control.min = trimSeconds(min);
        control.max = trimSeconds(max);
        control.value = trimSeconds(item[key]);
      }
      item[key + "Range"].setAttribute(
        "aria-valuetext",
        trimSeconds(item[key]) + " seconds",
      );
      item.track.style.setProperty("--" + key, percent(item[key], total));
    }
    item.span.textContent = seconds(item.end - item.start) + " s";
  }

  function waveform(item) {
    const wrap = element("div", undefined, "wave-wrap");
    const track = element("div", undefined, "wave-track");
    const canvas = element("canvas");
    item.track = track;
    canvas.setAttribute("aria-hidden", "true");
    track.append(canvas, element("span", undefined, "wave-selection"));
    wrap.append(track);
    for (const key of ["start", "end"]) {
      const grip = element("span", undefined, "grip grip-" + key);
      const input = element("input");
      input.type = "range";
      input.step = "0.001";
      input.setAttribute(
        "aria-label",
        (key === "start" ? "In" : "Out") +
          " point for " +
          (item.call.driver || "call") +
          " at " +
          item.call.time,
      );
      input.setAttribute("aria-describedby", "trim-help");
      item[key + "Range"] = input;
      nudge(item, key, input);
      let adjusting = false;
      input.oninput = () => {
        if (setTrim(item, key, millis(input.valueAsNumber), !adjusting))
          adjusting = true;
      };
      input.onchange = input.onblur = () => {
        adjusting = false;
      };
      grip.append(input);
      track.append(grip);
    }
    item.cursor = element("span", undefined, "wave-cursor");
    item.cursor.hidden = true;
    track.append(item.cursor);
    // Grips extend outwards. Even for a 20 ms selection the hit areas
    // stay on opposite sides and neither grip clips at the file boundary.
    let drag;
    wrap.onpointerdown = (e) => {
      if (!e.isPrimary || e.button !== 0 || drag) return;
      const rect = track.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const length = sourceLength(item);
      const left = (rect.width * item.start) / length,
        right = (rect.width * item.end) / length;
      const start = x < (left + right) / 2;
      const key = start ? "start" : "end",
        delta = x - (start ? left : right);
      const hit = start
        ? delta >= -32 && delta <= 12
        : delta >= -12 && delta <= 32;
      drag = {
        id: e.pointerId,
        x: e.clientX,
        key: hit ? key : null,
        origin: item[key],
        scale: length / rect.width,
        changed: false,
      };
      wrap.setPointerCapture(e.pointerId);
      if (hit) {
        item[key + "Range"].focus({ preventScroll: true });
        wrap.dataset.drag = key;
      }
    };
    wrap.onpointermove = (e) => {
      if (e.pointerId !== drag?.id || !drag.key) return;
      const ms = drag.origin + (e.clientX - drag.x) * drag.scale;
      if (!drag.changed && Math.abs(e.clientX - drag.x) < 1) return;
      const rounded =
        ms >= sourceLength(item)
          ? sourceLength(item)
          : Math.round(ms / 10) * 10;
      if (setTrim(item, drag.key, rounded, !drag.changed)) drag.changed = true;
    };
    wrap.onpointerup = (e) => {
      if (e.pointerId !== drag?.id) return;
      if (!drag.key && Math.abs(drag.x - e.clientX) < 7) {
        const point =
          (e.clientX - track.getBoundingClientRect().left) * drag.scale;
        if (point >= item.start && point < item.end)
          previewClip(item, point - item.start);
      }
      if (drag.changed)
        $("notice").textContent = "Trimmed to " + item.span.textContent;
    };
    wrap.onlostpointercapture = () => {
      drag = null;
      delete wrap.dataset.drag;
    };
    waveObserver.observe(canvas);
    if (item.call.waveform) canvas.peaks = item.call.waveform;
    else if (item.call.src)
      buffer(item.call)
        .then(() => {
          canvas.peaks = item.call.waveform;
          drawWave(canvas);
        })
        .catch(() => {
          if (!canvas.isConnected) return;
          if (item.call.quality !== "missing") item.call.quality = "corrupt";
          $("audio-error").textContent =
            "Couldn’t load audio for the call at " + item.call.time + ".";
          search();
        });
    return wrap;
  }

  function render(message) {
    search();
    waveObserver.disconnect();
    const sequence = $("sequence");
    sequence.replaceChildren();
    cut.forEach((item, i) => {
      const { call } = item;
      const row = element("li");
      item.row = row;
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
      const name = element(
        "strong",
        String(i + 1).padStart(2, "0") +
          (call.driver ? "  " + call.driver : ""),
      );
      name.append(element("span", " " + call.time, "source-time"));
      item.listen = button("", "Play trimmed clip " + name.textContent, () => {
        if (playback?.clip === item) pause();
        else previewClip(item, 0);
      });
      item.listen.className = "audition clip-play";
      item.listen.setAttribute("aria-pressed", "false");
      item.listen.title = "Play or stop this clip";
      item.listen.append(name);
      head.append(item.listen, actions);
      const trim = element("div", undefined, "studio-tools trim");
      item.span = element("span", "", "clip-length");
      item.span.title = "Trimmed duration";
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
      let edited = false;
      transcript.oninput = () => {
        if (!edited) remember();
        edited = true;
        item.text = transcript.value;
        if (active === item) seek(position);
        captionControls();
      };
      transcript.onblur = () => {
        edited = false;
      };
      const label = element("label", "Caption", "caption-field");
      label.append(transcript);
      const wave = waveform(item);
      const ruler = element("div", undefined, "wave-ruler");
      ruler.setAttribute("aria-hidden", "true");
      for (let n = 0; n <= 4; n++)
        ruler.append(element("span", seconds((sourceLength(item) * n) / 4)));
      row.append(head, wave, ruler, trim, label);
      sequence.append(row);
    });
    $("empty").hidden = !!cut.length;
    $("downloads").hidden = !cut.length;
    $("save-project").disabled = !cut.length;
    $("trim-help").hidden = !cut.length;
    $("reset").disabled = !session.demo && !cut.length;
    document.querySelector(".monitor").hidden = !cut.length;

    play.disabled = scrub.disabled = !cut.length;
    $("notice").textContent = message;
    layout();
    historyButtons();
  }

  function captionControls() {
    const enabled = cut.some(
      (row) => row.text.trim() && row.captionEnd > row.at,
    );
    $("caption-hint").hidden = enabled;
    for (const action of document.querySelectorAll(
      '[data-format="srt"],[data-format="vtt"]',
    ))
      action.disabled = !enabled;
  }

  // Recompute edit times in ms, retaining the source time under the playhead.
  let position = 0,
    active = null,
    sourcePosition = 0;
  function layout(changed) {
    pause();
    duration = 0;
    const anchor = active && cut.find((item) => item.id === active.id);
    for (const item of cut) {
      if (!changed || changed === item) syncTrim(item);
      item.at = duration;
      duration += item.end - item.start;
      item.until = duration;
      item.captionEnd =
        item.at + Math.max(0, Math.min(item.call.cue, item.end) - item.start);
    }
    scrub.max = seconds(duration);
    $("duration").textContent = seconds(duration) + " s";
    captionControls();
    seek(
      anchor
        ? anchor.at +
            Math.max(0, Math.min(sourcePosition, anchor.end - 1) - anchor.start)
        : Math.min(position, duration),
    );
  }

  function seek(ms) {
    position = Math.min(duration, Math.max(0, Math.round(ms)));
    const index = cut.findIndex((item) => item.until > position);
    const current = cut[index];
    if (active && active !== current) {
      active.cursor.hidden = true;
      active.row.removeAttribute("data-current");
    }
    if (current !== active || !current) $("caption").scrollTop = 0;
    active = current;
    if (active) {
      sourcePosition = position - active.at + active.start;
      active.cursor.hidden = false;
      active.cursor.style.left = percent(sourcePosition, sourceLength(active));
      if (!active.row.hasAttribute("data-current"))
        active.row.dataset.current = "";
    }
    const title = active
      ? "Clip " +
        (index + 1) +
        " / " +
        cut.length +
        (active.call.driver ? " · " + active.call.driver : "")
      : cut.length
        ? "End of cut"
        : "Preview";
    if ($("now-playing").textContent !== title)
      $("now-playing").textContent = title;
    const text = active && position < active.captionEnd ? active.text : "";
    if ($("caption").textContent !== text) $("caption").textContent = text;
    $("position").textContent = seconds(position);
    scrub.value = seconds(position);
    scrub.style.setProperty("--progress", percent(position, duration));
    scrub.setAttribute(
      "aria-valuetext",
      seconds(position) + " of " + seconds(duration) + " seconds",
    );
  }

  function pause() {
    if (!playback) return;
    cancelAnimationFrame(playback.frame);
    for (const node of playback.sources) node.stop();
    playback.button?.setAttribute("aria-pressed", "false");
    playback.clip?.listen.setAttribute("aria-pressed", "false");
    playback = null;
    play.textContent = "Play";
    play.removeAttribute("data-playing");
  }

  async function listen(call, control) {
    const stopping = playback?.button === control;
    pause();
    if (stopping) return;
    const audition = { sources: [], button: control };
    playback = audition;
    control.setAttribute("aria-pressed", "true");
    $("audio-error").textContent = "";
    try {
      context ??= new AudioContext();
      await context.resume();
      const audio = await buffer(call);
      if (playback !== audition) return;
      const node = context.createBufferSource();
      node.buffer = audio;
      node.connect(context.destination);
      node.onended = () => {
        if (playback === audition) pause();
      };
      node.start();
      audition.sources.push(node);
    } catch {
      if (playback !== audition) return;
      pause();
      $("audio-error").textContent =
        "Couldn’t play the recording at " + call.time + ".";
    }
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
    const owner = session;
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
    if (owner !== session) return audio;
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
    if (needsDuration || call.quality === "silent") search();
    return audio;
  }

  function previewClip(item, offset) {
    pause();
    seek(item.at + Math.min(Math.round(offset), item.end - item.start - 1));
    preview(item);
  }

  async function preview(clip = null) {
    if (playback?.button) pause();
    if (!duration || playback) return pause();
    const session = { sources: [], clip };
    const stopAt = clip?.until ?? duration;
    clip?.listen.setAttribute("aria-pressed", "true");
    playback = session;
    play.textContent = "Pause";
    play.dataset.playing = "";
    $("audio-error").textContent = "";
    try {
      context ??= new AudioContext();
      await context.resume();
      const start = position >= duration ? 0 : position;
      const queue = clip ? [clip] : cut.filter((item) => item.until > start);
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
        seek(Math.min(now, stopAt));
        if (now >= stopAt) pause();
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
    $("notice").textContent = "Download requested for " + link.download;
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
    if (playback && !playback.button) {
      const clip = playback.clip;
      pause();
      preview(clip);
    }
  };
  $("edl").onclick = () => {
    const link = element("a");
    link.href = URL.createObjectURL(new Blob([edl()], { type: "text/plain" }));
    link.download = "f1radio-cut.edl";
    link.click();
    $("notice").textContent = "Download requested for " + link.download;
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
    $("notice").textContent = "Download requested for " + link.download;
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
  $("reset").onclick = () => reset();
  play.onclick = () => preview();
  let resume = false;
  scrub.oninput = () => {
    resume ||= !!playback && !playback.button;
    pause();
    seek(millis(scrub.value));
  };
  scrub.onchange = () => {
    if (resume) preview();
    resume = false;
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
        "dialog,input:not([type=range]),textarea,select,[contenteditable=true]",
      )
    )
      return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "z") {
      event.preventDefault();
      event.shiftKey ? redo() : undo();
    }
    if (event.target.closest("button,a")) return;
    if (event.key === " " && !event.repeat) {
      event.preventDefault();
      preview();
    }
  });

  function ready(data) {
    pause();
    session = data;
    position = 0;
    active = null;
    resume = false;
    waveObserver.disconnect();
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
      $("studio-results").replaceChildren();
      $("sequence").replaceChildren();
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
    reset(true);
  }
  window.radioSession.onChange(ready);
})();
