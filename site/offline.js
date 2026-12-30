"use strict";

// Installed on request only. The offline copy is a snapshot of public files.
// No request URLs, searches, user files or provider responses are added at runtime.
const prefix = "f1radio-static-" + self.registration.scope + "-";
const cacheName = prefix + "2.2.0-3";
const pages = ["index", "coverage", "developers", "replay", "studio", "docs", "films", "changelog"];
const scripts = ["app", "main", "theme", "coverage", "developers", "docs", "session", "replay", "studio"];
const files = [
  ...pages.map(name => name + ".html"),
  ...scripts.map(name => name + ".js"),
  ...["style", "app", "coverage", "developers", "docs", "replay", "studio"].map(name => name + ".css"),
  "app.webmanifest", "assets/mark.svg", "assets/icon-192.png", "assets/icon-512.png", "assets/font.css",
  "assets/fuel.srt", "assets/fuel.vtt", "assets/spaced.srt", "assets/spaced.vtt",
  "assets/suzuka.webp", "assets/suzuka-small.webp", "assets/imola-1.webp", "assets/imola-2.webp",
  "films/forecast.jpg", "films/pit-wall.jpg", "films/pit-wall-wave.svg", "films/search.webp",
  "films/replay.webp", "films/export.webp", "films/pit-wall.en.vtt", "films/forecast.en.vtt",
  "data/coverage.json", "data/examples.json", "data/japan.jsonl", "data/westhaven/calls.json",
  "data/westhaven/markers.jsonl", "data/westhaven/race.json", "data/westhaven/westhaven.zip",
  ...Array.from({ length: 6 }, (_, i) => "data/westhaven/clips/riv-0" + (i + 1) + ".mp3")
];
const allowed = new Set(files.map(file => new URL(file, self.registration.scope).href));

self.addEventListener("install", event => {
  event.waitUntil(caches.open(cacheName).then(cache => cache.addAll(files)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith(prefix) && name !== cacheName) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});
self.addEventListener("fetch", event => {
  if (event.request.method !== "GET" || event.request.headers.has("range")) return;
  const url = new URL(event.request.url);
  url.search = "";
  if (url.href === self.registration.scope) url.pathname += "index.html";
  if (!allowed.has(url.href)) return;
  event.respondWith(fetch(event.request).catch(async () =>
    (await caches.match(url.href, {cacheName})) || Response.error()));
});
