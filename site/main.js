"use strict";

const lapFilter = document.querySelector("#lap-filter");
function updateCounts() {
  let sum = 0;
  for (const row of document.querySelectorAll("#drivers li")) {
    const count = Number(lapFilter.checked ? row.dataset.laps : row.dataset.total);
    row.querySelector("b").textContent = count;
    row.querySelector("i").style.setProperty("--n", count);
    sum += count;
  }
  document.querySelector("#total").textContent = sum + (lapFilter.checked ? " calls with a lap" : " published calls");
}
lapFilter.addEventListener("change", updateCounts);
lapFilter.parentElement.hidden = false;
updateCounts();

// Stack inert versions in the same grid cell so the tallest wrapping wins,
// including after a font loads or the reader changes the text size.
function reserveSpace(element, values, render = (node, value) => { node.textContent = value; }) {
  const stack = document.createElement("div");
  stack.className = "variants";
  element.before(stack);
  stack.append(element);
  for (const value of values) {
    const size = element.cloneNode(false);
    size.removeAttribute("id");
    size.inert = true;
    size.setAttribute("aria-hidden", "true");
    render(size, value);
    stack.append(size);
  }
}

const packageChoice = document.querySelector("#package");
const installCode = document.querySelector("#setup code");
const installNote = document.querySelector("#setup .note");
const installNotes = {
  "": "Search existing transcripts, check historical sessions and export subtitles. The offline demo works with this install.",
  tui: "Includes Textual and whole-clip playback. Run f1radio demo --tui to explore the keyboard controls. The fictional session is silent.",
  playback: "Play local MP3 files from the CLI or Python. For selected segments and transcript previews, install ffplay separately.",
  transcribe: "Transcribe local audio with Whisper. Install FFmpeg and prepare a checkpoint separately. Check PyTorch support for your Python version.",
  "tui,transcribe": "Transcribe local audio and review drafts in the terminal. Prepare FFmpeg and a Whisper checkpoint. Audio previews use ffplay.",
  semantic: "Add an optional MiniLM encoder to ranked search. Prepare its model files separately. The built-in rules work with the base install.",
  all: "Includes the browser, playback, Whisper and MiniLM dependencies. Install FFmpeg and prepare the models separately.",
};
function installCommand(extra) {
  return "python -m pip install " + (extra ? '"f1radio[' + extra + ']"' : "f1radio");
}
function showInstall() {
  formatCommand(installCode, installCommand(packageChoice.value));
  installNote.textContent = installNotes[packageChoice.value];
}
reserveSpace(installCode, Object.keys(installNotes).map(installCommand), formatCommand);
reserveSpace(installNote, Object.values(installNotes));
packageChoice.addEventListener("change", showInstall);
packageChoice.closest(".chooser").hidden = false;
showInstall();

// Same project clock as the downloadable SRT and WebVTT pairs.
const previewPanel = document.querySelector(".scope");
const seek = document.querySelector("#seek");
const play = document.querySelector("#play");
const counter = document.querySelector("#counter");
const gap = document.querySelector("#gap");
const cueButtons = previewPanel.querySelectorAll(".cues button");
const cueLength = 2.5;
let secondStart = cueLength;
let playing = false;
let frame;
let started;

function draw(seconds) {
  seek.value = seconds;
  const t = Number(seek.value);
  const cue = t < cueLength ? "first" : t < secondStart ? "gap" : "second";
  const active = cue === "first" ? cueButtons[0] : cue === "second" ? cueButtons[1] : null;
  if (cue !== previewPanel.dataset.cue) {
    previewPanel.dataset.cue = cue;
    document.querySelector("#channel").textContent = active?.querySelector("strong").textContent || "";
    document.querySelector("#line").textContent = active?.querySelector(".sr").textContent || "";
    cueButtons.forEach(button => button.removeAttribute("aria-current"));
    active?.setAttribute("aria-current", "true");
  }
  const progress = Math.min(100, Math.max(0, 100 * t / Number(seek.max)));
  seek.style.setProperty("--progress", progress.toFixed(2) + "%");
  counter.textContent = t.toFixed(2) + " / " + Number(seek.max).toFixed(2) + " s";
  const channel = document.querySelector("#channel").textContent;
  seek.setAttribute("aria-valuetext", t.toFixed(2) + " seconds of " + seek.max + ", " + (channel || "gap"));
}

function setPlayback(value) {
  playing = value;
  cancelAnimationFrame(frame);
  play.setAttribute("aria-label", playing ? "Pause captions" : "Play captions");
  document.querySelector("#play-icon").setAttribute("d",
    playing ? "M5 4h5v16H5zm9 0h5v16h-5z" : "M5 3v18l15-9z");
  if (playing) {
    if (Number(seek.value) >= Number(seek.max)) draw(0);
    started = performance.now() - Number(seek.value) * 1000;
    frame = requestAnimationFrame(tick);
  }
}

function tick(now) {
  const current = (now - started) / 1000;
  draw(current);
  if (current >= Number(seek.max)) setPlayback(false);
  else frame = requestAnimationFrame(tick);
}

function updateGap() {
  setPlayback(false);
  const pause = gap.checked ? 0.25 : 0;
  const name = gap.checked ? "spaced" : "fuel";
  secondStart = cueLength + pause;
  seek.max = secondStart + cueLength;
  cueButtons[1].querySelector("samp").textContent = secondStart.toFixed(2) + " – " + Number(seek.max).toFixed(2) + " s";
  document.querySelector("#timing").textContent = gap.checked ?
    "The pause moves the second subtitle from 2.50 s to 2.75 s." :
    "The second subtitle starts at 2.50 s, right as the first ends.";
  for (const link of document.querySelectorAll("#captions [download]")) {
    const file = name + "." + link.download.split(".").pop();
    link.href = "assets/" + file;
    link.download = file;
  }
  formatCommand(document.querySelector("#export-command"),
    "f1radio subtitles radio-demo/fuel.json --library radio-demo/drafts --clock project --gap " +
    pause.toFixed(2) + " --format vtt -o " + name + ".vtt");
  draw(0);
}

play.addEventListener("click", () => setPlayback(!playing));
seek.addEventListener("input", () => {
  setPlayback(false);
  draw(seek.value);
});
cueButtons.forEach((button, index) => button.addEventListener("click", () => {
  setPlayback(false);
  draw(index ? secondStart : 0);
}));
gap.addEventListener("change", updateGap);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) setPlayback(false);
});
updateGap();
previewPanel.querySelector(".timeline").hidden = false;


// Captured outputs from the bundled five-call example. No model or server in the browser.
const calls = [
  ["AAA", "", "Box", " this lap."],
  ["BBB", "Do not ", "box", ", stay out."],
  ["AAA", "", "Save fuel", " into the hairpin."],
  ["BBB", "", "Lift and coast", " through six."],
];
const searches = {
  "save fuel": {
    literal: [[2], "Only one caption contains the exact words “save fuel”."],
    ranked: [[2, 3], "Ranked search also finds “lift and coast”, a fuel-saving instruction."],
  },
  "box": {
    literal: [[0, 1], "Both calls contain “box”, but the instructions are opposites."],
    ranked: [[0], "The rule treats “do not box” as an instruction to stay out."],
  },
  "come in": {
    literal: [[], "The phrase “come in” never appears. Switch to ranked search."],
    ranked: [[0], "The pit instruction rule connects “come in” with “box”."],
  },
  "rain": {
    literal: [[], "None of the five captions contains “rain”."],
    ranked: [[], "There is no weather call in this example. Try “save fuel”."],
  },
};

// Keep flags and file names together when a command wraps on a phone.
function formatCommand(element, command) {
  const parts = command.split(/("[^"\n]*"|--library \S+|\S*[-/]\S*)/g);
  element.replaceChildren(...parts.map((part, i) => {
    if (i % 2 === 0) return part;
    const token = document.createElement("span");
    token.textContent = part;
    return token;
  }));
}
for (const element of document.querySelectorAll(".cmd > code")) {
  formatCommand(element, element.textContent);
}

function searchCommand(query, mode) {
  return 'f1radio search "' + query + '"' + (mode === "ranked" ? " --semantic" : "") + " --library radio-demo/drafts";
}
function renderCalls(results, rows) {
  results.replaceChildren();
  for (const index of rows) {
    const [driver, before, match, after] = calls[index];
    const row = document.createElement("li");
    const car = document.createElement("span");
    car.textContent = driver;
    const phrase = document.createElement("mark");
    phrase.textContent = match;
    const text = document.createElement("span");
    text.append(before, phrase, after);
    const line = document.createElement("samp");
    line.append(car, text);
    row.append(line);
    results.append(row);
  }
}

const filters = document.querySelector(".filters");
const command = document.querySelector("#command");
const results = document.querySelector("#results");
const why = document.querySelector("#why");
const variants = Object.entries(searches).flatMap(([query, modes]) =>
  Object.entries(modes).map(([mode, [rows, reason]]) => ({ command: searchCommand(query, mode), rows, reason })));
reserveSpace(command, variants.map(item => item.command), formatCommand);
reserveSpace(results, variants.map(item => item.rows), renderCalls);
reserveSpace(why, variants.map(item => item.reason));

function showResults() {
  const query = filters.querySelector('[name="query"]:checked').value;
  const mode = filters.querySelector('[name="mode"]:checked').value;
  const [rows, reason] = searches[query][mode];
  formatCommand(command, searchCommand(query, mode));
  why.textContent = reason;
  document.querySelector("#result-count").textContent = rows.length === 1 ? "1 match" : rows.length + " matches";
  renderCalls(results, rows);
}
const shareSearch = document.querySelector("#share-search");
const options = new URLSearchParams(location.search);
for (const option of filters.querySelectorAll("input")) {
  if (options.get(option.name) === option.value) option.checked = true;
}
function searchLink() {
  const url = new URL(location.pathname, location.origin);
  for (const input of filters.querySelectorAll("input:checked")) url.searchParams.set(input.name, input.value);
  return url;
}
filters.addEventListener("change", () => {
  showResults();
  shareSearch.removeAttribute("data-success");
  const url = searchLink();
  url.hash = "demo";
  history.replaceState(null, "", url);
});
shareSearch.addEventListener("click", () => {
  const url = searchLink();
  url.hash = "demo";
  window.siteCopy(shareSearch, url.href);
});
shareSearch.hidden = false;
filters.hidden = false;
showResults();

const copyStatus = document.querySelector("#message");
for (const button of document.querySelectorAll("[data-copy]")) {
  button.hidden = false;
  const icon = button.querySelector("use");
  const target = button.parentElement.querySelector("code");
  let hint;
  let dismiss;
  let attempt = 0;
  function reset() {
    attempt++;
    clearTimeout(dismiss);
    icon.setAttribute("href", "#copy");
    button.classList.remove("copied");
    hint?.remove();
  }
  // A different search or package produces a different command.
  button.closest("#demo, #start, #captions")?.addEventListener("change", event => {
    if (event.target !== seek) reset();
  });
  button.addEventListener("click", async () => {
    reset();
    const request = attempt;
    copyStatus.textContent = "";
    try {
      await navigator.clipboard.writeText(target.textContent);
      if (request !== attempt) return;
      icon.setAttribute("href", "#check");
      button.classList.add("copied");
      copyStatus.textContent = "Copied to clipboard";
    } catch {
      if (request !== attempt) return;
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(target);
      selection.removeAllRanges();
      selection.addRange(range);
      hint = document.createElement("small");
      hint.className = "copy-hint";
      hint.textContent = "Text selected. Use your device’s copy command.";
      copyStatus.textContent = hint.textContent;
      button.parentElement.after(hint);
    }
    dismiss = setTimeout(reset, button.classList.contains("copied") ? 1800 : 5000);
  });
}

const guideIndex = document.querySelector(".guide-index");
const guideToggle = guideIndex.querySelector(".guide-toggle");
const pages = [...guideIndex.querySelectorAll("nav a")];
function setGuideOpen(open) {
  guideToggle.setAttribute("aria-expanded", String(open));
}
guideToggle.hidden = false;
guideToggle.addEventListener("click", () => setGuideOpen(guideToggle.getAttribute("aria-expanded") !== "true"));
document.addEventListener("click", event => {
  if (!guideIndex.contains(event.target) || event.target.closest("#guide-nav a")) setGuideOpen(false);
});
document.addEventListener("focusin", event => {
  if (!guideIndex.contains(event.target)) setGuideOpen(false);
});
guideIndex.addEventListener("keydown", event => {
  if (event.key === "Escape" && guideToggle.getAttribute("aria-expanded") === "true") {
    setGuideOpen(false);
    guideToggle.focus();
  }
});
let activePage;
function trackPage() {
  const nearBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
  const current = nearBottom ? pages[pages.length - 1] :
    pages.filter(link => document.querySelector(link.hash).getBoundingClientRect().top <= 88).pop() || pages[0];
  if (activePage === current) return;
  activePage?.removeAttribute("aria-current");
  current.setAttribute("aria-current", "location");
  guideToggle.querySelector("span").textContent = current.textContent;
  activePage = current;
}
document.addEventListener("scroll", trackPage, {passive: true});
window.addEventListener("resize", trackPage);
trackPage();


// Without JavaScript the poster links to the standalone film and transcript.
const cinema = document.querySelector(".cinema");
const preview = cinema.querySelector(".play-film");
const player = cinema.querySelector(".player");
const film = player.querySelector("video");
const chapters = cinema.querySelector(".chapters");
const cues = [...chapters.querySelectorAll("button")];
let currentChapter;

function updateChapter(time = player.hidden || film.ended ? -1 : film.currentTime) {
  const active = cues.findLast(cue => Number(cue.dataset.start) <= time);
  if (active === currentChapter) return;
  currentChapter?.removeAttribute("aria-current");
  active?.setAttribute("aria-current", "true");
  currentChapter = active;
}

function playFilm(start) {
  setPlayback(false);
  preview.hidden = true;
  player.hidden = false;
  player.open = true;
  film.currentTime = start;
  updateChapter(start);
  film.play().catch(() => {
    // Keep the native controls available if playback needs another gesture.
  });
  film.focus({preventScroll: true});
  film.scrollIntoView({block: "nearest"});
}

function hideFilm() {
  film.pause();
  if (player.matches(":modal")) resizePlayer(false);
  player.close();
  player.hidden = true;
  updateChapter();
  preview.hidden = false;
  preview.focus({preventScroll: true});
}

preview.addEventListener("click", event => {
  if (event.button || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  event.preventDefault();
  playFilm(0);
});
for (const cue of cues) {
  cue.addEventListener("click", () => playFilm(Number(cue.dataset.start)));
}
chapters.hidden = false;
for (const event of ["timeupdate", "seeking", "seeked", "ended"]) {
  film.addEventListener(event, () => updateChapter());
}
film.addEventListener("loadedmetadata", () => updateChapter());
const expand = player.querySelector(".expand");
const transcript = player.querySelector(".read-film");
const spoken = document.querySelector("#spoken");
const track = film.querySelector("track");
const captions = track.track;

function renderTranscript() {
  if (!captions.cues?.length || spoken.querySelector("button")) return;
  const lines = Array.from(captions.cues, cue => {
    const button = document.createElement("button");
    button.type = "button";
    const stamp = document.createElement("time");
    stamp.textContent = "0:" + String(Math.floor(cue.startTime)).padStart(2, "0");
    button.append(stamp, cue.text.replace(/\s+/g, " "));
    button.addEventListener("click", () => {
      film.currentTime = cue.startTime;
      film.play().catch(() => {});
    });
    return button;
  });
  spoken.replaceChildren(...lines);
  function highlight() {
    const current = Array.from(captions.cues || []).indexOf(captions.activeCues?.[0]);
    spoken.querySelector("[aria-current]")?.removeAttribute("aria-current");
    const line = lines[current];
    if (!line) return;
    line.setAttribute("aria-current", "true");
    if (!spoken.hidden && !spoken.matches(":focus-within,:hover")) {
      spoken.scrollTop = line.offsetTop - spoken.clientHeight / 3;
    }
  }
  captions.addEventListener("cuechange", highlight);
  highlight();
}
track.addEventListener("load", renderTranscript);
function setTranscript(open) {
  spoken.hidden = !open;
  transcript.setAttribute("aria-expanded", String(open));
  if (!open) return;
  if (captions.mode === "disabled") captions.mode = "hidden";
  renderTranscript();
  spoken.querySelector("[aria-current]")?.scrollIntoView({block: "nearest"});
}
function resizePlayer(enlarge) {
  if (enlarge) {
    player.close();
    player.showModal();
  } else {
    setTranscript(false);
    player.close();
    player.open = true;
  }
  expand.title = enlarge ? "Shrink video" : "Expand video";
  expand.setAttribute("aria-label", expand.title);
  expand.focus({preventScroll: true});
}
expand.addEventListener("click", () => resizePlayer(!player.matches(":modal")));
transcript.addEventListener("click", () => {
  if (!player.matches(":modal")) resizePlayer(true);
  setTranscript(spoken.hidden);
  transcript.focus({preventScroll: true});
});
player.querySelector(".close-film").addEventListener("click", hideFilm);
player.addEventListener("cancel", event => {
  event.preventDefault();
  resizePlayer(false);
});
cinema.addEventListener("keydown", event => {
  if (event.key === "Escape" && !player.hidden && !player.matches(":modal") && !document.fullscreenElement) hideFilm();
});
