"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const query = $("query");
  const scrub = $("scrub");
  const play = $("studio-play");
  const seconds = ms => (ms / 1000).toFixed(2);
  const millis = value => Math.round(value * 1000);
  let calls, cut, duration;
  let context, playback;
  const buffers = new Map();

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
      terms.every((term, j) => tokens[i + j]?.[0].toLowerCase() === term));
    if (first < 0 || !terms.length) return null;
    const last = tokens[first + terms.length - 1];
    return [tokens[first].index, last.index + last[0].length];
  }

  function search() {
    const value = query.value.trim();
    const terms = words(value.normalize("NFC").toLowerCase()).map(token => token[0]);
    const url = new URL(location.href);
    if (url.searchParams.get("q") !== query.value) {
      $("share").removeAttribute("data-success");
      url.searchParams.set("q", query.value);
      history.replaceState(null, "", url);
    }
    for (const example of $("examples").children) {
      const sample = example.hasAttribute("data-all") ? "" : example.textContent;
      example.setAttribute("aria-pressed", sample === value.toLowerCase());
    }
    const results = $("studio-results");
    results.replaceChildren();
    for (const call of calls) {
      const range = match(call.text, terms);
      if (value && !range) continue;
      const row = element("li");
      const info = element("div", undefined, "studio-line");
      const status = call.reviewed ? "Reviewed" : "Draft";
      const add = button("+ Add", "Add call at " + call.time, () => {
        cut.push(pick(call));
        render("Added " + call.time);
        const buttons = [...$("studio-results").querySelectorAll("button")];
        const next = buttons.slice(index + 1).find(btn => !btn.disabled) || buttons.find(btn => !btn.disabled);
        (next || play).focus();
      });
      const index = results.childElementCount;
      if (cut.some(item => item.call === call)) {
        add.disabled = true;
        add.textContent = "In cut";
        add.setAttribute("aria-label", call.time + " in cut");
      }
      info.append(element("span", call.time + " · " + status + " · " + seconds(call.limit) + " s", "studio-meta"), add);
      const line = element("p");
      if (range) {
        const [start, end] = range;
        line.append(call.text.slice(0, start), element("mark", call.text.slice(start, end)), call.text.slice(end));
      } else line.textContent = call.text;
      row.append(info, line);
      results.append(row);
    }
    const count = results.childElementCount;
    $("count").textContent = count + " of " + calls.length + " calls";
    $("no-results").hidden = count > 0;
  }

  function pick(call) {
    return {call, start: 0, end: Math.min(call.limit, call.cue + 400)};
  }

  function reset() {
    cut = calls.filter(call => match(call.text, ["back", "straight"])).map(pick);
    render("Film cut restored");
  }

  function adjust(item, action) {
    const index = cut.indexOf(item);
    const target = index + action;
    cut.splice(index, 1);
    if (action) cut.splice(target, 0, item);
    render(action ? "Moved to position " + (target + 1) : "Removed " + item.call.time);
    const row = $("sequence").children[Math.min(target, cut.length - 1)];
    if (!row) return query.focus();
    const control = row.querySelectorAll("button")[action === -1 ? 0 : action === 1 ? 1 : 2];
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
      const min = millis(input.min);
      const max = millis(input.max);
      const next = Math.round(input.valueAsNumber * 100) * 10;
      if (Number.isFinite(next)) item[key] = Math.max(min, Math.min(max, next));
      input.value = seconds(item[key]);
      layout();
      $("notice").textContent = label + " set to " + input.value + " seconds";
    });
    wrapper.append(input);
    return wrapper;
  }

  function render(message) {
    search();
    const sequence = $("sequence");
    sequence.replaceChildren();
    cut.forEach((item, i) => {
      const {call} = item;
      const row = element("li");
      row.tabIndex = -1;
      const head = element("div", undefined, "studio-line");
      const actions = element("div", undefined, "studio-tools");
      const up = button("↑", "Move " + call.time + " earlier", () => adjust(item, -1));
      const down = button("↓", "Move " + call.time + " later", () => adjust(item, 1));
      up.disabled = i === 0;
      down.disabled = i === cut.length - 1;
      actions.append(up, down, button("Remove", "Remove " + call.time, () => adjust(item, 0)));
      head.append(element("strong", (i + 1) + " / " + call.time), actions);
      const trim = element("div", undefined, "studio-tools trim");
      item.span = element("span", "", "studio-meta");
      trim.append(trimInput(item, "start", "In"), trimInput(item, "end", "Out"), item.span);
      row.append(head, element("p", call.text), trim);
      sequence.append(row);
    });
    $("empty").hidden = !!cut.length;
    $("downloads").hidden = !cut.length;
    play.disabled = scrub.disabled = !cut.length;
    $("notice").textContent = message;
    layout();
  }

  // Work in integer milliseconds. The film's 400 ms tail is part of the
  // source trim, so adjacent edit rows share a boundary.
  function layout() {
    pause();
    duration = 0;
    $("segments").replaceChildren();
    for (const item of cut) {
      item.startInput.min = "0";
      item.startInput.max = seconds(Math.min(item.end, item.call.cue) - 10);
      item.endInput.min = seconds(item.start + 10);
      item.endInput.max = seconds(item.call.limit);
      item.at = duration;
      duration += item.end - item.start;
      item.until = duration;
      item.captionEnd = item.at + Math.min(item.call.cue, item.end) - item.start;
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
    const index = cut.findIndex(item => item.at <= ms && ms < item.until);
    const active = cut[index];
    $("caption").textContent = active && ms < active.captionEnd ? active.call.text : "";
    $("position").textContent = seconds(ms) + " s";
    scrub.value = seconds(ms);
    Array.from($("segments").children).forEach((node, i) => node.classList.toggle("current", i === index));
  }

  function pause() {
    if (!playback) return;
    cancelAnimationFrame(playback.frame);
    for (const node of playback.sources) node.stop();
    playback = null;
    play.textContent = "Play";
  }

  async function buffer(call) {
    if (!buffers.has(call)) {
      const response = await fetch(call.src);
      if (!response.ok) throw Error("Missing audio");
      buffers.set(call, await context.decodeAudioData(await response.arrayBuffer()));
    }
    return buffers.get(call);
  }

  async function preview() {
    if (playback) return pause();
    const session = {sources: []};
    playback = session;
    play.textContent = "Pause";
    $("audio-error").textContent = "";
    try {
      context ??= new AudioContext();
      await context.resume();
      const start = millis(scrub.value) >= duration ? 0 : millis(scrub.value);
      const queue = cut.filter(item => item.until > start);
      await Promise.all(queue.map(item => buffer(item.call)));
      if (session !== playback) return;
      const origin = context.currentTime + 0.03;
      for (const item of queue) {
        const node = context.createBufferSource();
        node.buffer = buffers.get(item.call);
        node.connect(context.destination);
        const from = Math.max(start, item.at);
        node.start(origin + (from - start) / 1000, (item.start + from - item.at) / 1000, (item.until - from) / 1000);
        session.sources.push(node);
      }
      function tick() {
        const now = start + Math.max(0, millis(context.currentTime - origin));
        seek(Math.min(now, duration));
        if (now >= duration) pause();
        else session.frame = requestAnimationFrame(tick);
      }
      tick();
    } catch {
      if (session !== playback) return;
      pause();
      $("audio-error").textContent = "Audio unavailable. Try again or use the slider to preview captions.";
    }
  }

  function captions(format) {
    const vtt = format === "vtt";
    function stamp(ms) {
      const iso = new Date(ms).toISOString().slice(11, 23);
      return vtt ? iso : iso.replace(".", ",");
    }
    const cues = cut.map((item, i) =>
      (vtt ? "" : (i + 1) + "\n") + stamp(item.at) + " --> " + stamp(item.captionEnd) + "\n" + item.call.text);
    return (vtt ? "WEBVTT\n\n" : "") + cues.join("\n\n") + "\n";
  }

  function editList(format) {
    const entries = cut.map(({call, start, end, at, until}, i) => ({
      row: i + 1, clip_id: call.clip_id, sha256: call.sha256, driver: call.driver,
      source_start: start / 1000, source_end: end / 1000,
      timeline_start: at / 1000, timeline_end: until / 1000, note: ""
    }));
    if (format === "json") {
      return JSON.stringify({schema_version: 1, kind: "edit_list", title: "Untitled", gap_seconds: 0, entries}, null, 2) + "\n";
    }
    const rows = [Object.keys(entries[0]), ...entries.map(entry =>
      Object.entries(entry).map(([key, value]) => key !== "row" && Number.isInteger(value) ? value.toFixed(1) : value))];
    return rows.map(row => row.map(value => '"' + String(value).replaceAll('"', '""') + '"').join(",")).join("\n") + "\n";
  }

  function download(format) {
    const text = format === "srt" || format === "vtt" ? captions(format) : editList(format);
    const link = element("a");
    link.href = URL.createObjectURL(new Blob([text], {type: "application/octet-stream"}));
    link.download = "westhaven." + format;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }

  $("copy-commands").onclick = event => window.siteCopy(event.currentTarget, $("commands").textContent);
  $("share").onclick = event => {
    const url = new URL(location.pathname, location.origin);
    url.searchParams.set("q", query.value);
    window.siteCopy(event.currentTarget, url.href);
  };
  $("examples").onclick = event => {
    if (!event.target.matches("button")) return;
    query.value = event.target.hasAttribute("data-all") ? "" : event.target.textContent;
    search();
  };
  query.oninput = search;
  $("reset").onclick = reset;
  play.onclick = preview;
  scrub.oninput = () => { pause(); seek(millis(scrub.value)); };
  window.addEventListener("pagehide", pause);
  for (const action of document.querySelectorAll("[data-format]")) {
    action.onclick = () => download(action.dataset.format);
  }

  fetch("data/westhaven/calls.json").then(response => response.json()).then(data => {
    calls = data.map((call, i) => ({
      ...call, cue: millis(call.end), limit: millis(call.duration_seconds),
      time: call.date.slice(11, 19), src: "data/westhaven/clips/riv-0" + (i + 1) + ".mp3"
    }));
    query.value = (new URLSearchParams(location.search).get("q") ?? "back straight").slice(0, 120);
    reset();
    $("loading").hidden = true;
    document.querySelector(".workbench").hidden = false;
  }).catch(() => {
    $("loading").textContent = "Couldn’t load the calls. Reload the page or try the local sample below.";
  });
})();
