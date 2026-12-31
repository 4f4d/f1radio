"use strict";

// Resolve the saved preference before painting, including when storage is blocked.
const appearance = window.matchMedia("(prefers-color-scheme: dark)");
let preference;
try { preference = localStorage.getItem("f1radio-theme"); } catch {}
function applyTheme() {
  const dark = preference ? preference === "dark" : appearance.matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector('meta[name="theme-color"]').content = dark ? "#0d1114" : "#f8f8f6";
}
applyTheme();

document.addEventListener("DOMContentLoaded", () => {
  const theme = document.querySelector("#theme");
  function syncTheme() {
    applyTheme();
    const dark = document.documentElement.dataset.theme === "dark";
    theme.removeAttribute("aria-pressed");
    theme.setAttribute("aria-label", dark ? "Dark mode. Switch to light mode" : "Light mode. Switch to dark mode");
    theme.querySelector("span").textContent = dark ? "Dark" : "Light";
    theme.title = dark ? "Switch to light mode" : "Switch to dark mode";
  }
  theme.addEventListener("click", () => {
    preference = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    try { localStorage.setItem("f1radio-theme", preference); } catch {}
    syncTheme();
  });
  appearance.addEventListener("change", syncTheme);
  syncTheme();
  theme.hidden = false;
});
