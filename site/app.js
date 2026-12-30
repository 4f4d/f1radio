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
    if (event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey) &&
        !event.altKey && !document.getElementById("doc-search")) {
      event.preventDefault();
      location.assign("docs.html?focus=search");
    }
  });
  mast.classList.add("menu-ready");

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
})();
