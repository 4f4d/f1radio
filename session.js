"use strict";
(() => {
  const mount = document.getElementById("session-picker");
  if (!mount) return;
  const cap = 180,
    maxBytes = 256 * 1024 * 1024;
  const urls = new Set(),
    listeners = new Set(),
    decodedCache = new Map();
  let current = null,
    files = new Map(),
    prefix = "",
    remembered = false,
    generation = 0;
  const root = document.createElement("section");
  root.className = "session-picker";
  root.setAttribute("aria-label", "Radio session");
  const heading = document.createElement("div");
  heading.className = "session-heading";
  const kicker = document.createElement("span");
  kicker.className = "session-kicker";
  kicker.textContent = "Session";
  const title = document.createElement("strong");
  title.id = "active-session";
  title.textContent = "Opening session";
  heading.append(kicker, title);
  const actions = document.createElement("div");
  actions.className = "session-actions";
  const button = (text, cls) => {
    const el = document.createElement("button");
    el.type = "button";
    el.className = cls;
    el.textContent = text;
    return el;
  };
  const open = button("Open files", "secondary");
  open.setAttribute(
    "aria-label",
    "Open files — select MP3 recordings and a timeline",
  );
  const save = button("Remember on this device", "secondary");
  const forget = button("Forget saved session", "secondary");
  const sample = button("Use sample", "session-sample");
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".mp3,.json,audio/mpeg,application/json";
  input.multiple = true;
  input.hidden = true;
  const status = document.createElement("span");
  status.id = "session-status";
  status.className = "session-status";
  status.setAttribute("role", "status");
  actions.append(open, save, forget, sample);
  root.append(heading, actions, input, status);
  mount.replaceChildren(root);
  const say = (text) => {
    status.textContent = text;
  };
  open.onclick = () => input.click();
  save.onclick = saveLocal;
  forget.onclick = forgetLocal;

  const baseName = (s) =>
    String(s || "")
      .replaceAll("\\", "/")
      .split("/")
      .pop()
      .slice(0, 180);
  const safe = (s, n = 180) => (typeof s === "string" ? s.slice(0, n) : "");
  const dateIso = (s) =>
    Number.isFinite(Date.parse(s)) ? new Date(s).toISOString() : "";
  const num = (x, d = 0) =>
    Number.isFinite(Number(x)) && Number(x) >= 0 ? Number(x) : d;
  function clear() {
    dispatchEvent(new Event("radio:stop"));
    for (const u of urls) URL.revokeObjectURL(u);
    urls.clear();
    decodedCache.clear();
    files = new Map();
  }
  function publish(session) {
    current = session;
    title.textContent = session.name;
    save.hidden = !!session.demo || !!session.server || !session.calls.length;
    forget.hidden = !remembered || !!session.server;
    sample.hidden = !!session.demo || !!prefix;
    if (session.private) {
      const url = new URL(location.href);
      for (const key of ["q", "demo", "offset", "t"])
        url.searchParams.delete(key);
      history.replaceState(null, "", url);
    }
    document.documentElement.dataset.radioSource = session.demo
      ? "sample"
      : session.server
        ? "local-server"
        : "local-files";
    for (const fn of listeners) fn(session);
  }
  function normalize(items, meta = {}) {
    if (!Array.isArray(items) || items.length > cap)
      throw new Error("Choose a timeline with 180 calls or fewer.");
    let origin = Number(meta.origin);
    const rows = items.map((raw, i) => {
      if (!raw || typeof raw !== "object" || Array.isArray(raw))
        throw new Error("Timeline contains an invalid call.");
      const date = dateIso(raw.date || raw.utc || raw.timestamp);
      const segment =
        raw.segment && typeof raw.segment === "object" ? raw.segment : null;
      const offset = num(
        segment ? (segment.start_seconds ?? segment.start) : raw.offset,
      );
      const endSegment = segment
        ? Number(segment.end_seconds ?? segment.end)
        : Number(raw.end_seconds);
      const file = baseName(
        raw.filename || raw.local_path || raw.audio_path || raw.path,
      );
      const startRaw = Number(raw.start);
      return {
        raw,
        i,
        file,
        date,
        offset,
        start: Number.isFinite(startRaw) && startRaw >= 0 ? startRaw : null,
        duration:
          Number.isFinite(endSegment) && endSegment > offset
            ? endSegment - offset
            : num(raw.duration_seconds || raw.duration),
      };
    });
    if (!Number.isFinite(origin) || origin <= 0) {
      const dates = rows
        .map((r) => r.date && Date.parse(r.date))
        .filter(Number.isFinite);
      origin = dates.length ? Math.min(...dates) : Date.now();
    }
    for (const r of rows)
      if (r.start === null)
        r.start = r.date
          ? (Date.parse(r.date) - origin) / 1000
          : r.i
            ? rows[r.i - 1].start + rows[r.i - 1].duration
            : 0;
    rows.sort((a, b) => a.start - b.start || a.i - b.i);
    const seenIds = new Map();
    const calls = rows.map((r) => {
      const x = r.raw;
      let src =
        meta.server &&
        typeof x.src === "string" &&
        /^media\/[0-9]+\.mp3$/.test(x.src)
          ? x.src
          : "";
      if (!src && r.file && files.has(r.file)) {
        src = URL.createObjectURL(files.get(r.file));
        urls.add(src);
      }
      const identity =
        safe(x.clip_id || x.id, 180) || (r.file ? r.file : "radio") + "#" + r.i;
      const occurrence = (seenIds.get(identity) || 0) + 1;
      seenIds.set(identity, occurrence);
      return {
        date: r.date,
        driver: safe(x.driver || x.driver_code, 30),
        sha256: /^[a-f0-9]{64}$/i.test(x.sha256 || "")
          ? x.sha256.toLowerCase()
          : "",
        driver_number: safe(String(x.driver_number ?? ""), 12),
        clip_id: occurrence === 1 ? identity : identity + "~" + occurrence,
        start: r.start,
        duration_seconds: r.duration,
        offset: r.offset,
        end: Math.min(r.duration, num(x.end ?? x.caption_end, r.duration)),
        text: safe(x.text || x.transcript || x.caption, 1500),
        timing: [
          "published",
          "audio",
          "event",
          "filename",
          "relative",
        ].includes(x.timing)
          ? x.timing
          : r.date
            ? "published"
            : "relative",
        time: r.date
          ? new Date(r.date).toISOString().slice(11, 19)
          : "No timestamp",
        reviewed: !!x.reviewed,
        lap: x.lap ?? x.context?.lap_number ?? null,
        position: x.position ?? x.context?.position ?? null,
        compound: safe(x.compound || x.context?.compound, 32),
        gap: safe(x.gap || x.context?.gap_to_leader, 40),
        events: Array.isArray(x.events || x.context?.events)
          ? (x.events || x.context.events)
              .slice(0, 12)
              .map((e) => safe(typeof e === "string" ? e : e?.text, 150))
              .filter(Boolean)
          : [],
        filename: r.file,
        src,
        quality: src ? "unchecked" : "missing",
      };
    });
    const year = Number(meta.year);
    const requested = new URLSearchParams(location.search).get("driver");
    const driver = calls.some((c) => c.driver === requested) ? requested : "";
    return {
      demo: !!meta.demo,
      server: !!meta.server,
      private: !meta.demo,
      name:
        safe(
          meta.name ||
            [meta.year, meta.race, meta.session_type].filter(Boolean).join(" "),
          120,
        ) || "Local session",
      year: Number.isInteger(year) ? year : null,
      race: safe(meta.race, 100),
      session_type: safe(meta.session_type, 40) || "Race",
      origin,
      duration: Math.max(0, ...calls.map((c) => c.start + c.duration_seconds)),
      calls,
      circuit:
        Array.isArray(meta.circuit) && meta.circuit.length <= 8192
          ? meta.circuit
          : null,
      events: Array.isArray(meta.events)
        ? meta.events
            .slice(0, 2000)
            .filter(
              (e) => Number.isFinite(e?.start) && typeof e.text === "string",
            )
            .map((e) => ({ start: e.start, text: e.text.slice(0, 180) }))
            .sort((a, b) => a.start - b.start)
        : [],
      driver,
      id: safe(meta.id, 180) || safe(meta.name, 180) || "local",
    };
  }
  async function getDemo() {
    const [a, b] = await Promise.all([
      fetch("data/westhaven/calls.json"),
      fetch("data/westhaven/race.json"),
    ]);
    if (!a.ok || !b.ok)
      throw new Error(
        "Sample unavailable here. Open your files or run f1radio studio.",
      );
    const [data, race] = await Promise.all([a.json(), b.json()]);
    const origin = Date.parse(race.replay_origin || "2026-07-19T15:24:15Z");
    const s = normalize(
      data.map((c, i) => ({
        ...c,
        filename: "riv-0" + (i + 1) + ".mp3",
        start: (Date.parse(c.date) - origin) / 1000,
      })),
      {
        demo: true,
        name: "Westhaven · sample",
        year: race.year,
        race: race.race,
        session_type: race.session_type,
        origin,
        duration: 210,
      },
    );
    s.duration = 210;
    s.calls.forEach((c, i) => {
      c.src = "data/westhaven/clips/riv-0" + (i + 1) + ".mp3";
      c.quality = "unchecked";
    });
    return s;
  }
  function parseMeta(json) {
    if (Array.isArray(json?.clips))
      return {
        items: json.recording?.local_path
          ? json.clips.map((c) => ({
              ...c,
              filename: c.filename || c.local_path || json.recording.local_path,
            }))
          : json.clips,
        year: json.year,
        race: json.event_name || json.race,
        session_type: json.session_type,
        name:
          json.name ||
          json.session_label ||
          [json.year, json.event_name || json.race, json.session_type]
            .filter(Boolean)
            .join(" "),
        origin: Date.parse(json.replay_origin || json.origin),
        id: json.id,
        events: json.events,
        circuit: json.circuit,
      };
    if (Array.isArray(json?.clips_index))
      return {
        items: json.clips_index,
        year: json.year,
        race: json.event_name,
        session_type: json.session_type,
        name: json.session_label,
        origin: Date.parse(json.replay_origin || json.origin),
      };
    if (Array.isArray(json?.radio))
      return {
        items: json.radio,
        year: json.year,
        race: json.race,
        session_type: json.session_type,
        name: json.session_label || json.race,
        origin: Date.parse(json.replay_origin || json.origin),
      };
    throw new Error(
      "JSON needs an f1radio timeline or a Race Replay radio index.",
    );
  }
  function readDuration(file) {
    return new Promise((resolve) => {
      const audio = document.createElement("audio");
      const temporary = typeof file !== "string";
      const url = temporary
        ? URL.createObjectURL(file)
        : new URL(file, location.href).href;
      let done = false;
      const finish = (duration) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        audio.removeAttribute("src");
        audio.load();
        if (temporary) URL.revokeObjectURL(url);
        resolve(Number.isFinite(duration) && duration > 0 ? duration : 0);
      };
      const timer = setTimeout(() => finish(0), 8000);
      audio.preload = "metadata";
      audio.onloadedmetadata = () => finish(audio.duration);
      audio.onerror = () => finish(0);
      audio.src = url;
      audio.load();
    });
  }
  async function importFiles(chosen, ticket) {
    const list = [...chosen],
      audio = list.filter((f) => /\.mp3$/i.test(f.name)),
      json = list.filter((f) => /\.json$/i.test(f.name));
    if (!audio.length)
      throw new Error("Select one or more MP3s and an optional timeline JSON.");
    if (audio.length > cap || list.reduce((s, f) => s + f.size, 0) > maxBytes)
      throw new Error("Keep this import under 180 MP3s and 256 MB.");
    if (json.length > 1) throw new Error("Select one timeline JSON at a time.");
    let items, meta;
    if (json.length) {
      if (json[0].size > 8 * 1024 * 1024)
        throw Error("Keep the timeline under 8 MB.");
      meta = parseMeta(JSON.parse(await json[0].text()));
      items = meta.items;
    } else {
      meta = { name: audio.length === 1 ? audio[0].name : "Local MP3 files" };
      items = audio.map((f) => ({
        filename: f.name,
        duration_seconds: 0,
        timing: "relative",
      }));
    }
    if (ticket !== generation) return;
    const names = new Set(audio.map((f) => f.name));
    if (
      items.length > cap ||
      !items.every((c) => c && typeof c === "object" && !Array.isArray(c))
    )
      throw Error("Select a timeline with up to 180 valid calls.");
    if (new Set(audio.map((f) => f.name)).size !== audio.length)
      throw new Error(
        "Two recordings have the same filename. Rename them before opening.",
      );
    const matched = items.filter((c) =>
      names.has(baseName(c.filename || c.local_path || c.audio_path || c.path)),
    ).length;
    if (!matched)
      throw new Error(
        "No recording matched the timeline filenames. Select the MP3 files referenced by that JSON.",
      );
    const durationByName = new Map();
    for (let i = 0; i < audio.length; i += 8) {
      const group = audio.slice(i, i + 8);
      const results = await Promise.all(group.map(readDuration));
      group.forEach((file, index) =>
        durationByName.set(file.name, results[index]),
      );
      if (ticket !== generation) return;
    }
    let relativeStart = 0;
    const prepared = items.map((c) => {
      const file = baseName(
        c.filename ||
          c.local_path ||
          c.audio_path ||
          c.path ||
          c.recording?.local_path,
      );
      const rawDuration = Number(c.duration_seconds || c.duration);
      const duration =
        c.segment || (Number.isFinite(rawDuration) && rawDuration > 0)
          ? rawDuration
          : durationByName.get(file) || 0;
      const dated = Number.isFinite(Date.parse(c.date || c.utc || c.timestamp));
      const anchored = Number.isFinite(Number(c.start)) && Number(c.start) >= 0;
      const row = {
        ...c,
        ...(c.recording?.local_path && !c.filename && !c.local_path
          ? { filename: c.recording.local_path }
          : {}),
        duration_seconds: duration,
      };
      if (!dated && !anchored) {
        row.start = relativeStart;
        row.timing = "relative";
        relativeStart += duration + 0.5;
      }
      return row;
    });
    for (const row of prepared) {
      if (
        row.segment &&
        !(
          Number(row.segment.end_seconds ?? row.segment.end) >
          Number(row.segment.start_seconds ?? row.segment.start)
        )
      )
        throw Error("Check the segment start and end times.");
      if (Number(row.duration_seconds) > 86400 || Number(row.start) > 86400)
        throw Error("Check the session timestamps and durations.");
    }
    if (ticket !== generation) return;
    clear();
    audio.forEach((f) => files.set(f.name, f));
    const s = normalize(prepared, meta);
    s.id = "local-" + (crypto.randomUUID ? crypto.randomUUID() : Date.now());
    publish(s);
    say(
      matched +
        " of " +
        s.calls.length +
        " calls matched. Files stay in this browser.",
    );
  }
  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open("f1radio-local-sessions", 1);
      req.onupgradeneeded = () =>
        req.result.createObjectStore("sessions", { keyPath: "key" });
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }
  async function fetchSaved() {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const r = db
        .transaction("sessions")
        .objectStore("sessions")
        .get("active");
      r.onsuccess = () => {
        db.close();
        resolve(r.result || null);
      };
      r.onerror = () => {
        db.close();
        reject(r.error);
      };
    });
  }
  async function saveLocal() {
    if (!current || current.demo || current.server) return;
    try {
      const selected = current;
      const names = new Set(
        selected.calls.filter((c) => c.src).map((c) => c.filename),
      );
      // Some WebKit storage modes cannot persist File objects. Store the bytes
      // once per source, including when several calls reference the same MP3.
      const saved = [];
      for (const name of names) {
        if (current !== selected) return;
        saved.push({ name, bytes: await files.get(name).arrayBuffer() });
      }
      const db = await openDb();
      if (current !== selected) {
        db.close();
        return;
      }
      const data = {
        key: "active",
        name: current.name,
        year: current.year,
        race: current.race,
        session_type: current.session_type,
        origin: current.origin,
        id: current.id,
        events: current.events,
        circuit: current.circuit,
        clips: current.calls.map((c) => ({ ...c, src: "" })),
        files: saved,
      };
      await new Promise((resolve, reject) => {
        const tx = db.transaction("sessions", "readwrite");
        tx.objectStore("sessions").put(data);
        tx.oncomplete = resolve;
        tx.onerror = tx.onabort = () => reject(tx.error);
      });
      db.close();
      remembered = true;
      forget.hidden = false;
      say(
        "Saved on this device. Open Studio or Replay here to use these files.",
      );
    } catch (e) {
      say(e?.message || "Could not save to this device.");
    }
  }
  async function forgetLocal() {
    try {
      const db = await openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction("sessions", "readwrite");
        tx.objectStore("sessions").delete("active");
        tx.oncomplete = resolve;
        tx.onerror = tx.onabort = () => reject(tx.error);
      });
      db.close();
      remembered = false;
      forget.hidden = true;
      say("Saved session forgotten from this site data.");
    } catch {
      say("Could not remove saved session.");
    }
  }
  async function loadSaved() {
    try {
      const data = await fetchSaved();
      if (!data || !Array.isArray(data.clips) || !Array.isArray(data.files))
        return null;
      files = new Map(
        data.files.map((x) => [
          x.name,
          new Blob([x.bytes], { type: "audio/mpeg" }),
        ]),
      );
      const s = normalize(data.clips, data);
      if (!s.calls.some((c) => c.src)) return null;
      remembered = true;
      return s;
    } catch {
      return null;
    }
  }
  async function loadServer() {
    const dir = location.pathname.replace(/(?:studio|replay)\.html$/, "");
    if (
      location.protocol !== "http:" ||
      location.hostname !== "127.0.0.1" ||
      !/^\/s\/[\w-]{20,80}\/$/.test(dir)
    )
      return null;
    prefix = dir;
    try {
      const r = await fetch(dir + "session.json", {
        headers: { Accept: "application/json" },
      });
      if (!r.ok) return null;
      const data = await r.json();
      if (!Array.isArray(data?.clips)) return null;
      const clips = data.clips.map((c) => ({
        ...c,
        src: c.src || c.local_path,
      }));
      const s = normalize(clips, {
        name: data.name,
        year: data.year,
        race: data.race,
        session_type: data.session_type,
        origin: Number(data.origin) || Date.parse(data.replay_origin),
        server: true,
        events: data.events,
        circuit: data.circuit,
      });
      s.server = true;
      for (const c of s.calls)
        if (!/^media\/[0-9]+\.mp3$/.test(c.src)) c.src = "";
      for (let i = 0; i < s.calls.length; i += 8) {
        const group = s.calls
          .slice(i, i + 8)
          .filter((c) => c.src && !c.duration_seconds);
        const durations = await Promise.all(
          group.map((c) => readDuration(c.src)),
        );
        group.forEach((c, j) => {
          c.duration_seconds = durations[j];
          c.end = Math.min(durations[j], c.end || durations[j]);
          c.quality = durations[j] ? "unchecked" : "corrupt";
        });
      }
      s.duration = Math.max(
        0,
        ...s.calls.map((c) => c.start + c.duration_seconds),
      );
      return s;
    } catch {
      return null;
    }
  }
  window.radioSession = {
    get current() {
      return current;
    },
    onChange(fn) {
      listeners.add(fn);
      if (current) fn(current);
      return () => listeners.delete(fn);
    },
    async buffer(call, context) {
      if (!call?.src) {
        call.quality = "missing";
        throw Error("No local recording for this call.");
      }
      try {
        const key = call.src + "|" + call.clip_id;
        if (decodedCache.has(key)) {
          const hit = decodedCache.get(key);
          decodedCache.delete(key);
          decodedCache.set(key, hit);
          return hit;
        }
        let src = call.src;
        if (!src.startsWith("blob:")) {
          if (
            current?.demo &&
            /^data\/westhaven\/clips\/riv-0[1-6]\.mp3$/.test(src)
          ) {
            /* local sample */
          } else {
            const url = new URL(src, location.href);
            if (
              !current?.server ||
              url.origin !== location.origin ||
              !url.pathname.startsWith(prefix + "media/") ||
              !/^media\/[0-9]+\.mp3$/.test(src)
            )
              throw Error("Audio is outside this session.");
            src = url.href;
          }
        }
        const response = await fetch(src);
        if (!response.ok) throw Error("Recording not found.");
        const decoded = await context.decodeAudioData(
          await response.arrayBuffer(),
        );
        const from = Math.min(decoded.duration, num(call.offset)),
          until = Math.min(
            decoded.duration,
            from + (num(call.duration_seconds) || decoded.duration),
          );
        if (until <= from) throw Error("Recording segment is empty.");
        const count = Math.max(
          1,
          Math.floor((until - from) * decoded.sampleRate),
        );
        const out = context.createBuffer(
          decoded.numberOfChannels,
          count,
          decoded.sampleRate,
        );
        let peak = 0;
        for (let ch = 0; ch < decoded.numberOfChannels; ch++) {
          const data = decoded
            .getChannelData(ch)
            .subarray(
              Math.floor(from * decoded.sampleRate),
              Math.floor(from * decoded.sampleRate) + count,
            );
          out.copyToChannel(data, ch);
          for (let i = 0; i < data.length; i += 96)
            peak = Math.max(peak, Math.abs(data[i]));
        }
        call.duration_seconds = out.duration;
        call.end = Math.min(out.duration, num(call.end, out.duration));
        if (current && !current.demo)
          current.duration = Math.max(
            0,
            ...current.calls.map((c) => c.start + c.duration_seconds),
          );
        call.quality = peak < 0.003 ? "silent" : "ok";
        decodedCache.set(key, out);
        while (decodedCache.size > 10)
          decodedCache.delete(decodedCache.keys().next().value);
        return out;
      } catch (e) {
        call.quality = "corrupt";
        throw e;
      }
    },
  };
  async function useDemo() {
    const ticket = ++generation;
    try {
      const demo = await getDemo();
      if (ticket !== generation) return;
      clear();
      publish(demo);
      say("");
    } catch (e) {
      say(e?.message || "The sample could not be loaded.");
    }
  }
  sample.onclick = useDemo;
  input.onchange = async () => {
    const ticket = ++generation;
    try {
      await importFiles(input.files, ticket);
    } catch (e) {
      say(e?.message || "Could not open these files.");
    } finally {
      input.value = "";
    }
  };
  async function init() {
    const ticket = generation;
    const server = await loadServer();
    if (ticket !== generation) return;
    if (server) {
      const rememberedFiles = !server.calls.length ? await loadSaved() : null;
      publish(rememberedFiles || server);
      say("");
      return;
    }
    if (prefix) {
      say(
        "Could not read this local session. Restart f1radio studio or select MP3 files.",
      );
      publish(normalize([], { name: "Local files", server: true }));
      return;
    }
    const params = new URLSearchParams(location.search);
    if (params.get("demo") === "1" || params.has("q") || params.has("t")) {
      await useDemo();
      return;
    }
    const saved = await loadSaved();
    if (ticket !== generation) return;
    if (!saved && (params.has("season") || params.has("gp"))) {
      publish(
        normalize([], {
          name: "Choose the matching session",
          year: Number(params.get("season")),
        }),
      );
      say("Open local files for this session, or use the sample.");
      return;
    }
    if (saved) {
      publish(saved);
      forget.hidden = false;
      say(
        params.has("gp")
          ? "Check that your saved files match this race."
          : "Opened the session saved on this device.",
      );
      return;
    }
    await useDemo();
  }
  init();
})();
