"use strict";

(() => {
  const input = document.querySelector("#doc-search");
  const status = document.querySelector("#doc-filter [role=status]");
  const empty = document.querySelector("#doc-empty");
  const topics = Array.from(document.querySelectorAll(".doc-index nav a"), link => {
    const section = document.querySelector(link.hash);
    return {link, section, text: section.textContent.toLowerCase()};
  });

  const index = document.querySelector(".doc-index nav");
  const sidebar = index.parentElement;
  const stickyBar = matchMedia("(max-width: 760px) and (min-height: 491px)");
  new ResizeObserver(() => {
    sidebar.parentElement.style.setProperty("--index-height", sidebar.offsetHeight + "px");
    scheduleActive();
  }).observe(sidebar);
  const visibleTopics = () => topics.filter(({link}) => !link.hidden);

  function setActive(topic, reveal = false) {
    for (const item of topics) {
      const active = item === topic;
      item.link.classList.toggle("is-active", active);
      if (active) item.link.setAttribute("aria-current", "location");
      else item.link.removeAttribute("aria-current");
    }
    if (topic && reveal) keepTopicVisible(topic.link);
  }

  function keepTopicVisible(link) {
    const narrow = matchMedia("(max-width: 760px)").matches;
    const navBounds = index.getBoundingClientRect();
    const linkBounds = link.getBoundingClientRect();
    if (narrow) {
      if (linkBounds.left < navBounds.left) index.scrollLeft -= navBounds.left - linkBounds.left;
      else if (linkBounds.right > navBounds.right) index.scrollLeft += linkBounds.right - navBounds.right;
      return;
    }
    const bounds = sidebar.getBoundingClientRect();
    const inset = 12;
    if (linkBounds.top < bounds.top + inset) sidebar.scrollTop -= bounds.top + inset - linkBounds.top;
    else if (linkBounds.bottom > bounds.bottom - inset) sidebar.scrollTop += linkBounds.bottom - bounds.bottom + inset;
  }

  function updateActive() {
    const shown = visibleTopics();
    if (!shown.length) return;
    const documentEnd = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 3;
    if (documentEnd) {
      setActive(shown.at(-1), true);
      return;
    }
    const marker = window.scrollY + (stickyBar.matches ? sidebar.offsetHeight + 40 : Math.min(150, window.innerHeight * 0.24));
    let current = shown[0];
    for (const item of shown) {
      if (item.section.getBoundingClientRect().top + window.scrollY <= marker) current = item;
    }
    setActive(current, true);
  }

  let scrollFrame = 0;
  function scheduleActive() {
    if (scrollFrame) return;
    scrollFrame = requestAnimationFrame(() => {
      scrollFrame = 0;
      updateActive();
    });
  }

  function filter() {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    let count = 0;
    for (const {link, section, text} of topics) {
      link.hidden = section.hidden = !words.every(word => text.includes(word));
      if (!link.hidden) count++;
    }
    empty.hidden = count > 0;
    status.textContent = count + (count === 1 ? " topic" : " topics");
    updateActive();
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
    requestAnimationFrame(updateActive);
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
  window.addEventListener("scroll", scheduleActive, {passive: true});
  window.addEventListener("resize", scheduleActive, {passive: true});
  index.addEventListener("click", event => {
    const link = event.target.closest("a");
    const topic = topics.find(item => item.link === link);
    if (topic) setActive(topic, true);
  });
  index.addEventListener("keydown", event => {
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
