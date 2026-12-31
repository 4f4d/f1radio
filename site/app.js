"use strict";

(() => {
  const mast = document.querySelector(".site-mast");
  const toggle = mast.querySelector(".more");
  const close = () => toggle.setAttribute("aria-expanded", "false");
  toggle.addEventListener("click", () => {
    toggle.setAttribute("aria-expanded", String(toggle.getAttribute("aria-expanded") !== "true"));
  });
  document.addEventListener("click", event => {
    if (!toggle.contains(event.target)) close();
  });
  document.addEventListener("focusin", event => {
    if (!mast.contains(event.target)) close();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") {
      close();
      toggle.focus();
    }
  });
  mast.classList.add("menu-ready");

  // A local server exposes only the two workspaces. Never send its private URL
  // to a public page, even when following a help or download link.
  const local = location.hostname === "127.0.0.1" && location.pathname.startsWith("/s/");
  const publicSite = "https://4f4d.github.io/f1radio/";
  const nav = document.getElementById("site-nav");
  const page = location.pathname.split("/").pop();
  const onWorkspace = ["studio.html", "replay.html"].includes(page);
  if (local) {
    for (const link of document.links) {
      const href = link.getAttribute("href");
      if (href.startsWith("#") || /^((studio|replay)\.html)([?#]|$)/.test(href)) continue;
      link.href = new URL(href, publicSite);
      link.rel = "noopener noreferrer";
      link.target = "_blank";
    }
    for (const link of nav.querySelectorAll("a[target]")) link.remove();
    const note = document.createElement("span");
    note.className = "local-label";
    note.textContent = "Local session";
    nav.prepend(note);
  }

  const current = new URLSearchParams(location.search);
  const sel = new URLSearchParams();
  if (current.has("gp") && !local) {
    for (const key of ["gp","season","driver"]) {
      if (/^[A-Z0-9]{1,8}$/.test(current.get(key) || "")) sel.set(key, current.get(key));
    }
  }
  // Carry only public race filters. Search phrases, filenames and local state
  // stay out of outgoing links and recent history.
  window.setRaceLinks = params => {
    if (local || !params.has("gp")) return;
    const race = new URLSearchParams(params);
    for (const key of [...race.keys()]) if (!["season","gp","driver"].includes(key)) race.delete(key);
    for (const link of document.querySelectorAll("#site-nav a, .race-actions a, [data-race-link]")) {
      if (/\/(studio|replay|coverage)\.html$/.test(link.pathname)) link.setAttribute("href", link.pathname.split("/").pop() + "?" + race);
    }
  };
  if (onWorkspace) window.setRaceLinks(sel);

  const opener = document.createElement("button");
  opener.type = "button";
  opener.className = "finder";
  opener.setAttribute("aria-haspopup", "dialog");
  opener.setAttribute("aria-keyshortcuts", "Meta+k Control+k");
  opener.title = "Search the site (Ctrl or ⌘ K)";
  opener.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.8"/><path d="m16 16 5 5"/></svg><kbd aria-hidden="true"></kbd>';
  opener.lastChild.textContent = /Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
  opener.setAttribute("aria-label", "Search pages, races and drivers, " + opener.lastChild.textContent);
  nav.after(opener);
  const dialog = document.createElement("dialog");
  dialog.className = "jump-menu";
  dialog.setAttribute("aria-label", "Site search");
  dialog.innerHTML = '<div class="jump-entry"><input type="search" aria-label="Search pages, races and drivers" placeholder="Find a race, driver or tool" autocomplete="off" autofocus role="combobox" aria-autocomplete="list" aria-expanded="true" aria-controls="jump-results"><button type="button" aria-label="Close search">Close</button></div><div id="jump-results" role="listbox" aria-label="Destinations"></div><p role="status"></p>';
  document.body.append(dialog);
  const field = dialog.querySelector("input");
  const results = dialog.querySelector("[role=listbox]");
  const feedback = dialog.querySelector("p");
  const routes = [
    ["Radio studio", "Tool", "studio.html", "audio import open local files clips trim waveform caption edit"],
    ["Race replay", "Tool", "replay.html", "timing sync circuit radio context"],
    ["Race coverage", "Races", "coverage.html", "session availability drivers"],
    ["Install f1radio", "Guide", "./#start", "pip setup"],
    ["Terminal simulator", "Tool", "developers.html#terminal", "keyboard commands tui"],
    ["Developer playground", "Tool", "developers.html", "python cli bash json"],
    ["Search the docs", "Docs", "docs.html?focus=search", "documentation"],
    ["Transcribe offline", "Docs", "docs.html#transcription", "model whisper"],
    ["Export subtitles", "Docs", "docs.html#subtitles", "captions srt vtt"],
    ["Replay timing", "Docs", "docs.html#replay", "synchronize"],
    ["Troubleshooting", "Docs", "docs.html#troubleshooting", "missing help"],
    ["Films and credits", "Watch", "films.html", "pit wall forecast"],
    ["Changelog", "Releases", "changelog.html", "versions updates"]
  ];
  const aliases = {
    NOR:"Lando Norris", HAM:"Lewis Hamilton", LEC:"Charles Leclerc", PIA:"Oscar Piastri",
    ANT:"Kimi Antonelli", RUS:"George Russell", BOR:"Gabriel Bortoleto", VER:"Max Verstappen",
    COL:"Franco Colapinto", HAD:"Isack Hadjar", GAS:"Pierre Gasly", LIN:"Arvid Lindblad",
    PER:"Sergio Pérez", LAW:"Liam Lawson", SAI:"Carlos Sainz", ALB:"Alexander Albon",
    BEA:"Oliver Bearman", OCO:"Esteban Ocon", HUL:"Nico Hülkenberg", ALO:"Fernando Alonso",
    STR:"Lance Stroll", BOT:"Valtteri Bottas", TSU:"Yuki Tsunoda", DOO:"Jack Doohan"
  };
  const normal = value => value.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
  let index = 0;
  let addedRaces = false;
  function select(next) {
    const items = results.children;
    if (!items.length) return;
    index = (next + items.length) % items.length;
    for (const item of items) item.setAttribute("aria-selected", String(item === items[index]));
    field.setAttribute("aria-activedescendant", items[index].id);
    items[index].scrollIntoView({ block: "nearest" });
  }
  function lastRaces() {
    try {
      const recent = JSON.parse(sessionStorage.getItem("f1radio-recent") || "[]");
      return Array.isArray(recent) ? recent : [];
    } catch { return []; }
  }
  function search() {
    const terms = normal(field.value).trim().split(/\s+/);
    const matches = routes.filter(row => terms.every(term => normal(row.join(" ")).includes(term)));
    if (!field.value) {
      const recent = lastRaces();
      matches.sort((a, b) => recent.indexOf(b[2]) - recent.indexOf(a[2]));
    }
    results.replaceChildren();
    field.removeAttribute("aria-activedescendant");
    for (const [label, category, path] of matches.slice(0, 60)) {
      const link = document.createElement("a");
      link.href = path;
      if (local && !["studio.html","replay.html"].includes(path)) {
        link.href = new URL(path, publicSite);
        link.target = "_blank";
        link.rel = "noreferrer";
      } else if (["studio.html","replay.html","coverage.html"].includes(path)) {
        link.search = nav.querySelector('a[href^="' + path + '"]')?.search || "";
      }
      link.tabIndex = -1;
      link.id = "jump-" + results.childElementCount;
      link.setAttribute("role", "option");
      const detail = document.createElement("span");
      detail.textContent = category;
      link.append(label, detail);
      link.onclick = () => dialog.close();
      results.append(link);
    }
    feedback.textContent = matches.length ? (matches.length > 60 ? "First 60 results. Refine your search." :
      matches.length + (matches.length === 1 ? " result" : " results") + " · ↑ ↓ to move, Enter to open") :
      "No match. Try a race, a driver code or a command.";
    select(0);
  }
  async function openSearch() {
    close();
    field.value = "";
    dialog.showModal();
    field.focus();
    search();
    if (addedRaces) return;
    try {
      const response = await fetch("data/coverage.json");
      const data = await response.json();
      if (addedRaces) return;
      for (const race of data) {
        const url = "coverage.html?season=" + race.year + "&gp=" + race.key;
        const name = race.name.replace(/ Grand Prix$/, "") + " " + race.year;
        routes.push([race.name + " " + race.year, "Race", url, "GP"]);
        for (const {code} of race.drivers) {
          routes.push([(aliases[code] || code) + " · " + name, code, url + "&driver=" + code, "Grand Prix GP"]);
        }
      }
      addedRaces = true;
      if (dialog.open && (field.value || lastRaces().length)) search();
    } catch { /* Page shortcuts remain available without race data. */ }
  }
  field.oninput = search;
  field.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      dialog.close();
      return;
    }
    if (event.isComposing) return;
    if (event.key === "Enter") results.children[index]?.click();
    else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      select(index + (event.key === "ArrowUp" ? -1 : 1));
    }
  });
  opener.onclick = openSearch;
  dialog.querySelector("button").onclick = () => dialog.close();
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
  document.addEventListener("keydown", event => {
    if (event.key.toLowerCase() !== "k" || !(event.metaKey || event.ctrlKey) ||
        event.altKey || event.shiftKey || event.isComposing || event.defaultPrevented ||
        document.querySelector("dialog:modal")) return;
    const docs = document.getElementById("doc-search");
    if (event.target !== docs && (event.target.isContentEditable ||
        event.target.matches?.("textarea, input:not([type=checkbox],[type=radio],[type=range],[type=file])"))) return;
    event.preventDefault();
    if (docs) {
      close();
      docs.focus();
      docs.select();
    } else {
      openSearch();
    }
  });


  // Construct commands only from the bundled, validated public race catalog.
  // Never interpolate a URL value, local filename or search string into a shell command.
  const picker = document.getElementById("session-picker");
  if (picker && !local && sel.has("gp")) {
    const raceBar = document.createElement("section");
    raceBar.className = "race-open";
    picker.before(raceBar);
    fetch("data/coverage.json").then(r => r.json()).then(data => {
      const race = data.find(r => String(r.key) === sel.get("gp") && String(r.year) === sel.get("season"));
      if (!race) {
        raceBar.textContent = "Unknown session. Choose a race in Coverage or open your own files.";
        return;
      }
      const driver = race.drivers.find(d => d.code === sel.get("driver"));
      const caption = document.createElement("h2");
      caption.textContent = race.name + " " + race.year + (driver ? " · " + driver.code : "");
      const help = document.createElement("p");
      const back = document.createElement("a");
      back.href = "coverage.html?" + sel;
      back.textContent = "Change race";
      raceBar.append(caption, back, help);
      if (!race.total) {
        help.textContent = "No recordings in the snapshot. Open a local recording you have permission to use, or follow the video references in Coverage.";
        return;
      }
      help.textContent = "Open your files below, or run this with f1radio 2.2.0 to fetch available audio on your computer. Use only recordings you have permission to access.";
      const code = document.createElement("code");
      code.textContent = 'f1radio studio --year ' + race.year + ' --race "' + race.name + '" --source ' +
        (race.archive ? "merged" : "openf1") + (driver ? " --driver " + driver.code : "") + " --download-audio";
      const copy = document.createElement("button");
      copy.className = "secondary";
      copy.textContent = "Copy";
      copy.onclick = () => window.siteCopy(copy, code.textContent);
      raceBar.append(code, copy);
    }).catch(() => { raceBar.textContent = "Race data is unavailable. You can still open local files."; });
  }



  const announcer = document.createElement("span");
  announcer.className = "sr";
  announcer.setAttribute("role", "status");
  document.body.append(announcer);
  const timers = new WeakMap();
  window.siteCopy = async (button, text) => {
    clearTimeout(timers.get(button));
    announcer.textContent = "";
    button.removeAttribute("data-success");
    try {
      await navigator.clipboard.writeText(text);
      button.dataset.success = "";
      announcer.textContent = "Copied to clipboard";
      timers.set(button, setTimeout(() => button.removeAttribute("data-success"), 1500));
    } catch {
      const dialog = document.createElement("dialog");
      dialog.className = "copy-manual";
      dialog.setAttribute("aria-label", "Copy manually");
      const label = document.createElement("label");
      label.textContent = "Use your device’s copy command to copy the selected text.";
      const field = document.createElement("textarea");
      field.readOnly = true;
      field.rows = 4;
      field.value = text;
      label.append(field);
      const done = document.createElement("button");
      done.textContent = "Done";
      done.className = "action";
      done.addEventListener("click", () => dialog.close());
      dialog.addEventListener("close", () => dialog.remove());
      dialog.append(label, done);
      document.body.append(dialog);
      dialog.showModal();
      field.select();
    }
  };

  // Only the public site can be saved. The loopback app never registers a worker.
  if (!local) {
    const manifest = document.createElement("link");
    manifest.rel = "manifest";
    manifest.href = "app.webmanifest";
    document.head.append(manifest);
  }
  if (!local && "serviceWorker" in navigator && window.isSecureContext && "caches" in window) {
    const button = document.createElement("button");
    button.className = "offline-button";
    button.textContent = "Offline access";
    button.onclick = async () => {
      const sheet = document.createElement("dialog");
      sheet.className = "copy-manual offline-dialog";
      sheet.setAttribute("aria-label", "Offline access");
      sheet.innerHTML = '<strong>Offline access</strong><p>Keep the tools, guides and six sample calls in this browser. Videos and external links need a connection. Imported files are managed separately.</p><p role="status"></p><div><button type="button" class="action">Save offline</button><button type="button" class="secondary">Close</button></div>';
      document.body.append(sheet);
      const save = sheet.querySelector(".action");
      const status = sheet.querySelector("[role=status]");
      sheet.querySelector(".secondary").onclick = () => sheet.close();
      sheet.onclose = () => sheet.remove();
      sheet.showModal();
      const scope = new URL("./", location.href).href;
      const script = new URL("offline.js", scope).href;
      save.disabled = true;
      try {
        let registration = await navigator.serviceWorker.getRegistration(scope);
        const installed = () => registration?.scope === scope && registration.active?.scriptURL === script;
        function render() {
          status.textContent = installed() ? "Saved on this device." : "";
          save.textContent = installed() ? "Remove offline copy" : "Save offline";
          save.disabled = false;
        }
        render();
        save.onclick = async () => {
          save.disabled = true;
          try {
            if (installed()) {
              await registration.unregister();
              for (const key of await caches.keys()) {
                if (key.startsWith("f1radio-static-" + scope + "-")) await caches.delete(key);
              }
              registration = null;
            } else {
              status.textContent = "Saving the site…";
              registration = await navigator.serviceWorker.register(script, {scope});
              const worker = registration.installing || registration.waiting;
              if (worker && worker.state !== "activated") await new Promise((resolve, reject) => {
                worker.onstatechange = () => {
                  if (worker.state === "activated") resolve();
                  if (worker.state === "redundant") reject();
                };
              });
            }
            render();
          } catch {
            status.textContent = "Couldn’t update the offline copy. Check your connection and browser storage.";
            save.disabled = false;
          }
        };
      } catch { status.textContent = "This browser has disabled site storage."; }
    };
    document.querySelector("footer").append(button);
  }

})();
