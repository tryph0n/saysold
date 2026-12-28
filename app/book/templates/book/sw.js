{% load static %}// The service worker: it shows the main pages at once, with or without network. queue.js renews the copies.
// This file is a Django template: when a static file changes, its name changes here, and the phone updates.
const OFFLINE = "{% url 'offline' %}"; // and one more for each case, see offline.html
const FILES = ["{% static 'book/style.css' %}", "{% static 'book/queue.js' %}", "{% static 'book/icon.svg' %}",
  OFFLINE, OFFLINE + "?sent", OFFLINE + "?undo", OFFLINE + "?out", OFFLINE + "?in"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open("files").then((files) => files.addAll(FILES)));
  self.skipWaiting();
});
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.mode === "navigate") event.respondWith(page(event.request));
  else if (event.request.url.startsWith(location.origin + "/static/")) event.respondWith(file(event));
});

// A copy at once, but for a customer: sums are read aloud there, so 3 seconds for the network first.
async function page(request) {
  const copy = (more) => caches.match(request, { cacheName: "pages", ...more }); // never for a form that is sent (POST)
  const own = await copy();
  if (own && !request.url.includes("/customer/")) return own;
  const patience = own ? 3 : request.url.endsWith("/export/") ? 120 : 20; // seconds. A large notebook is long to write
  const late = new Promise((resolve) => setTimeout(resolve, patience * 1000));
  // On "back" the request asks for what the browser's own cache holds, however old, and earlier versions left pages there.
  // "reload" goes to the server and drops them. A form goes as it is: the server must see which site it comes from.
  const asked = request.method === "GET" ? fetch(request.url, { cache: "reload", redirect: "manual" }) : fetch(request);
  const answer = await Promise.race([asked.catch(() => {}), late]);
  if (answer?.status < 500) return answer;
  return own ?? (await copy({ ignoreSearch: true })) ?? caches.match(OFFLINE + lost(request));
}

// What is true when no answer comes to a form. queue.js sends most of them by itself and stays on its page.
function lost({ method, url }) {
  if (method !== "POST") return "";
  if (url.endsWith("/login/")) return "?in";
  if (url.endsWith("/logout/")) return "?out";
  return /\/(cancel|restore)\/$/.test(url) ? "?undo" : "?sent";
}

// The copy at once, and a new one behind it for the next time.
async function file(event) {
  const files = await caches.open("files"), copy = await files.match(event.request);
  const fresh = fetch(event.request).then(async (response) => {
    if (response.ok) await files.put(event.request, response.clone());
    return response;
  });
  if (copy) event.waitUntil(fresh.catch(() => {}));
  return copy ?? fresh;
}
