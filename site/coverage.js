"use strict";

(() => {
  const el = id => document.getElementById(id);
  const season = el("season"), gp = el("gp"), driver = el("driver");
  const date = new Intl.DateTimeFormat("en-GB", {dateStyle: "long", timeZone: "UTC"});
  const node = (tag, text) => {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
  };

  function command(text, label) {
    const line = document.createElement("div");
    const copy = node("button", "Copy");
    copy.className = "secondary";
    copy.setAttribute("aria-label", "Copy " + label);
    copy.onclick = () => window.siteCopy(copy, text);
    line.append(node("code", text), copy);
    el("commands").append(line);
  }

  function commands(race) {
    el("commands").replaceChildren();
    const args = race.year + ' "' + race.name + '"';
    command("f1radio availability " + args + " Race", "availability command");
    if (race.cues) {
      command("f1radio cues " + args, "video references command");
    } else if (driver.value) {
      const file = race.key + "-" + driver.value + ".json";
      command("f1radio export " + args + " Race --source " + (race.archive ? "merged" : "openf1") +
        " --driver " + driver.value + " -o " + file, "driver export command");
      el("commands").append(node("p", "Export writes " + file + ". Use an unused filename."));
    } else {
      command("f1radio info " + args + " Race --source " + (race.archive ? "merged" : "openf1"), "race info command");
    }
  }

  function providers({openf1, f1archive, shared, total, archive}) {
    const counts = {
      OpenF1: openf1,
      F1Archive: f1archive ?? "Unchecked",
      "Listed by both": shared ?? "Unknown",
      "Distinct recordings": total
    };
    el("providers").replaceChildren();
    for (const [name, count] of Object.entries(counts)) {
      el("providers").append(node("dt", name), node("dd", count));
    }
    el("overlap").textContent = archive ? "Shared recordings count once in the total." :
      "This snapshot covers OpenF1 only. F1Archive may have additional recordings.";
  }

  function chart(race) {
    const counts = el("counts");
    counts.replaceChildren();
    el("race-date").textContent = date.format(new Date(race.date)) + " UTC · Session " + race.key;
    el("race-name").textContent = race.name;
    if (race.cues) {
      el("race-summary").textContent = "Neither index listed recordings for this race.";
      el("chart-note").textContent = "These links open edited Radio Rewind videos on YouTube. Lap labels describe race events.";
      for (const cue of race.cues) {
        const link = node("a", cue.note + " ↗");
        link.href = cue.link;
        link.rel = "noreferrer";
        const row = document.createElement("p");
        row.append(node("span", cue.driver + " · Lap " + cue.lap), link);
        counts.append(row);
      }
      return;
    }
    el("chart-note").textContent = "Select a driver to filter the timestamps. Select again to clear.";
    const max = Math.max(...race.drivers.map(d => d.count));
    for (const {code, count} of race.drivers) {
      const bar = document.createElement("button");
      const track = document.createElement("i");
      track.style.setProperty("--width", (100 * count / max) + "%");
      bar.append(node("span", code), track, node("b", count));
      bar.dataset.driver = code;
      const unit = node("span", count === 1 ? " recording" : " recordings");
      unit.className = "sr";
      bar.append(unit);
      bar.onclick = () => {
        driver.value = driver.value === code ? "" : code;
        driver.dispatchEvent(new Event("change"));
      };
      counts.append(bar);
    }
  }

  function filter(race) {
    const params = new URLSearchParams({season: season.value, gp: gp.value});
    if (driver.value) params.set("driver", driver.value);
    history.replaceState(null, "", "?" + params + location.hash);
    el("share").removeAttribute("data-success");
    window.setRaceLinks(params);
    try {
      const key = "f1radio-recent";
      const path = "coverage.html?" + params;
      const recent = JSON.parse(sessionStorage.getItem(key) || "[]");
      sessionStorage.setItem(key, JSON.stringify([...recent.filter(link => link !== path).slice(-2), path]));
    } catch { /* Storage is optional. */ }
    commands(race);
    el("times").hidden = !race.total;
    if (!race.total) return;
    for (const bar of el("counts").querySelectorAll("button")) {
      bar.setAttribute("aria-pressed", String(bar.dataset.driver === driver.value));
    }
    const drivers = race.drivers.filter(d => !driver.value || d.code === driver.value);
    const total = drivers.reduce((sum, d) => sum + d.count, 0);
    el("times-title").textContent = (driver.value || "All drivers") + " · " + total +
      (total === 1 ? " recording" : " recordings");
    el("time-note").textContent = "First and last publication times in UTC, to the minute. Speech may be earlier. " +
      (drivers[0].laps == null ? "Lap data was not checked for this race." :
        "The lap column counts recordings with a known lap.");
    el("calls").replaceChildren();
    for (const d of drivers) {
      const row = document.createElement("tr");
      for (const value of [d.code, d.count, d.laps ?? "—", d.first, d.last]) row.append(node("td", value));
      el("calls").append(row);
    }
    el("race-summary").textContent = driver.value ?
      el("times-title").textContent + " · " + drivers[0].first + "–" + drivers[0].last + " UTC" :
      race.total + " recordings from " + race.drivers.length + " drivers";
  }

  function start(data) {
    const query = new URLSearchParams(location.search);
    const years = [...new Set(data.map(r => r.year))];
    for (const year of years) season.add(new Option(year, year));
    if (years.includes(Number(query.get("season")))) season.value = Number(query.get("season"));
    function chooseRace(preferred) {
      const race = data.find(r => String(r.key) === gp.value);
      const codes = race.drivers.map(d => d.code).sort();
      driver.replaceChildren(new Option(codes.length ? "All drivers" : "No listings", ""));
      for (const code of codes) driver.add(new Option(code, code));
      if (codes.includes(preferred)) driver.value = preferred;
      driver.disabled = !codes.length;
      driver.onchange = () => filter(race);
      chart(race);
      providers(race);
      filter(race);
    }
    function chooseSeason(key, code) {
      const races = data.filter(r => String(r.year) === season.value);
      gp.replaceChildren();
      for (const r of races) gp.add(new Option(r.name.replace(/ Grand Prix$/, "") + " · " + r.total, r.key));
      const selected = races.find(r => String(r.key) === key) || races.find(r => r.total);
      gp.value = selected.key;
      const total = races.reduce((sum, race) => sum + race.total, 0);
      const covered = races.filter(r => r.total).length;
      el("season-summary").textContent = season.value + " · " + total + " recordings across " + covered +
        " of " + races.length + " races. " + (races.every(r => r.archive) ?
          "Choose a race with 0 recordings for video references." : "OpenF1 only except Australia.");
      chooseRace(code);
    }
    season.onchange = () => chooseSeason();
    gp.onchange = () => chooseRace(driver.value);
    el("share").onclick = () => window.siteCopy(el("share"), location.href);
    chooseSeason(query.get("gp"), query.get("driver"));
    el("explorer").hidden = false;
    el("load-status").hidden = true;
  }

  const status = el("load-status");
  status.hidden = false;
  status.textContent = "Loading race data…";
  fetch("data/coverage.json").then(response => {
    if (!response.ok) throw new Error("Missing race data");
    return response.json();
  }).then(start).catch(() => {
    status.textContent = "Race data couldn’t load. Reload this page or run f1radio availability 2026 Canada Race.";
  });
})();
