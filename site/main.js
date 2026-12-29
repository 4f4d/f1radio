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
packageChoice.parentElement.hidden = false;
showInstall();

// The two cues are the contents of fuel.srt on the project clock.
const seek = document.querySelector("#seek");
const play = document.querySelector("#play");
const counter = document.querySelector("#counter");
const first = document.querySelector("#six");
const second = document.querySelector("#hairpin");
const duration = Number(seek.max);
let playing = false;
let frame;
let started;
let selectedCue = 0;

function draw(seconds) {
  seek.value = seconds;
  const t = Number(seek.value);
  const cue = t < 2.5 ? 0 : 1;
  if (selectedCue !== cue) {
    selectedCue = cue;
    first.classList.toggle("dim", cue === 1);
    second.classList.toggle("dim", cue === 0);
    document.querySelector("#channel").textContent = cue ? "AAA" : "BBB";
    document.querySelector("#line").textContent = cue ? "Save fuel into the hairpin." : "Lift and coast through six.";
  }
  counter.textContent = t.toFixed(1) + " / 5.0 s";
  seek.setAttribute("aria-valuetext", t.toFixed(1) + " seconds of 5, " + (cue ? "AAA" : "BBB"));
}

function setPlayback(value) {
  playing = value;
  cancelAnimationFrame(frame);
  play.setAttribute("aria-label", playing ? "Pause captions" : "Play captions");
  document.querySelector("#play-icon").setAttribute("d",
    playing ? "M5 4h5v16H5zm9 0h5v16h-5z" : "M5 3v18l15-9z");
  if (playing) {
    if (Number(seek.value) >= duration) draw(0);
    started = performance.now() - Number(seek.value) * 1000;
    frame = requestAnimationFrame(tick);
  }
}

function tick(now) {
  const current = (now - started) / 1000;
  draw(Math.min(duration, current));
  if (current >= duration) setPlayback(false);
  else frame = requestAnimationFrame(tick);
}

play.addEventListener("click", () => setPlayback(!playing));
seek.addEventListener("input", () => {
  setPlayback(false);
  draw(Number(seek.value));
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) setPlayback(false);
});
draw(0);
document.querySelector(".transport").hidden = false;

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
filters.addEventListener("change", showResults);
filters.hidden = false;
showResults();

let dismiss;
for (const button of document.querySelectorAll("[data-copy]")) {
  button.hidden = false;
  button.addEventListener("click", async () => {
    const target = button.parentElement.querySelector("code");
    const status = document.querySelector("#message");
    try {
      await navigator.clipboard.writeText(target.textContent);
      status.textContent = "Copied to clipboard";
    } catch {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(target);
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = "Text selected. Use your device’s copy command.";
    }
    clearTimeout(dismiss);
    dismiss = setTimeout(() => { status.textContent = ""; }, 2600);
  });
}

const pages = [...document.querySelectorAll(".guide nav a")];
function trackPage() {
  const nearBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
  const current = nearBottom ? pages[pages.length - 1] :
    pages.filter(link => document.querySelector(link.hash).getBoundingClientRect().top <= 88).pop() || pages[0];
  for (const link of pages) {
    if (link === current) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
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

function updateChapter() {
  const time = player.hidden || film.ended ? -1 : film.currentTime;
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
  film.currentTime = start;
  film.play().catch(() => {
    // Keep the native controls available if playback needs another gesture.
  });
  film.focus({preventScroll: true});
  film.scrollIntoView({block: "nearest"});
}

function hideFilm() {
  film.pause();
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
film.addEventListener("timeupdate", updateChapter);
player.querySelector("button").addEventListener("click", hideFilm);
cinema.addEventListener("keydown", event => {
  if (event.key === "Escape" && !player.hidden && !document.fullscreenElement) hideFilm();
});
