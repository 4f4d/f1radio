"use strict";

(() => {
  const input = document.querySelector("#doc-search");
  const status = document.querySelector("#doc-filter [role=status]");
  const empty = document.querySelector("#doc-empty");
  const topics = Array.from(document.querySelectorAll(".doc-index nav a"), link => {
    const section = document.querySelector(link.hash);
    return {link, section, text: section.textContent.toLowerCase()};
  });

  function filter() {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    let count = 0;
    for (const {link, section, text} of topics) {
      link.hidden = section.hidden = !words.every(word => text.includes(word));
      if (!link.hidden) count++;
    }
    empty.hidden = count > 0;
    status.textContent = count + (count === 1 ? " topic" : " topics");
  }

  function updateQuery() {
    const url = new URL(location.href);
    const query = input.value.trim();
    url.searchParams.delete("focus");
    if (query) url.searchParams.set("q", query);
    else url.searchParams.delete("q");
    url.hash = "";
    history.replaceState(null, "", url);
    filter();
    const layout = document.querySelector(".doc-layout");
    if (layout.getBoundingClientRect().top < 0) layout.scrollIntoView();
  }

  function restore() {
    input.value = new URLSearchParams(location.search).get("q") || "";
    filter();
    const target = topics.find(({link}) => link.hash === location.hash);
    if (target?.section.hidden) {
      input.value = "";
      const url = new URL(location.href);
      url.searchParams.delete("q");
      history.replaceState(null, "", url);
      filter();
      target.section.scrollIntoView();
    }
  }

  function focusSearch() {
    input.focus();
    input.select();
  }

  document.querySelector("#doc-filter").hidden = false;
  restore();
  if (new URLSearchParams(location.search).get("focus") === "search") focusSearch();
  window.addEventListener("popstate", restore);
  input.addEventListener("input", updateQuery);
  empty.querySelector("button").addEventListener("click", () => {
    input.value = "";
    updateQuery();
    focusSearch();
  });
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      focusSearch();
    }
  });
  input.addEventListener("keydown", event => {
    const first = topics.find(({link}) => !link.hidden);
    if (event.key === "Escape") {
      event.preventDefault();
      input.value = "";
      updateQuery();
    } else if (first && (event.key === "ArrowDown" || event.key === "Enter")) {
      event.preventDefault();
      if (event.key === "Enter") first.link.click();
      else first.link.focus();
    }
  });
  document.querySelector(".doc-index nav").addEventListener("keydown", event => {
    if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    const links = topics.map(topic => topic.link).filter(link => !link.hidden);
    const next = links.indexOf(event.target) + (event.key === "ArrowDown" ? 1 : -1);
    (links[next] || input).focus();
  });

  for (const block of document.querySelectorAll(".doc-content pre")) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Copy";
    button.addEventListener("click", () => window.siteCopy(button, block.querySelector("code").textContent));
    block.append(button);
  }
})();
