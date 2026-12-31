"use strict";
(() => {
  const $ = (id) => document.getElementById(id),
    q = (id) => $(id),
    reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let session = null,
    calls = [],
    audio = null,
    playing = false,
    frame = 0,
    token = 0,
    elapsed = 0,
    offset = 0,
    speed = 12,
    corrections = new Map(),
    active = -1,
    reveal = false,
    miniFrame = 0;
  const sources = [],
    rows = new Map();
  const originalPath = q("lap").getAttribute("d");
  const relative = () => session.calls.every((c) => !c.date);
  const stamp = (t) =>
    relative()
      ? "+" + fmt(t)
      : new Date(session.origin + t * 1000).toISOString().slice(11, 19);
  const fmt = (t) =>
    Math.floor(Math.max(0, t) / 60) +
    ":" +
    String(Math.floor(Math.max(0, t) % 60)).padStart(2, "0");
  const startOf = (c) => c.start + offset + (corrections.get(c.clip_id) || 0),
    endOf = (c) => startOf(c) + c.duration_seconds;
  const max = () => Number(q("position").max);
  function setRangeProgress(input, value) {
    const min = Number(input.min || 0),
      maxValue = Number(input.max || 100),
      span = maxValue - min,
      percent = span > 0 ? Math.max(0, Math.min(100, ((value - min) / span) * 100)) : 0;
    input.style.setProperty("--progress", percent + "%");
  }
  function syncMini() {
    const compact = matchMedia(
      "(max-width: 800px), (max-width: 1000px) and (max-height: 500px) and (orientation: landscape)",
    ).matches;
    const map = document.querySelector(".map"),
      box = map?.getBoundingClientRect(),
      mapVisible = !!box && box.bottom > 12 && box.top < innerHeight - 72;
    q("mini-player").hidden = !calls.length || !compact || mapVisible;
  }
  function queueMiniSync() {
    if (miniFrame) return;
    miniFrame = requestAnimationFrame(() => {
      miniFrame = 0;
      syncMini();
    });
  }
  const fingerprint = (value) => {
    let a = 2166136261,
      b = 2246822519;
    for (let i = 0; i < value.length; i++) {
      const code = value.charCodeAt(i);
      a = Math.imul(a ^ code, 16777619);
      b = Math.imul(b ^ code, 3266489917);
    }
    return (
      (a >>> 0).toString(16).padStart(8, "0") +
      (b >>> 0).toString(16).padStart(8, "0")
    );
  };
  const sessionKey = () =>
    fingerprint(
      JSON.stringify([
        session.year ?? null,
        session.race || "",
        session.session_type || "",
        session.calls.map((call) => [
          call.clip_id,
          call.date,
          call.offset,
          call.start,
        ]),
      ]),
    );
  function stop() {
    token++;
    playing = false;
    cancelAnimationFrame(frame);
    for (const n of sources.splice(0)) {
      try {
        n.stop();
      } catch {}
    }
    q("transport").textContent = elapsed >= max() ? "Replay" : "Play";
    q("mini-transport").textContent = q("transport").textContent;
  }
  function context(c) {
    const line = q("next-event");
    const ev = c?.events?.join(" · "),
      next = reveal && session.events?.find((x) => x.start >= startOf(c || {}));
    line.hidden = !ev && !next;
    line.textContent = ev
      ? "Race context · " + ev
      : next
        ? "What happened next · " + next.text
        : "";
    q("lap-context").textContent =
      c?.lap != null ? "Lap " + c.lap : "Session timeline";
    q("track-context").textContent =
      [
        c?.driver,
        c?.position != null ? "P" + c.position : "",
        c?.compound,
        c?.gap,
      ]
        .filter(Boolean)
        .join(" · ") ||
      (session.demo ? "RIV · illustrative" : "Session position");
  }
  function drawCircuit(points) {
    const p = q("lap");
    const valid =
      Array.isArray(points) &&
      points.length > 2 &&
      points.every(
        (point) =>
          Array.isArray(point) &&
          point.length === 2 &&
          point.every(Number.isFinite),
      );
    q("track").hidden = !valid && !session.demo;
    q("session-trace").hidden = valid || !!session.demo;
    q("track").style.display = !valid && !session.demo ? "none" : "";
    q("session-trace").style.display = valid || session.demo ? "none" : "";
    if (!valid) p.setAttribute("d", originalPath);
    q("track-label").style.display = session.demo ? "" : "none";
    q("track").querySelector(":scope > path").style.display = session.demo
      ? ""
      : "none";
    if (valid) {
      const xs = points.map((a) => a[0]),
        ys = points.map((a) => a[1]),
        loX = Math.min(...xs),
        hiX = Math.max(...xs),
        loY = Math.min(...ys),
        hiY = Math.max(...ys),
        scale = Math.min(
          560 / Math.max(1, hiX - loX),
          230 / Math.max(1, hiY - loY),
        );
      p.setAttribute(
        "d",
        "M" +
          points
            .map(([x, y]) =>
              [40 + (x - loX) * scale, 25 + (y - loY) * scale].join(" "),
            )
            .join(" L") +
          " Z",
      );
      q("track-label").textContent = "Circuit outline";
    } else
      q("track-label").textContent = session.demo
        ? "Back straight"
        : "Session timing";
    q("track").setAttribute(
      "aria-label",
      valid ? "Session circuit outline" : "Illustrative Westhaven circuit",
    );
  }
  function setSession(s) {
    stop();
    session = s;
    calls = (s?.calls || []).slice();
    offset = 0;
    corrections.clear();
    active = -2;
    reveal = q("spoilers").checked = false;
    q("offset").value = "0";
    labelOffset();
    q("replay").hidden = !calls.length;
    syncMini();
    q("loading").hidden = !!calls.length;
    q("log").replaceChildren();
    q("points").replaceChildren();
    q("broadcast").textContent = "";
    rows.clear();
    q("moment").hidden = !!s.private;
    q("timing-corrections").hidden = !calls.length;
    q("moment").textContent = s.private
      ? "Private session"
      : "Copy replay link";
    if (!calls.length) {
      q("loading").textContent =
        "Choose local session recordings to open Replay.";
      q("export-corrections").disabled = true;
      return;
    }
    q("race-title").textContent =
      (s.demo ? "Westhaven" : s.name) ||
      [s.year, s.race, s.session_type].filter(Boolean).join(" · ") ||
      "Race session";
    q("session-eyebrow").textContent = s.demo
      ? "FICTIONAL DEMO"
      : [s.year, s.session_type].filter(Boolean).join(" · ").toUpperCase();
    q("session-note").textContent = s.demo
      ? "Westhaven uses fictional calls and an illustrative circuit. Real-session audio stays on this device."
      : "Audio stays on this device. Corrections contain clip IDs and offsets, never recordings or local paths.";
    q("position").max = String(s.duration || Math.max(1, ...calls.map(endOf)));
    drawCircuit(s.circuit);
    const ds = [...new Set(calls.map((c) => c.driver).filter(Boolean))],
      base = s.driver || ds[0] || "";
    q("compare-driver").replaceChildren(
      ...ds
        .filter((d) => d !== base)
        .map((d) => {
          const o = document.createElement("option");
          o.value = o.textContent = d;
          return o;
        }),
    );
    q("compare").closest("label").hidden = ds.length < 2;
    q("compare").disabled = ds.length < 2;
    q("compare").checked = false;
    q("compare-driver-wrap").hidden = true;
    const p = new URLSearchParams(location.search),
      t = p.has("t") ? Number(p.get("t")) : s.demo ? 115 : 0,
      o = Number(p.get("offset"));
    if (Number.isFinite(o) && Math.abs(o) <= 30) {
      offset = o;
      q("offset").value = String(o);
      labelOffset();
    }
    renderRows();
    render(Number.isFinite(t) && t >= 0 ? t : 0);
    q("export-corrections").disabled = false;
    q("correction-status").textContent =
      "Corrections stay on this device until exported";
  }
  function renderRows() {
    q("points").replaceChildren();
    q("log").replaceChildren();
    rows.clear();
    const compare = q("compare").checked,
      sel = q("compare-driver").value;
    const main = session.driver || session.calls.find((c) => c.driver)?.driver;
    calls = session.calls.filter((c) =>
      compare
        ? c.driver === main || c.driver === sel
        : !session.driver || c.driver === session.driver,
    );
    calls.sort((a, b) => startOf(a) - startOf(b));
    q("driver-lanes").textContent = compare
      ? main + " and " + sel + " · playback follows both drivers"
      : "";
    q("position").max = String(
      Math.max(1, session.duration, ...calls.map(endOf)),
    );
    active = -2;
    for (const c of calls) {
      const li = document.createElement("li"),
        b = document.createElement("button"),
        time = document.createElement("time"),
        driver = document.createElement("span"),
        text = document.createElement("span"),
        meta = document.createElement("small");
      b.type = "button";
      b.dataset.clip = c.clip_id;
      time.dateTime = c.date || "";
      time.textContent = stamp(startOf(c));
      driver.className = "driver-code";
      driver.textContent = c.driver || "—";
      text.className = "message";
      text.textContent =
        reveal || startOf(c) <= elapsed
          ? c.text || (c.src ? "Transcript unavailable" : "Audio unavailable")
          : "Upcoming call · " + (c.driver || "driver");
      meta.textContent = [
        c.timing === "published" ? "" : c.timing,
        c.lap != null ? "Lap " + c.lap : "",
        c.position != null ? "P" + c.position : "",
        c.compound,
        c.events?.join(" · "),
        ["silent", "corrupt", "missing"].includes(c.quality)
          ? "Audio " + c.quality
          : "",
      ]
        .filter(Boolean)
        .join(" · ");
      b.append(time, driver, text);
      if (meta.textContent) b.append(meta);
      b.onclick = () => jump(startOf(c));
      li.dataset.driver = c.driver || "";
      li.append(b);
      q("log").append(li);
      rows.set(c.clip_id, { b, text, call: c, meta });
      const mark = document.createElement("i");
      mark.style.left =
        Math.max(0, Math.min(100, (startOf(c) / max()) * 100)) + "%";
      mark.title = (c.driver || "Radio") + " " + time.textContent;
      q("points").append(mark);
    }
  }
  function render(t) {
    if (!session) return;
    elapsed = Math.max(0, Math.min(max(), t));
    const i = calls.findLastIndex((c) => startOf(c) <= elapsed),
      c = calls[i];
    if (i !== active) {
      active = i;
      q("heard").textContent = Math.max(0, i + 1) + " / " + calls.length;
      for (const r of rows.values()) {
        const call = r.call;
        r.meta.hidden = !reveal && startOf(call) > elapsed;
        if (call === c) r.b.setAttribute("aria-current", "true");
        else r.b.removeAttribute("aria-current");
        r.text.textContent =
          reveal || startOf(call) <= elapsed
            ? call.text ||
              (call.src ? "Transcript unavailable" : "Audio unavailable")
            : "Upcoming call · " + (call.driver || "driver");
      }
      q("previous").disabled = i < 0;
      q("next").disabled = i >= calls.length - 1;
      q("mini-next").disabled = q("next").disabled;
      context(c);
      q("clip-correction").hidden = !c;
      q("correction-driver").textContent = c
        ? (c.driver || "Selected call") + " · " + stamp(startOf(c))
        : "Select a call";
      const adjustment = c ? corrections.get(c.clip_id) || 0 : 0;
      q("clip-offset").textContent =
        (adjustment > 0 ? "+" : "") + adjustment.toFixed(1) + " s";
    }
    q("broadcast").textContent =
      c && elapsed < endOf(c)
        ? c.text || (c.src ? "Playing radio audio" : "No audio for this call")
        : "";
    q("mini-driver").textContent =
      c?.driver || (session.demo ? "RIV" : "Radio");
    q("mini-message").textContent =
      c?.text || (c?.src ? "Transcript unavailable" : "Select a call");
    q("mini-transport").textContent = playing
      ? "Pause"
      : elapsed >= max()
        ? "Replay"
        : "Play";
    q("clock").textContent = stamp(elapsed) + (relative() ? "" : " UTC");
    q("elapsed").textContent = fmt(elapsed) + " / " + fmt(max());
    q("position").value = String(elapsed);
    setRangeProgress(q("position"), elapsed);
    q("position").setAttribute(
      "aria-valuetext",
      fmt(elapsed) + ", " + stamp(elapsed) + (relative() ? "" : " UTC"),
    );
    const path = q("lap"),
      len = path.getTotalLength(),
      d = len * (session.demo ? ((elapsed + 16) % 90) / 90 : elapsed / max()),
      pt = path.getPointAtLength(d);
    q("car").setAttribute("transform", "translate(" + pt.x + " " + pt.y + ")");
    q("progress").setAttribute("stroke-dasharray", d + " " + len);
    if (!session.demo && !session.circuit?.length)
      q("trace-progress").style.width = (elapsed / max()) * 100 + "%";
    if (!playing)
      q("transport").textContent = elapsed >= max() ? "Replay" : "Play";
  }
  function wallFor(t, from = 0) {
    let wall = 0,
      cursor = from;
    for (const c of calls) {
      const a = startOf(c),
        b = endOf(c);
      if (b <= cursor) continue;
      if (a > cursor) {
        const e = Math.min(t, a);
        wall += (e - cursor) / speed;
        cursor = e;
        if (t <= a) return wall;
      }
      if (cursor < b) {
        const e = Math.min(t, b);
        wall += e - cursor;
        cursor = e;
        if (t <= b) return wall;
      }
    }
    return wall + Math.max(0, t - cursor) / speed;
  }
  function timelineAt(w, from) {
    let cursor = from,
      rem = w;
    for (const c of calls) {
      const a = startOf(c),
        b = endOf(c);
      if (b <= cursor) continue;
      if (a > cursor) {
        const gap = a - cursor,
          d = gap / speed;
        if (rem < d) return cursor + rem * speed;
        rem -= d;
        cursor = a;
      }
      if (cursor < b) {
        const dur = b - cursor;
        if (rem < dur) return cursor + rem;
        rem -= dur;
        cursor = b;
      }
    }
    return Math.min(max(), cursor + rem * speed);
  }
  async function buffer(c) {
    return window.radioSession.buffer(c, audio);
  }
  async function play() {
    stop();
    if (elapsed >= max()) render(0);
    const my = token;
    playing = true;
    q("transport").textContent = "Pause";
    try {
      audio ??= new AudioContext();
      await audio.resume();
      q("loading").hidden = true;
      const origin = elapsed;
      let began,
        index = 0,
        loading = false;
      // Schedule a short lookahead, so long sessions can play before the last MP3 decodes.
      const schedule = async () => {
        if (loading || my !== token) return;
        loading = true;
        try {
          while (index < calls.length && my === token) {
            const c = calls[index];
            if (
              began !== undefined &&
              wallFor(Math.max(origin, startOf(c)), origin) >
                audio.currentTime - began + 7
            )
              break;
            index++;
            if (!c.src || endOf(c) <= origin) continue;
            let buf;
            try {
              buf = await buffer(c);
            } catch {
              continue;
            }
            if (my !== token) return;
            const from = Math.max(origin, startOf(c));
            if (from >= endOf(c)) continue;
            began ??= audio.currentTime + 0.015;
            const when = began + wallFor(from, origin);
            const n = audio.createBufferSource();
            n.buffer = buf;
            n.connect(audio.destination);
            n.start(when, from - startOf(c), endOf(c) - from);
            sources.push(n);
            n.onended = () => {
              const at = sources.indexOf(n);
              if (at >= 0) sources.splice(at, 1);
            };
          }
        } finally {
          loading = false;
        }
      };
      await schedule();
      if (my !== token) return;
      const tick = () => {
        if (!playing || my !== token) return;
        if (index < calls.length && !loading)
          schedule().catch(() => {
            if (my === token) {
              stop();
              q("loading").hidden = false;
              q("loading").textContent =
                "Check the selected audio and try again.";
            }
          });
        const t = timelineAt(Math.max(0, audio.currentTime - began), origin);
        if (!reduced.matches || t - elapsed >= 0.3) render(t);
        if (t >= max()) {
          stop();
          render(max());
          return;
        }
        frame = requestAnimationFrame(tick);
      };
      if (!sources.length) {
        stop();
        q("loading").hidden = false;
        q("loading").textContent =
          "No playable audio at this position. Choose another call or check the imported recordings.";
        return;
      }
      tick();
    } catch {
      if (my !== token) return;
      stop();
      q("loading").hidden = false;
      q("loading").textContent =
        "Audio is unavailable. Check this local recording and try again.";
    }
  }
  function jump(t) {
    const resume = playing;
    stop();
    render(t);
    if (resume) play();
  }
  function labelOffset() {
    q("offset-summary").textContent =
      (offset > 0 ? "+" : "") + offset.toFixed(1) + " s";
    setRangeProgress(q("offset"), offset);
  }
  function nudgeSelected(delta) {
    const c = calls[active];
    if (!c) return;
    const resume = playing;
    stop();
    const value =
      Math.round(
        Math.max(
          -120,
          Math.min(120, (corrections.get(c.clip_id) || 0) + delta),
        ) * 10,
      ) / 10;
    corrections.set(c.clip_id, value);
    // Keep the selected call under the playhead when its corrected start moves.
    elapsed = Math.max(0, Math.min(max(), elapsed + delta));
    active = -1;
    renderRows();
    render(elapsed);
    q("correction-status").textContent =
      "Adjusted playback for " +
      (c.driver || "this call") +
      ". Export to keep this adjustment.";
    if (resume) play();
  }
  function exportFile() {
    const data = {
        schema_version: 1,
        kind: "f1radio_timing_corrections",
        session_id: sessionKey(),
        global_offset_seconds: offset,
        corrections: [...corrections].map(([clip_id, offset_seconds]) => ({
          clip_id: fingerprint(clip_id),
          offset_seconds,
        })),
      },
      a = document.createElement("a"),
      url = URL.createObjectURL(
        new Blob([JSON.stringify(data, null, 2) + "\n"], {
          type: "application/json",
        }),
      );
    a.href = url;
    a.download = "f1radio-timing-corrections.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  q("transport").onclick = () => (playing ? stop() : play());
  q("mini-transport").onclick = () => (playing ? stop() : play());
  q("mini-next").onclick = () => q("next").click();
  q("position").oninput = () => {
    const resume = playing;
    stop();
    render(Number(q("position").value));
    if (resume) play();
  };
  addEventListener("scroll", queueMiniSync, { passive: true });
  addEventListener("resize", queueMiniSync, { passive: true });
  q("gap-speed").onchange = () => {
    speed = Number(q("gap-speed").value);
    if (playing) play();
  };
  q("offset").oninput = () => {
    const resume = playing;
    stop();
    offset = Number(q("offset").value);
    active = -1;
    labelOffset();
    renderRows();
    render(elapsed);
    if (resume) play();
  };
  q("offset-back").onclick = () => {
    q("offset").value = String(Math.max(-30, offset - 0.1));
    q("offset").dispatchEvent(new Event("input"));
  };
  q("offset-forward").onclick = () => {
    q("offset").value = String(Math.min(30, offset + 0.1));
    q("offset").dispatchEvent(new Event("input"));
  };
  q("clip-back").onclick = () => nudgeSelected(-0.1);
  q("clip-forward").onclick = () => nudgeSelected(0.1);
  q("previous").onclick = () =>
    jump(
      calls.filter((c) => startOf(c) < elapsed - 0.5).at(-1)
        ? startOf(calls.filter((c) => startOf(c) < elapsed - 0.5).at(-1))
        : 0,
    );
  q("next").onclick = () =>
    jump(
      startOf(
        calls.find((c) => startOf(c) > elapsed) ?? {
          start: max(),
          clip_id: "",
        },
      ),
    );
  q("spoilers").onchange = () => {
    reveal = q("spoilers").checked;
    renderRows();
    render(elapsed);
  };
  q("compare").onchange = () => {
    q("compare-driver-wrap").hidden = !q("compare").checked;
    updateComparison();
  };
  function updateComparison() {
    const resume = playing;
    stop();
    renderRows();
    render(elapsed);
    if (resume) play();
  }
  q("compare-driver").onchange = updateComparison;
  q("moment").onclick = (e) => {
    if (session?.private) return;
    const u = new URL(location.href);
    u.searchParams.set("t", String(elapsed.toFixed(1)));
    u.searchParams.delete("offset");
    if (offset) u.searchParams.set("offset", offset.toFixed(1));
    window.siteCopy(e.currentTarget, u.href);
  };
  q("export-corrections").onclick = exportFile;
  q("import-corrections").onchange = async (e) => {
    try {
      const file = e.target.files[0];
      if (!file) return;
      if (file.size > 1024 * 1024)
        throw Error("Choose a correction file under 1 MB.");
      const d = JSON.parse(await file.text());
      if (
        d.schema_version !== 1 ||
        d.kind !== "f1radio_timing_corrections" ||
        d.session_id !== sessionKey() ||
        !Array.isArray(d.corrections) ||
        d.corrections.length > session.calls.length ||
        !Number.isFinite(d.global_offset_seconds ?? 0) ||
        Math.abs(d.global_offset_seconds ?? 0) > 30
      )
        throw Error("Correction file does not match this session.");
      const map = new Map();
      for (const c of d.corrections) {
        const localId = session.calls.find(
          (call) => fingerprint(call.clip_id) === c.clip_id,
        )?.clip_id;
        if (
          !localId ||
          map.has(localId) ||
          !Number.isFinite(c.offset_seconds) ||
          Math.abs(c.offset_seconds) > 120
        )
          throw Error("Clip ID or timing offset is invalid.");
        map.set(localId, c.offset_seconds);
      }
      stop();
      corrections = map;
      offset = d.global_offset_seconds ?? 0;
      q("offset").value = String(offset);
      labelOffset();
      active = -1;
      renderRows();
      render(elapsed);
      q("correction-status").textContent =
        "Loaded " + map.size + " timing correction(s).";
    } catch (err) {
      q("correction-status").textContent =
        err.message || "Could not load corrections";
    }
    e.target.value = "";
  };
  let swipe = null;
  const log = q("log");
  log.addEventListener("pointerdown", (e) => {
    swipe = e.isPrimary && e.pointerType === "touch"
      ? { id: e.pointerId, x: e.clientX, y: e.clientY }
      : null;
  });
  log.addEventListener("pointercancel", () => { swipe = null; });
  log.addEventListener("lostpointercapture", () => { swipe = null; });
  log.addEventListener("pointerup", (e) => {
    if (swipe?.id !== e.pointerId) return;
    const dx = e.clientX - swipe.x;
    const dy = e.clientY - swipe.y;
    swipe = null;
    if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.5)
      (dx < 0 ? q("next") : q("previous")).click();
  });
  addEventListener("radio:stop", stop);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stop();
  });
  addEventListener("pagehide", stop);
  if (window.radioSession?.onChange) window.radioSession.onChange(setSession);
})();
