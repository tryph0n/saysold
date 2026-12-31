{% load static %}// The service worker: it shows the main pages at once, with or without network. queue.js renews the copies.
// This file is a Django template: when a static file changes, its name changes here, and the phone updates.
const OFFLINE = "{% url 'offline' %}"; // and one more for each case, see offline.html
const FILES = ["{% static 'book/style.css' %}", "{% static 'book/queue.js' %}", "{% static 'book/saved.js' %}", "{% static 'book/sale.js' %}", "{% static 'book/keypad.js' %}",
  "{% static 'book/icon.svg' %}", OFFLINE, OFFLINE + "?sent", OFFLINE + "?undo", OFFLINE + "?out", OFFLINE + "?in"];
const ENTRY = "{% url 'in_phone' %}"; // one copy for the page of each entry, whose address starts so
const FONTS = ["{% static 'book/fonts/readex-pro-latin.woff2' %}", "{% static 'book/fonts/readex-pro-arabic.woff2' %}"];

self.addEventListener("install", (event) => {
  event.waitUntil(install());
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
  const { pathname, search } = new URL(request.url), entry = pathname.startsWith(ENTRY) && (await caches.match(ENTRY, { cacheName: "pages" }));
  const own = (await copy()) ?? ((!search && entry) || null);
  if (own && !request.url.includes("/customer/")) return own;
  const patience = own ? 3 : request.url.endsWith("/export/") ? 120 : 20; // seconds. A large notebook is long to write
  const late = new Promise((resolve) => setTimeout(resolve, patience * 1000));
  // On "back" the request asks for what the browser's own cache holds, however old, and earlier versions left pages there.
  // "reload" goes to the server and drops them. A form goes as it is: the server must see which site it comes from.
  const asked = request.method === "GET" ? fetch(request.url, { cache: "reload", redirect: "manual" }) : fetch(request);
  const answer = await Promise.race([asked.catch(() => {}), late]);
  if (answer?.status < 500) return answer;
  return own ?? (entry || (await copy({ ignoreSearch: true }))) ?? caches.match(OFFLINE + lost(request));
}

// What is true when no answer comes to a form. queue.js sends most of them by itself and stays on its page.
function lost({ method, url }) {
  if (method !== "POST") return "";
  if (url.endsWith("/login/")) return "?in";
  if (url.endsWith("/logout/")) return "?out";
  return /\/(cancel|restore)\/$/.test(url) ? "?undo" : "?sent";
}

// The server says "immutable" of a file whose name holds a hash of its content, and of no other: its copy is right for ever.
const lasts = (copy) => copy?.headers.get("Cache-Control")?.includes("immutable");

// The new files, and the pages of offline.html. Everything has come before anything is written: when the network stops
// on the way, the version already there goes on, with its own pages. The fonts come after, and nothing waits for them: on
// a weak network an answer may never come, and the app works without them. The next page asks for the one that is missing.
async function install() {
  const files = await caches.open("files");
  await bring(files, FILES);
  for (const font of FONTS) bring(files, [font]).catch(() => {});
}
async function bring(files, urls) {
  const missing = [];
  for (const url of urls) if (!lasts(await files.match(url))) missing.push(url);
  const answers = await Promise.all(missing.map(ask));
  if (!answers.every(({ ok }) => ok)) throw new Error("not all the files");
  for (const [n, url] of missing.entries()) await keep(files, url, answers[n]);
}

// The copy at once. When it does not last, a new one behind it for the next time.
async function file(event) {
  const { url } = event.request, files = await caches.open("files"), copy = await files.match(url);
  if (lasts(copy)) return copy;
  const fresh = ask(url).then(async (answer) => {
    if (answer.ok) await keep(files, url, answer.clone()).catch(() => {}); // no room left: the page still has its style
    return answer;
  });
  if (copy) event.waitUntil(fresh.catch(() => {}));
  return copy ?? fresh;
}

// The whole answer, or an error when it is cut short. "no-cache": the browser's own cache may hold an old one.
// A server for development says nothing about it. The next page would then take the old style from memory, and not ask here.
async function wholeOf(url) {
  const answer = await fetch(url, { cache: "no-cache" }), whole = new Response(await answer.blob(), answer);
  if (!whole.headers.has("Cache-Control")) whole.headers.set("Cache-Control", "no-cache");
  return whole;
}

// One request at a time for each file. On a weak network an answer may hang, and each page asks for its files again:
// a browser has few connections to one server, and what waits to be sent needs one.
const pending = new Map();
function ask(url) {
  const { href } = new URL(url, location);
  if (!pending.has(href)) pending.set(href, wholeOf(href).finally(() => pending.delete(href)));
  return pending.get(href).then((answer) => answer.clone());
}

// Two pages may ask for the same file together, and queue.js writes too, under the same lock: the first one is enough.
const keep = (files, url, answer) => navigator.locks.request("files", async () => {
  if (!lasts(await files.match(url))) await files.put(url, answer);
});
