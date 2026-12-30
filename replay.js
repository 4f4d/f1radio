"use strict";

(() => {
  const el = id => document.getElementById(id);
  const transport = el("transport");
  const position = el("position");
  const warning = el("loading");
  const fast = el("fast");
  const duration = Number(position.max);
  const origin = Date.parse("2026-07-19T15:24:15Z");
  const course = el("lap");
  const length = course.getTotalLength();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const timer = seconds => Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
  const utc = seconds => new Date(origin + seconds * 1000).toISOString().slice(11,19);
  const files = "data/westhaven/";
  let calls;
  let buffers;
  let context;
  let sources = [];
  let elapsed = 0;
  let frame;
  let generation = 0;
  let playing = false;
  let previousIndex = -2;
  let lastClock;

  function render(seconds) {
    elapsed = Math.min(duration, Math.max(0, seconds));
    const current = calls.findLastIndex(call => call.start <= elapsed);
    if (current !== previousIndex) {
      previousIndex = current;
      el("heard").textContent = (current + 1) + " / " + calls.length;
      calls.forEach((call, index) => {
        call.message.textContent = index <= current ? call.text : "Jump to call " + (index + 1);
        if (index === current) call.button.setAttribute("aria-current", "true");
        else call.button.removeAttribute("aria-current");
      });
      el("previous").disabled = current < 0;
      el("next").disabled = current === calls.length - 1;
    }
    const active = calls[current];
    const line = active && elapsed < active.start + active.duration_seconds ? active.text : "";
    if (el("broadcast").textContent !== line) el("broadcast").textContent = line;
    if (Math.floor(elapsed) !== lastClock) {
      lastClock = Math.floor(elapsed);
      el("clock").textContent = utc(elapsed) + " UTC";
      el("elapsed").textContent = timer(elapsed) + " / " + timer(duration);
      position.setAttribute("aria-valuetext", timer(elapsed) + ", " + utc(elapsed) + " UTC");
    }
    position.value = elapsed;
    // The circuit is illustrative. Both back-straight calls land at the same bend.
    const distance = length * ((elapsed + 16) % 90) / 90;
    const point = course.getPointAtLength(distance);
    el("car").setAttribute("transform", "translate(" + point.x + " " + point.y + ")");
    el("progress").setAttribute("stroke-dasharray", distance + " " + length);
    if (!playing) transport.textContent = elapsed === duration ? "Replay" : "Play";
  }

  function stop() {
    generation++;
    playing = false;
    cancelAnimationFrame(frame);
    for (const node of sources) node.stop();
    sources = [];
    transport.textContent = elapsed === duration ? "Replay" : "Play";
  }

  async function decode(call) {
    const response = await fetch(files + call.path);
    if (!response.ok) throw new Error("Missing audio");
    return context.decodeAudioData(await response.arrayBuffer());
  }

  // Schedule the six buffers on the audio clock. Only silent intervals accelerate.
  async function start() {
    stop();
    if (elapsed >= duration) render(0);
    const request = generation;
    playing = true;
    transport.textContent = "Pause";
    warning.hidden = true;
    try {
      context ??= new AudioContext();
      await context.resume();
      if (request !== generation) return;
      if (!buffers) {
        const decoded = await Promise.all(calls.map(decode));
        if (request !== generation) return;
        buffers = decoded;
      }
      const segments = [];
      let when = context.currentTime + .035;
      let cursor = elapsed;
      function segment(end, speed) {
        if (end <= cursor) return;
        segments.push({cursor, when, speed});
        when += (end - cursor) / speed;
        cursor = end;
      }
      const speed = fast.checked ? 12 : 1;
      calls.forEach((call, i) => {
        const end = call.start + call.duration_seconds;
        if (end <= cursor) return;
        segment(call.start, speed);
        const node = context.createBufferSource();
        node.buffer = buffers[i];
        node.connect(context.destination);
        node.start(when, cursor - call.start, end - cursor);
        sources.push(node);
        segment(end, 1);
      });
      segment(duration, speed);
      const tick = () => {
        const now = context.currentTime;
        if (now >= when) {
          stop();
          render(duration);
          return;
        }
        const part = segments.findLast(item => item.when <= now);
        if (part) {
          const next = part.cursor + (now - part.when) * part.speed;
          if (!reduced.matches || next - elapsed >= .5) render(next);
        }
        frame = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      if (request !== generation) return;
      stop();
      buffers = undefined;
      warning.hidden = false;
      warning.textContent = "Audio unavailable. Scrub the clock to read the calls, or retry playback.";
    }
  }

  function jump(seconds) {
    const resume = playing;
    stop();
    render(seconds);
    if (resume) start();
  }

  function init([texts, race, lines]) {
    const markers = lines.trim().split("\n").map(line => JSON.parse(line));
    calls = markers.map((batch, i) => {
      const call = texts.find(item => item.clip_id === batch.markers[0].clip_id);
      const start = batch.elapsed_seconds;
      const tick = document.createElement("i");
      tick.style.left = start / duration * 100 + "%";
      el("points").append(tick);
      const item = document.createElement("li");
      const button = document.createElement("button");
      const time = document.createElement("time");
      const message = document.createElement("span");
      time.textContent = utc(start);
      time.dateTime = batch.utc;
      button.append(time, message);
      button.addEventListener("click", () => jump(start));
      item.append(button);
      el("log").append(item);
      return {start, button, message, path: race.clips[i].local_path, ...call};
    });
    const t = Number(new URLSearchParams(location.search).get("t") ?? "115");
    render(Number.isFinite(t) && t >= 0 && t <= duration ? t : 115);
    el("replay").hidden = false;
    warning.hidden = true;
    transport.onclick = () => playing ? stop() : start();
    position.oninput = () => { stop(); render(Number(position.value)); };
    fast.onchange = () => { if (playing) start(); };
    el("previous").onclick = () => jump(calls.findLast(c => c.start < elapsed - .5)?.start ?? 0);
    el("next").onclick = () => jump(calls.find(c => c.start > elapsed)?.start ?? duration);
    el("moment").onclick = event => {
      const url = new URL(location.pathname, location.origin);
      url.searchParams.set("t", Math.floor(elapsed * 10) / 10);
      window.siteCopy(event.currentTarget, url.href);
    };
    document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
    window.addEventListener("pagehide", stop);
  }

  for (const button of document.querySelectorAll(".recipe button")) {
    button.onclick = () => window.siteCopy(button, button.previousElementSibling.textContent);
  }
  warning.hidden = false;
  warning.textContent = "Loading replay…";
  Promise.all(["calls.json", "race.json", "markers.jsonl"].map(async file => {
    const response = await fetch(files + file);
    if (!response.ok) throw new Error("Missing data");
    return file.endsWith(".jsonl") ? response.text() : response.json();
  })).then(init).catch(() => {
    warning.textContent = "Couldn’t load the replay. Reload the page or download the project below.";
  });
})();
