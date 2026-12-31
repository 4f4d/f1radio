"use strict";

(() => {
  const get = id => document.getElementById(id);
  const task = get("task");
  const phrase = get("phrase");
  const query = get("query");
  const screen = get("console");
  const params = new URLSearchParams(location.search);
  const formats = [...get("formats").children];
  let format = formats.find(button => button.dataset.format === params.get("format"))?.dataset.format || "python";
  let examples;
  const lessons = {
    ranked: "Rules connect racing phrases by meaning. A higher score ranks a match earlier within this query. It isn’t a confidence percentage.",
    literal: "Find the words in order. Switch to ranked search to see how racing vocabulary changes the matches.",
    review: "Two drafts disagree on “stop” and “stock”. The queue puts that disagreement ahead of other flags, such as negation.",
    groups: "Calls published within 30 seconds of the first marker form a group. Timing alone can’t tell you who answered.",
    project: "The fuel project puts BBB first in race order. Each pick lasts 2.5 seconds. Python also shows the start and end on the project clock."
  };
  const searchKey = (mode, input) => mode + "-" + input.value;

  function showExample(updateURL = true) {
    const search = ["ranked", "literal"].includes(task.value);
    get("phrase-label").hidden = !search;
    get("lesson").textContent = lessons[task.value];
    const example = examples[search ? searchKey(task.value, phrase) : task.value];
    for (const button of formats) button.setAttribute("aria-pressed", button.dataset.format === format);
    get("code").textContent = format === "python" ? example.code : example.command + (format === "json" ? " --json" : "");
    get("result").textContent = format === "json" ? JSON.stringify(example.data, null, 2)
      : format === "cli" ? example.output : example.python;
    get("result").scrollTop = 0;
    get("result-title").textContent = format === "json" ? "JSON output" : "Output";
    if (updateURL) {
      const url = new URL(location.href);
      url.searchParams.set("task", task.value);
      url.searchParams.set("format", format);
      if (search) url.searchParams.set("phrase", phrase.value);
      else url.searchParams.delete("phrase");
      url.hash = "examples";
      history.replaceState(null, "", url);
    }
  }

  // The simulator reads the same CLI snapshots as the examples. One cue per draft.
  let view = "literal";
  let searchMode = "literal";
  let previous = "literal";
  let index = 0;
  let version = 0;
  let comparing = false;
  let picks = [];
  const review = () => examples.review.data.items;
  const versions = () => [review()[index].transcript, ...review()[index].alternatives];

  function rows() {
    switch (view) {
      case "project": return picks;
      case "groups":
        return examples.groups.data.conversations.flatMap((group, i) =>
          group.calls.map(call => ({ ...call, group: i + 1, trim: "0–5s" })));
      case "review":
        return review().map(({ transcript, reasons }) => ({
          driver: transcript.entry.driver, marker_utc: transcript.entry.date, lap: transcript.lap,
          text: transcript.draft[0].text, reasons, trim: "0–3.75s"
        }));
      default: return examples[searchKey(view, query)].data.hits.map(hit => ({ ...hit, trim: "0.5–3s" }));
    }
  }

  function render(message = "") {
    const list = rows();
    const active = list[index];
    const search = view === "literal" || view === "ranked";
    const project = view === "project";
    const headings = { literal: "Literal", ranked: "Ranked · Rules", review: "Review queue", groups: "2 conversations", project: "Project" };
    get("status").textContent = comparing ? "Compare versions" : headings[view] + " · " + list.length + (list.length === 1 ? " call" : " calls");
    query.closest("label").hidden = !search;
    get("count").textContent = picks.length;
    const mode = { literal: "search", ranked: "F2", groups: "F4", review: "F3", project: "c" }[view];
    for (const button of get("modes").children) {
      button.setAttribute("aria-pressed", button.dataset.key === mode);
    }
    const visible = comparing ? ["ArrowLeft", "ArrowRight", "Escape"] : [
      "ArrowUp", "ArrowDown", project ? "remove" : "a",
      view === "groups" && "A", view === "review" && "v", !search && "Escape"
    ];
    for (const button of get("actions").children) {
      button.hidden = !visible.includes(button.dataset.key);
      button.disabled = !active && button.dataset.key !== "Escape";
    }
    const display = comparing ? versions().map((draft, i) => ({
      ...active, label: i ? "Alternative" : "Active", text: draft.draft[0].text
    })) : list;
    const container = get("rows");
    container.replaceChildren();
    display.forEach((row, i) => {
      const button = document.createElement("button");
      button.dataset.row = i;
      button.setAttribute("aria-pressed", i === (comparing ? version : index));
      const label = row.label || (view === "groups" ? "G" + row.group : String(i + 1).padStart(2, "0"));
      for (const value of [label, row.driver, row.text, row.score?.toFixed(3) || row.marker_utc.slice(11, 19)]) {
        const span = document.createElement("span");
        span.textContent = value;
        button.append(span);
      }
      if (comparing) button.className = "version";
      container.append(button);
    });
    const detail = get("detail");
    if (!active) {
      detail.textContent = "No picks yet. Return to a call and press A to add it.";
    } else if (comparing) {
      detail.textContent = versions().length === 1 ? "Only one draft for this call." :
        "Selected " + (version ? "alternative" : "active draft") + " · Compare only. Verify against audio before accepting a version.";
    } else {
      const reasons = project ? "" : (active.reasons || active.concepts || []).join(", ");
      detail.textContent = [message, active.driver + " · Lap " + active.lap, active.marker_utc.slice(11, 19) + " UTC published",
        "Pick " + active.trim, reasons].filter(Boolean).join("  /  ");
    }
  }

  function switchTo(next) {
    if (next === "project" && view !== "project") previous = view;
    view = next;
    comparing = false;
    index = version = 0;
  }

  function act(key) {
    const list = rows();
    let message = "";
    switch (key) {
      case "reset":
        picks = [];
        query.selectedIndex = 0;
        searchMode = "literal";
        switchTo(searchMode);
        break;
      case "search": switchTo(searchMode = "literal"); break;
      case "F2":
        searchMode = searchMode === "ranked" ? "literal" : "ranked";
        switchTo(searchMode);
        break;
      case "ranked":
        searchMode = "ranked";
        switchTo(searchMode);
        break;
      case "F3": switchTo("review"); break;
      case "F4": switchTo("groups"); break;
      case "c": switchTo("project"); break;
      case "Escape":
        if (comparing) comparing = false;
        else switchTo(view === "project" ? previous : searchMode);
        break;
      case "ArrowLeft": if (comparing) version = Math.max(0, version - 1); break;
      case "ArrowRight": if (comparing) version = Math.min(versions().length - 1, version + 1); break;
      case "ArrowUp": if (!comparing) index = Math.max(0, index - 1); break;
      case "ArrowDown": if (!comparing && list.length) index = Math.min(list.length - 1, index + 1); break;
      case "v":
        if (view !== "review") return;
        comparing = true;
        version = 0;
        break;
      case "a":
      case "A": {
        if (!list[index] || comparing || view === "project" || (key === "A" && view !== "groups")) return;
        const added = key === "a" ? [list[index]] : list.filter(row => row.group === list[index].group);
        picks.push(...added);
        message = "Added " + added.length + (added.length === 1 ? " pick" : " picks");
        break;
      }
      case "remove":
        picks.splice(index, 1);
        index = Math.max(0, Math.min(index, picks.length - 1));
        break;
      default: return;
    }
    render(message);
  }

  window.addEventListener("hashchange", () => {
    if (location.hash === "#terminal") screen.focus({ preventScroll: true });
  });

  screen.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.row !== undefined) {
      if (comparing) version = Number(button.dataset.row);
      else index = Number(button.dataset.row);
      render();
      get("rows").children[button.dataset.row].focus({ preventScroll: true });
    } else {
      act(button.dataset.key === "F2" ? "ranked" : button.dataset.key);
      if (button.hidden || button.disabled) screen.focus({ preventScroll: true });
    }
  });
  screen.addEventListener("keydown", event => {
    if (event.metaKey || event.ctrlKey || event.altKey || query.contains(event.target)) return;
    if (!["F2", "F3", "F4", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Escape", "a", "A", "v", "c"].includes(event.key)) return;
    event.preventDefault();
    const rowFocused = get("rows").contains(event.target);
    act(event.shiftKey && event.key === "a" ? "A" : event.key);
    if (rowFocused || event.target.hidden || event.target.disabled) {
      (get("rows").querySelector('[aria-pressed="true"]') || screen).focus({ preventScroll: true });
    }
    if (event.key.startsWith("Arrow")) {
      get("rows").querySelector('[aria-pressed="true"]')?.scrollIntoView({block: "nearest"});
    }
  });

  for (const button of document.querySelectorAll("[data-snippet]")) {
    button.onclick = () => window.siteCopy(button, get(button.dataset.snippet).textContent);
  }
  get("copy-code").onclick = event => window.siteCopy(event.currentTarget, get("code").textContent);
  get("copy-output").onclick = event => window.siteCopy(event.currentTarget, get("result").textContent);

  fetch("data/examples.json").then(response => {
    if (!response.ok) throw new Error(response.status);
    return response.json();
  }).then(data => {
    examples = data;
    for (const select of [task, phrase]) {
      if ([...select.options].some(option => option.value === params.get(select.id))) select.value = params.get(select.id);
      select.onchange = () => showExample();
    }
    for (const button of formats) button.onclick = () => {
      format = button.dataset.format;
      showExample();
    };
    for (const option of phrase.options) query.append(option.cloneNode(true));
    query.onchange = () => {
      index = 0;
      render();
      screen.focus({ preventScroll: true });
    };
    showExample(false);
    render();
    get("examples").hidden = screen.hidden = false;
    if (location.hash === "#terminal" || location.hash === "#examples") {
      get(location.hash.slice(1)).scrollIntoView();
      if (location.hash === "#terminal") screen.focus({ preventScroll: true });
    }
  }).catch(() => { get("load-error").hidden = false; });
})();
