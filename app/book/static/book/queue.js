// The notebook without network. This file never counts money and never decides anything: it keeps what
// was typed, sends it to Django as an ordinary form, and shows what Django answers.
// In the phone, the queue (IndexedDB) holds the forms that the server has not confirmed yet, and the
// copies (Cache, "pages") are the last version of the main pages, which sw.js shows. A copy holds no key
// that could be old: the id is drawn at each save, the CSRF token is read in the cookie at each sending.
// saved.js shows the page of an entry after saving.

document.documentElement.classList.add("script"); // style.css: what a page without the script has to show
const $ = (selector, inside = document) => inside.querySelector(selector);
const token = () => document.cookie.match(/csrftoken=([^;]+)/)?.[1] ?? "";
const dropTokens = (page) => page.querySelectorAll("[name=csrfmiddlewaretoken]").forEach((field) => field.remove());
const parse = (html) => new DOMParser().parseFromString(html, "text/html");

let saving = false; // a second tap on "Save" does nothing
let sending = false, again = false; // one exchange at a time; asked meanwhile, another one follows
let reopened = null; // the refused entry that is open in the form
let unsent = [], removals = []; // what waits
let shown; // the same, as it is on the screen
let timer; // the next exchange: the phone does not always tell when the network is back
const SOON = 4000; // milliseconds. No answer, or a statement that is not sure: somebody may be waiting for it

// ---------- The queue

// Opened for each job: iPhones drop a connection that stays open in the background.
function queue(mode, job) {
  return new Promise((resolve, reject) => {
    const opening = indexedDB.open("saysold", 1);
    opening.onupgradeneeded = () => opening.result.createObjectStore("queue", { keyPath: "id" });
    opening.onerror = () => reject(opening.error);
    opening.onsuccess = () => {
      const work = opening.result.transaction("queue", mode);
      const request = job(work.objectStore("queue"));
      work.onabort = () => reject(work.error);
      work.oncomplete = () => (opening.result.close(), resolve(request.result));
    };
  });
}
// A browser that keeps nothing (private browsing) has nothing waiting. Then "What you write is kept here" is not true.
const nothing = () => (document.documentElement.classList.add("forgets"), []);
const waiting = async () => (await queue("readonly", (store) => store.getAll()).catch(nothing)).sort((a, b) => a.at - b.at);
// For this tab it is no departure to discover (showWaiting): the answer that made it leave counts it.
async function forget(id) {
  await queue("readwrite", (store) => store.delete(id));
  [unsent, removals] = [unsent, removals].map((items) => items.filter((item) => item.id !== id));
  tellTabs();
}

// Keep an entry, in the place of another one or not: both at once, or a phone that dies between the two has two sales.
const keep = (item, old) => queue("readwrite", (store) => {
  if (old) store.delete(old);
  return store.put({ id: crypto.randomUUID(), at: Date.now(), ...item });
});

// Write something on an entry that waits, unless it was removed meanwhile.
const note = (id, news) => queue("readwrite", (store) => {
  const reading = store.get(id);
  reading.onsuccess = () => reading.result && store.put({ ...reading.result, ...news });
  return reading;
});

// ---------- Saving a form

addEventListener("formdata", (event) => event.formData.set("csrfmiddlewaretoken", token()));

addEventListener("submit", async (event) => {
  const form = event.target, button = event.submitter;
  if ($("[type=password]", form)) return; // signing in: the ordinary way
  event.preventDefault();
  if (form.method === "get" || saving) return; // the search is already done while typing
  if (button?.dataset.ask && !confirm(button.dataset.ask)) return; // settle.html: money
  if (!form.dataset.queue) return "leave" in form.dataset ? leave(form, button) : sendNow(form, button);
  if ($(".customers", form) && !("chosen" in form.dataset)) { // the Enter key, after a name: new when nobody matches
    if (form.elements.name.value.trim() && !$("[data-name]:not([hidden])", form)) $(".new", form).click();
    return;
  }
  if (!form.amount.value && !form.packs?.value) return form.amount.focus();
  saving = true;
  const data = read(form, button);
  // The day of the phone, 2026-12-31. A refused entry that is corrected keeps the day when it was written.
  if (!data.get("day")) data.set("day", reopened?.fields.find(([name]) => name === "day")[1] ?? new Date().toLocaleDateString("sv"));
  const customer = data.get("customer") || form.action.match(/customer\/([^/]+)/)?.[1], id = crypto.randomUUID();
  try {
    await keep({ id, url: form.action, fields: [...data], customer, name: data.get("name"), typed: typed(form, button) }, reopened?.id);
  } catch {
    saving = false;
    return sendNow(form, button, data); // this browser keeps nothing
  }
  tellTabs(); // not in the "try": the entry is kept by now, and sendNow() would write it again with another id
  if (!localStorage.askedToKeep) navigator.storage?.persist?.(); // asked once: do not erase the queue to make room
  localStorage.askedToKeep = "yes";
  const page = hasPage(form) && (await savedPage.pathTo(id));
  if (!page) return goTo(form.dataset.queue);
  goOn(() => {
    going = location.pathname; // "Back" before the page has come: this one is loaded again, or it would stay with `saving`
    location.replace(page);
  });
});

// Does the page of the entry come after this form? Not after an old debt: they are copied in a series, and the next form comes.
// Nor after an "Undo" in the bar over a form: what is typed there would be lost, so the bar says it.
const hasPage = (form) => form.dataset.queue === "/" || ("page" in form.dataset && (isStart() || !form.closest(".said")));

function read(form, button) {
  const data = new FormData(form);
  if (button?.name) data.set(button.name, button.value);
  return data;
}

// What was typed, with each sum as Django shows it: Karim, $180, On credit.
function typed(form, button) {
  const fields = [...form.elements].filter((field) => "typed" in field.dataset && field !== button && field.value);
  const currency = fields.find((field) => field.type === "radio" && field.checked)?.dataset.typed;
  fields.sort((one, other) => ("word" in one.dataset) - ("word" in other.dataset)); // the total, then the part paid of it
  const words = fields.filter((field) => field.type !== "radio").map((field) => {
    const word = (field.dataset.keyboard ?? field.inputMode) === "decimal" ? // keypad.js puts the keyboard of the phone away
      sumOf(field.value.trim(), currency) : field.dataset.typed || field.value;
    return [field.dataset.word, word].filter(Boolean).join(" ");
  });
  return [form.dataset.typed, ...words, button.dataset.typed || button.textContent.trim()].filter(Boolean);
}

const withCommas = (digits) => digits.replace(/\B(?=(\d{3})+$)/g, ","); // keypad.js too

// The sum that read_amount in amounts.py will read, in the form of show_amount. A form that is refused, or that only Django
// reads (Arabic digits, for example), stays as typed: "1.500" is fifteen hundred, and must say so before it leaves. Zero and
// a sum over the limit keep their value here: Django refuses them in words. sale.js uses it too.
function sumOf(text, currency) {
  const [, whole, mark, point, cents = ""] = text.match(/^([1-9]\d{0,2}([., ])\d{3}(?:\2\d{3})*|\d+)(?:([.,])(\d\d?))?$/) ?? [];
  const unclear = !whole || (mark && mark === point) || (currency === "LBP" && Number(cents));
  const number = unclear ? text : withCommas(whole.replace(/[., ]|^0+(?=\d)/g, ""))
    + (Number(cents) ? `.${cents.padEnd(2, "0")}` : "");
  return (currency === "LBP" ? "LBP\u00a0" : "$") + number;
}

// How long a sum is, for its size: as LENGTHS in amounts.py.
function lengthOf(sum) {
  const signs = sum.replace(/^\D+/, "").length;
  return signs >= "100,000,000,000".length ? " longest" : signs >= "1,000,000,000".length ? " longer" : signs >= "100,000,000".length ? " long" : "";
}
// Words with sums in them: a part of a sum would read as another sum, so each one stays on one line, as with mark_sums.
const withSums = (words) => words.split(/((?:\$|LBP\u00a0)[\d.,]*\d)/).map((part, n) => (n % 2
  ? Object.assign(document.createElement("bdi"), { className: `within${lengthOf(part)}`, dir: "ltr", textContent: part }) : part));

async function leave(form, button) {
  if ((await waiting()).length) $(".problem", form).hidden = false;
  else sendNow(form, button); // the copies are erased by the sign-in page: without network, nothing is lost
}

// What cannot wait: a correction, "Undo", a name, signing out. The page stays until the answer comes, and when none
// comes, it says what is true. The same thing tapped again has the same id: it counts once. When it changes the book, the
// answer is the next page itself: a second request for it could fail.
async function sendNow(form, button, data = read(form, button)) {
  const asPage = hasPage(form), next = form.dataset.queue ?? form.dataset.next, content = String(new URLSearchParams(data));
  if (form.dataset.content !== content) Object.assign(form.dataset, { content, id: crypto.randomUUID() });
  data.set("id", form.dataset.id);
  data.set("answer", asPage ? "page" : next ? "done" : "message");
  const offline = !navigator.onLine && !("sent" in form.dataset); // before sending: after, nobody knows if it had left
  saving = button.disabled = true;
  tell(form, "");
  doubt(); // from now on, and until the server has said what it holds
  tellTabs(); // now too: this page may be left before the answer
  const { response, page, signedOut, sure } = await ask(form.action, { method: "POST", body: new URLSearchParams(data) }).catch(() => ({}));
  if (signedOut) return goTo(response.url); // with the page to come back to
  if (page?.body.dataset.done === form.dataset.id) {
    tellTabs();
    const elsewhere = form.closest(".said") && opened(); // a customer was opened meanwhile, with what is typed there
    if (asPage && !elsewhere) return savedPage.arrive(page, sure, response.status === 409);
    if (next) return goTo(next + "?done"); // an address without a copy: the new page
    saving = false; // it has come back: its statement counts it
    if (asPage) sayDone(form, page);
    else {
      say(page);
      keepTap(); // another "Undo" is under the finger
      takeTap();
    }
  } else if (response?.status === 422) {
    show($("main", page)); // the same form, with what is wrong or a question
  } else {
    const footer = $("footer").dataset;
    tell(form, offline ? form.dataset.failed ?? footer.failed : footer.unsure);
    if (!offline) form.dataset.sent = ""; // it may be done: no later try can say that it is not, and saved.js keeps the page
    toggled = null; // nothing came under the finger, and the same button is to be tapped again
    doubt(); // a statement asked before this moment may be older than what the server has just done
    tellTabs();
  }
  saving = button.disabled = false;
  exchange();
}

// "Cancelled: Karim", in the place of what was said of this entry: the title of its page, which does not come now.
function sayDone(form, page) {
  const name = $("h2 bdi", page);
  $("p", form.closest(".said")).replaceChildren($("h1", page).textContent, ...(name ? [": ", name] : []));
  form.remove();
}

// Say it beside the button that was tapped. For "Undo", in the bar at the bottom, which stays, or above the buttons of the
// page: they stand on the bottom of the screen, so nothing moves under a finger that taps again.
function tell(form, text) {
  const line = form.closest(".said"), place = line ? $("p", line) : form;
  $(".failed", place)?.remove();
  if (!text) return;
  place[form.matches("footer > form") ? "prepend" : "append"](Object.assign(document.createElement("small"), { className: "failed", role: "alert", textContent: text }));
  $(".failed", place).scrollIntoView({ block: "nearest" }); // under the last button of a long form, it would be out of sight
}

// Another content for this page, with something to answer in it.
function show(main) {
  dropTokens(main);
  $("main").replaceWith(main);
  $("footer [name=account]")?.remove(); // the payment of the page of a customer: one form at a time
  watchSums();
  scrollTo(0, 0);
  $(".problem", main)?.scrollIntoView({ block: "nearest" }); // a question is beside its field, maybe far down
}

// ---------- Sending, and renewing the pages

async function exchange() {
  if (!("signedIn" in document.body.dataset)) return;
  if ((again = sending)) return; // the one that is running will start another
  sending = true;
  clearTimeout(timer);
  let written = 0, gone; // `gone`: left the phone, no answer yet
  let counted; // `doubts` when the page that is open came with an answer: the same at the end, no need to ask for it again
  try {
    for (const item of (await showWaiting()).filter((item) => !item.html)) { // a refused one, or one with a question, waits for the person
      const body = new URLSearchParams(item.fields);
      const more = { id: item.id, answer: savedPage.isOf(item) ? "page" : "message", nth: written + 1, csrfmiddlewaretoken: token() };
      for (const [name, value] of Object.entries(more)) body.set(name, value);
      gone = navigator.onLine && item.id;
      const late = async () => (sayOffline(), await note(item.id, { noAnswer: true }), showWaiting());
      const { response, page, sure } = await askSignedIn(item.url, { method: "POST", body }, late);
      gone = null;
      if (![...unsent, ...removals].some((one) => one.id === item.id)) continue; // removed on its way, or sent by another tab
      const reason = response.status === 422 && [...page.querySelectorAll(".problem p")].map((line) => line.textContent).join(" ");
      // An entry leaves the phone only when Django names it as done. Whatever else comes back (404, 403,
      // 500, the page of a hotel Wi-Fi), it stays, and it will be sent again.
      const done = page.body.dataset.done === item.id;
      if (done) await forget(item.id);
      else if (response.status >= 500) await note(item.id, { noAnswer: true }); // it may have failed after it wrote
      else if (reason) await note(item.id, { reason, asks: !$(".problem:not(.question)", page), html: page.documentElement.outerHTML });
      await showWaiting(); // before the message: never "Not sent yet" beside "Sale written"
      const current = sure();
      if (done) doubt(); // what was offered before does not count this entry
      if (done && savedPage.isOf(item)) { // at once: the sums of the other pages take long
        savedPage.show(page, current);
        if (current) counted = doubts;
      }
      if (say(page) && !item.removed) written += 1;
    }
    const { copy, also, entry: blank } = $("main").dataset; // a page without data-copy may hold a question: leave it alone
    if (copy === "") await renew(location.pathname);
    if (counted !== doubts) await savedPage.renew();
    for (const box of document.querySelectorAll("[data-customer]:not(.receipt *)")) await askStatement(box); // savedPage has its own
    for (const url of [also, blank]) if (url) await renew(url);
    sayOffline(false); // for a page that has no copy, and so no sums to renew
    const unsure = $("[data-customer][data-old]") && !savedPage.isHeld(); // a statement that the next exchange can bring back
    timer = setTimeout(exchange, unsure ? SOON : 60000); // even when all is sure: another phone may write
  } catch {
    if (gone) await note(gone, { noAnswer: true });
    doubt();
    sayOffline();
    timer = setTimeout(exchange, SOON);
  } finally {
    sending = false;
    await showWaiting();
    if (again) exchange();
  }
}

// After 3 seconds without an answer the page says so. After 20 the request is given up. `sure`: see doubt().
async function ask(url, options, late = sayOffline) {
  const control = new AbortController(), asked = doubts;
  const waited = setTimeout(late, 3000), end = setTimeout(() => control.abort(), 20000);
  try {
    const response = await fetch(url, { ...options, signal: control.signal }), page = parse(await response.text());
    await showWaiting(); // what left the phone meanwhile may not be in this answer
    return { response, page, sure: () => asked === doubts, signedOut: page.body.dataset.written && new URL(response.url).pathname === "/login/" };
  } finally {
    clearTimeout(waited);
    clearTimeout(end);
  }
}

// When the session is over, the copies go away and the queue stays.
async function askSignedIn(url, options, late) {
  const answer = await ask(url, options, late);
  if (!answer.signedOut) return answer;
  await caches.delete("pages");
  goTo("/login/");
  throw new Error("signed out");
}

// Say at the bottom of a page that there is no network, or not any more, and how old its sums are.
function sayOffline(offline = true, page = document) {
  const written = new Date(page.body.dataset.written), shown = { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" };
  const line = $("#offline", page);
  line.hidden = !offline;
  $("time", line)?.replaceChildren(written.toLocaleString([], shown));
  sayTime(page);
  if (offline && page === document) savedPage.noNetwork();
}

// ".written" is always there, above the list, on the page of a customer and in his payment: the hour of the sums, as Django
// writes it, and the day when it is another one. The first toLocale... of a page is slow on a phone: today does without it.
function sayTime(page = document) {
  const written = new Date(page.body.dataset.written), hour = written.toTimeString().slice(0, 5).replace(/^0/, "");
  const today = written.toDateString() === new Date().toDateString();
  const time = today ? hour : `${written.toLocaleDateString([], { day: "numeric", month: "short" })}, ${hour}`;
  for (const line of page.querySelectorAll(".written")) {
    ($("time", line) ?? line).replaceChildren(today && line.dataset.today ? line.dataset.today.replace("{time}", hour) : time);
  }
}

// Show what the server has to say, and take it out of the page: it is said once.
function say(page) {
  const news = page.querySelectorAll("#said > *");
  if (!news.length) return false;
  doubt(); // something was written: a statement that was asked for before it may not count it
  if (saving) $("#said").append(...news); // an "Undo" may be on its way from there: its line stays, for its answer
  else $("#said").replaceChildren(...news);
  mark();
  showLast();
  return true;
}

// Little room at the bottom: the last thing said is the one in sight.
function showLast() {
  $(".news").scrollTop = $(".news").scrollHeight;
}

// Ask for a page again, keep a copy of it, and correct the sums on the screen if it is the page we are on.
async function renew(url) {
  const { response, page } = await askSignedIn(url);
  if (!response.ok || !page.body.dataset.written) throw new Error("not one of our pages");
  dropTokens(page);
  say(page);
  // Its style and its script first: without them, a copy is of no use. Only when they are missing, because
  // Safari breaks a file that is written again while it is read. sw.js writes them as they come, once it is at work.
  for (const { href, src } of page.querySelectorAll("[rel=stylesheet], script")) await keepFile(href ?? src);
  // The fonts too, but the copy is good without them: it does not wait for them.
  for (const { href } of page.querySelectorAll("[rel=preload]")) keepFile(href).catch(() => {});
  doubt(page.querySelectorAll(".send"));
  // A copy says by itself how old it is. sw.js shows the one of a customer only when the network fails.
  try {
    if (url.startsWith("/customer/")) sayOffline(true, page);
    else sayTime(page);
  } catch {} // a page of a later version may have changed. It is kept all the same, or the phone would never get its script
  const copy = new Response("<!doctype html>" + page.documentElement.outerHTML, { headers: response.headers });
  await (await caches.open("pages")).put(url, copy); // with the server's headers: the same security policy
  if (url === location.pathname && "copy" in $("main").dataset) refresh(page);
}

async function keepFile(url) {
  const files = await caches.open("files");
  if (await files.match(url)) return;
  const answer = await fetch(url), whole = new Response(await answer.blob(), answer);
  if (!answer.ok) throw new Error("not one of our files");
  await navigator.locks.request("files", async () => (await files.match(url)) || files.put(url, whole));
}

// A piece keeps its height (style.css, --height) when what it holds becomes longer: smaller words, not one more line.
const tall = (piece) => piece.getBoundingClientRect().height; // to the fraction: a rounded one moves what is below
function fit(piece) {
  const height = parseFloat(piece.style.getPropertyValue("--height"));
  piece.style.removeProperty("--fit"); // what made it small may be gone
  for (let size = 1; !piece.open && tall(piece) > height + .01 && size > .5; size -= .05) piece.style.setProperty("--fit", size);
}

// New sums in the place of the old ones. In a list nothing moves and nothing goes away until the page is opened again:
// a finger may be on its way to a name. In the pages, data-key names a piece, and data-live what changes in it.
function refresh(page) {
  const pieces = (page) => new Map([...page.querySelectorAll(":is(main, footer) [data-key]")].map((piece) => [piece.dataset.key, piece]));
  const parts = (piece) => [piece, ...piece.querySelectorAll("[data-live]")].filter((part) => "live" in part.dataset);
  const here = pieces(document), fresh = pieces(page), list = $(".rows"), end = $(".rows :is(.nobody, .new)");
  const changed = [...here.values()].filter((piece) => !fresh.get(piece.dataset.key)?.isEqualNode(piece));
  for (const [piece, height] of changed.map((piece) => [piece, tall(piece.open ? place : piece)])) piece.style.setProperty("--height", `${height}px`);
  for (const [key, piece] of fresh) {
    const old = here.get(key);
    if (!old) {
      if (piece.matches(".rows > :not(.empty), [data-name]")) end ? end.before(piece) : list.append(piece); // a new one, after the others
      else if (piece.matches(".steps > *")) addStep(piece, here);
      continue;
    }
    old.classList.remove("gone", "removed"); // its cancellation was undone, or it was given back to this customer
    if (piece.isEqualNode(old)) continue; // nearly always, and there may be a thousand
    const news = parts(piece);
    parts(old).forEach((part, n) => {
      if (part.innerHTML !== news[n].innerHTML) part.replaceChildren(...news[n].childNodes);
      if (news[n].href) part.href = news[n].href;
    });
    if (!("name" in piece.dataset)) continue;
    const { name, sums, currency, owes } = piece.dataset;
    if (name !== old.dataset.name) old.plain = null;
    Object.assign(old.dataset, { name, ...(currency && { sums, currency, owes }) });
    if ("settled" in old.dataset && !("settled" in piece.dataset)) { // owed nothing, owes now
      delete old.dataset.settled;
      if (old.hidden) end.before(old);
    }
  }
  for (const [key, piece] of here) {
    if (fresh.has(key) || piece.matches(".gone, .removed")) continue;
    if ("name" in piece.dataset) { // no line left: owes nothing
      piece.querySelectorAll(".owes, .who small").forEach((part) => part.replaceChildren());
      delete piece.dataset.sums;
      delete piece.dataset.owes;
    } else if (piece.matches(".steps > a") && !stands(piece, fresh)) {
      piece.classList.add("removed");
      piece.removeAttribute("href");
      ($("div", piece) ?? piece).append($("template.removed").content.cloneNode(true)); // the words of a debt are beside its leaf
    } else if (!piece.closest(".month")) piece.classList.add("gone"); // a month stays above its customers
  }
  changed.forEach(fit);
  if (opened()?.dataset.key) {
    const owing = $(".owing");
    owing.style.setProperty("--height", `${tall(owing)}px`);
    tellDebt(opened());
    fit(owing);
  }
  Object.assign($("main").dataset, $("main", page).dataset);
  document.body.dataset.written = page.body.dataset.written;
  sayOffline(false);
  filter();
  mark();
  doubt([...document.querySelectorAll("[data-customer]")].filter((box) => !agrees(box)));
}

// On the page of a customer, one line of the book has one key in each card where it is: <card>/<line>, because a payment may
// pay several debts. A new card goes after the others, and a new step before what is left to pay.
function addStep(piece, here) {
  if (piece.ownerDocument === document) return; // it came with its card
  const fresh = piece.closest(".steps"), card = here.get($(".top", fresh).dataset.key)?.closest(".steps");
  if (!card) $(".rows").append(fresh);
  else if ($(".left", card)) $(".left", card).before(piece);
  else card.append(piece);
}
// A step that is not in its card any more: does its line still count in another one? Then its money has moved.
const stands = ({ dataset: { key } }, fresh) => [...fresh.keys()].some((one) => one.split("/").at(-1) === key.split("/").at(-1));

// ---------- The statement, sent to the customer on WhatsApp (send.html). Its text and its links are written by Django.

// It asks for money. So its links are there only when two things are true: the server was asked for its sums after the last
// change that this tab knows of, its own or one that another tab has told, and nothing of this customer waits. Otherwise they
// go away (style.css), and exchange() asks again. A page as the server wrote it shows them before any new question: start()
// takes them away when another tab has told a change since the page was asked for. Each change that a tab learns of is a
// doubt() of everything, which also makes the answers to earlier questions too old. Only offer() brings the links back.
let doubts = 0;
function doubt(boxes) {
  if (!boxes) doubts += 1;
  for (const box of boxes ?? document.querySelectorAll(".send")) box.dataset.old = "";
}
function offer(boxes, sure) {
  for (const box of boxes) {
    const has = (item) => isFor(item, box);
    box.toggleAttribute("data-unsent", unsent.some(has));
    box.toggleAttribute("data-old", !sure || saving || removals.some(has)); // `saving`: "Undo" is on its way, and the server may not count it yet
  }
}

// An entry was written, or has left the queue, or sendNow() sends a change, and again when it is done or when no answer came:
// the other tabs hear it, and one that is being loaded reads when: see start(). The fraction is there because the same value,
// written twice in one millisecond, is not heard.
const tellTabs = () => (localStorage.left = Date.now() + Math.random());
addEventListener("storage", ({ key }) => {
  if (key !== "left") return;
  doubt();
  showWaiting();
  if (sending) return; // at its end, it sees the doubt
  clearTimeout(timer);
  timer = setTimeout(exchange, SOON);
});

// The sums of this statement are those that the page shows for this customer. Only the server counts: both are its words.
function agrees({ dataset: { customer, sums } }) {
  const place = [...document.querySelectorAll("[data-name]")].find((one) => one.dataset.key === customer);
  return !place?.dataset.sums || place.dataset.sums === sums;
}

async function askStatement(box) {
  const { customer } = box.dataset;
  const { response, page, sure } = await askSignedIn(`/customer/${customer}/statement/`);
  const news = $(".send", page);
  if (!response.ok || !news) throw new Error("not a statement");
  if (box.dataset.customer !== customer) return; // somebody else was opened meanwhile, and has been asked for
  if (!sure() || !agrees(news)) return doubt([box]); // not of everything: the next answer may be on its way
  if (box.innerHTML !== news.innerHTML) box.replaceChildren(...news.childNodes); // the same one stays: a finger may be on it
  Object.assign(box.dataset, { who: news.dataset.who, sums: news.dataset.sums });
  offer([box], true);
}

// ---------- What waits, and what was refused

async function showWaiting() {
  const items = await waiting(), box = $("#waiting");
  if ([...unsent, ...removals].some(({ id }) => !items.some((item) => item.id === id))) doubt(); // sent by another tab, or removed
  unsent = items.filter((item) => !item.removed);
  removals = items.filter((item) => item.removed);
  mark();
  savedPage.follow(items);
  const state = JSON.stringify(items.map(({ id, noAnswer, reason }) => [id, noAnswer, reason]));
  if (!box || state === shown) return items; // the same rows stay: a finger may be on "Remove"
  shown = state;
  const latest = [...items].reverse(); // the last one first
  const refused = latest.filter((item) => item.html), others = latest.filter((item) => !item.html), last = others.find((item) => !item.removed);
  box.hidden = !items.length;
  $("ul", box).replaceChildren(...refused.map(row));
  $("details ul", box).replaceChildren(...others.map(row));
  $("b", box).textContent = others.filter((item) => !item.removed).length;
  $(".last", box).replaceChildren(...withSums(last ? last.typed.join(", ") : ""));
  $("details", box).open ||= others.length < 2; // several: their number and the last one, on a line that opens the list
  return items;
}

function row(item) {
  const row = $("#waiting template").content.firstElementChild.cloneNode(true), reason = $(".reason", row);
  const [open, remove] = row.querySelectorAll("button");
  row.className = item.asks ? "asked" : item.html ? "refused" : item.removed ? "removed" : "";
  for (const word of item.typed) $(".typed", row).appendChild(document.createElement("bdi")).append(...withSums(word));
  reason.replaceChildren(...withSums(item.html ? item.reason : item.noAnswer ? reason.dataset.noAnswer : reason.textContent));
  open.onclick = () => reopen(item);
  remove.onclick = () => mayRemove(remove, item) && drop(item);
  return row;
}
const mayRemove = ({ dataset }, item) => confirm(dataset.ask.replace("{entry}", () => item.typed.join(", "))); // a function: "$&" in a string is a command

// The row or the page of the customer of an entry that waits. By name when he was new: letter for letter first, as in forms.py.
function placeOf({ customer, name }) {
  const places = [...document.querySelectorAll("[data-name]")];
  if (customer) return places.find((one) => one.dataset.key === customer);
  return places.find((one) => one.dataset.name === name) ?? places.find((one) => folded(one) === plain(name ?? ""));
}

// Is this statement, as the server wrote it, for the customer of this entry? The page may have no row for him. By name when
// he was new in this phone: another one may have written him, with his debt. In doubt between two spellings, yes.
const isFor = ({ customer, name }, { dataset }) =>
  customer ? customer === dataset.customer : plain(name ?? "") === plain(dataset.who ?? "");

let unsentWords = new Map(); // by row: what an open customer says about what waits

// The sums of a customer do not count what waits: say it beside them, and the statement cannot leave before (style.css).
// No calculation.
function mark() {
  for (const spot of document.querySelectorAll("main [data-unsent]")) delete spot.dataset.unsent;
  document.querySelectorAll("main .tag").forEach((tag) => tag.remove());
  const words = new Map();
  for (const item of unsent) {
    const place = placeOf(item), { typed } = item;
    const entry = [typed.at(-1), ...typed.slice(1, -1)].join(", "); // Payment, $510
    if (place) words.set(place, [...(words.get(place) ?? []), entry]);
  }
  unsentWords = new Map();
  for (const [place, entries] of words) {
    unsentWords.set(place, $("footer").dataset.unsent.replace("{entry}", () => entries.join("; ")));
    for (const spot of place.querySelectorAll(".person, nav")) spot.dataset.unsent = "";
    if (place.matches("[name=account]")) $("summary", place).append($(".unsent").content.cloneNode(true));
  }
  for (const box of document.querySelectorAll(".send")) offer([box], !("old" in box.dataset)); // never more than before
  if ($(".person")) tellUnsent($(".person .waits"), $("main"));
  if (opened()) tellUnsent($(".debt .waits"), opened());
  for (const card of document.querySelectorAll(".receipt[data-name]")) tellUnsent($(".waits", card), card);
}

// Under the sums of a customer. When entries are sent, their lines keep their place: a finger may be on what is below.
function tellUnsent(line, account) {
  const words = unsentWords.get(account) ?? unsentWords.get($("main")); // placeOf() names the page before the payment over it
  line.style.minBlockSize = `${tall(line)}px`; // 0 when it is not there
  line.classList.toggle("gone", !words);
  if (!words) return;
  line.hidden = false;
  $("span", line).replaceChildren(...withSums(words));
}

// Goods come back in the currency of their sale: Django refuses the other one.
addEventListener("change", ({ target }) => {
  const currency = target.matches("select[name=sale]") && target.selectedOptions[0].dataset.currency;
  if (currency) $(`[name=currency][value=${currency}]`, target.form).checked = true;
});

// Django refused a form by sending it back with the reason and what was typed: show exactly that page.
function reopen(item) {
  show($("main", parse(item.html)));
  $("footer").hidden = true;
  reopened = item;
}

// The server may have the entry already, if only its answer was lost. So it is told, by an entry of its own.
const removalOf = (id) => `/line/${id}/cancel/`; // its address
async function discard({ id, html, customer, name, typed }) {
  if (html) return forget(id);
  await keep({ url: removalOf(id), fields: [], customer, name, typed, removed: true }, id);
  tellTabs();
}
async function drop(item) {
  await discard(item);
  doubt();
  await showWaiting();
  exchange();
}

// ---------- Choosing a customer

// Written in another way, still the same name. The server follows the same rule, in names.py: change both.
const plain = (text) => text
  .normalize("NFKD").replace(/[\p{M}\p{Z}\p{Cc}\p{Cf}\u0640]/gu, "") // accents, spaces, invisible marks, and what makes an Arabic word longer
  .replace(/ة/g, "ه").replace(/[ىی]/g, "ي").replace(/ک/g, "ك")
  .replace(/[٠-٩۰-۹]/g, (digit) => digit.charCodeAt() & 15)
  .toLowerCase();
const folded = (row) => (row.plain ??= plain(row.dataset.name)); // a thousand names: once each

// While somebody types in the search, or not: then what is in sight stays in sight.
function filter(typing = false) {
  const search = $("[data-search]"), fresh = $(".new");
  if (!search) return;
  const name = search.value.trim(), words = name.split(/\s+/).map(plain);
  let known = false; // somebody has exactly this name: a "new customer" would be written in that account
  for (const row of document.querySelectorAll("[data-name]")) {
    const hide = name ? !words.every((word) => folded(row).includes(word)) : "settled" in row.dataset;
    row.hidden = hide && (typing || row.hidden);
    known ||= folded(row) === words.join("");
  }
  $("bdi", fresh).textContent = name;
  fresh.hidden = known && !(fresh.open || fresh.matches("[aria-current]"));
}

addEventListener("input", (event) => {
  if (!("search" in event.target.dataset)) return;
  filter(true);
});

// The customer who is open: over the list of the first screen, or over his own page, where "Payment" opens him.
const opened = () => $("[name=account][open]");

// What is owed is on the row. The open customer has it again under the name: the name stays in sight while the rest
// scrolls, and there is no room for both.
function tellDebt(account) {
  const words = [$(".sums", account), $(".who small", account)].filter(Boolean).map((part) => part.cloneNode(true));
  words.forEach((part) => delete part.dataset.live); // refresh() corrects the row, and then comes here
  $(".owing").replaceChildren(...words);
}

// One payment form for everybody, and one statement. They go to the customer who is tapped, with what the server wrote
// on that row. The customer opens over the page (style.css). The statement is asked now: the first screen does not hold those
// of a thousand customers. The page of a customer has its own, outside of what opens.
function payFor(account) {
  const form = $(".payment"), box = $("main .send"), nav = $("nav", account), { key = "", currency, owes = "", name = $("[data-search]").value.trim() } = account.dataset;
  const { amount, customer, name: whose } = form.elements;
  // Closed with a sum that was typed, and opened again: the sum is still there. One typed for somebody else must not stay.
  if (!amount.value || customer.value !== key || (!key && whose.value !== name)) {
    form.reset();
    amount.style.removeProperty("--fit");
    $(`[name=currency][value=${currency}]`, form).checked = true;
  }
  customer.value = key;
  whose.value = form.dataset.typed = name;
  form.dataset.owes = owes;
  account.append(form);
  account.classList.remove("tight");
  header.disconnect();
  header.observe($("summary", account));
  $("[data-search]")?.blur(); // or the keyboard would stay open over him
  $("summary", account).focus({ preventScroll: true }); // the first line of what opens. Not every browser does it at a tap
  keyboard = $("summary", account).matches(":focus-visible");
  place.style.blockSize = `${tall(account)}px`;
  account.before(place);
  if (key) {
    $(".owing").removeAttribute("style");
    tellDebt(account);
    $(".debt .waits").hidden = true; // nothing waited, until tellUnsent() says something
    tellUnsent($(".debt .waits"), account);
    $("summary", account).after($(".debt"));
  }
  if (nav) {
    const share = $(".share");
    nav.prepend(share);
    share.open = false;
    box.dataset.customer = key;
    doubt([box]);
    // Not sure, no answer, or a network that is back: exchange() renews the sums too, or says that there is no network.
    askStatement(box).then(() => {
      if (box.dataset.customer === key && ("old" in box.dataset || !$("#offline").hidden)) exchange();
    }, exchange);
  }
}
// It holds the place of his row in the list, or of his button, while he is open: a shorter page would move at its end.
const place = Object.assign(document.createElement("div"), { className: "place" });

// His name stays above what scrolls, on one line or on five. Its height is told to the browser, which then stops each
// field that takes the focus under it, and not behind it.
const header = new ResizeObserver(([{ target }]) => {
  target.parentElement.style.scrollPaddingBlockStart = `${target.offsetHeight}px`;
  showField();
});
// Above the keyboard, the field in use goes first, then the name on one line, then the whole card of the sum, then "Save
// payment". After a tap, never before its end: the page would move under the finger. sale.js uses it too.
function showField() {
  const field = document.activeElement;
  if (!field.matches(":is(.payment, .sell, .sheet) :is(input:not([type=search]), select)")) return;
  const { form } = field, account = form.closest("[name=account]"), money = $(".money", form);
  if (account && $("summary", account).offsetHeight + form.offsetHeight > height()) account.classList.add("tight"); // until the keyboard closes
  for (const it of money?.contains(field) ? [$(".main", form), money, field] : [field.closest(".field"), field]) it.scrollIntoView({ block: "nearest" });
}
addEventListener("click", showField);

// A long sum gets smaller while it is typed: the part that a field shows of it would read as another sum.
function fitSum(field) {
  for (let size = 1; size > .3; size -= .05) {
    field.style.setProperty("--fit", size);
    if (field.scrollWidth <= field.clientWidth) break;
  }
}
// All the sums of the form: another currency makes the sign longer, and the field shorter.
// Not at "change": it also comes when the customer closes, and a field that is not shown has no width to fit.
addEventListener("input", ({ target }) => target.matches(":is(.payment, .sell, .sheet) input:not([type=search])")
  && target.form.querySelectorAll("[inputmode]").forEach(fitSum));
// Also when the form opens, when it comes back with what was typed, and when the phone is turned.
const widths = new ResizeObserver((fields) => fields.forEach(({ target }) => fitSum(target)));
function watchSums() {
  document.querySelectorAll(":is(.payment, .sell, .sheet) [inputmode]").forEach((field) => widths.observe(field));
}

watchSums();

// "Back" of the phone closes him too, on the first screen and on his page: while he is open, the history has one more entry,
// which says who he is. Every way to close goes back over this entry, and "popstate" does the rest: an entry left behind
// would take a "Back" that does nothing. It is added in the handler of a tap or a key, because browsers skip an entry that
// nobody asked for.
const entry = () => history.state?.open !== undefined;
let going = null; // while history.back() is on its way: what goTo() was asked for, or "" for the page behind him
let keyboard = false; // he was opened with a keyboard

function closeHim() {
  entry() ? goBack() : shut();
}
function goBack() {
  if (going === null) history.back(); // twice would leave the app
  going ??= "";
}

// Another page in the place of this one, and of the entry of an open customer: its address, or the function that writes it.
function goTo(next) {
  if (!entry()) return replace(next);
  if (keyboard) sessionStorage.row = history.state.open;
  closeHim();
  going = next;
}
function replace(next) {
  keepTap();
  if (typeof next === "function") next();
  else location.replace(next);
}
// The page of an entry. "Back" shows the first screen or the page of the customer again, so it comes over them, in the place
// of the entry of an open customer. Every other page was only a form, or the entry before it was undone: it comes in its
// place, and "Back" never shows it.
// `next` puts the page in the place of the last entry of the history. The entry is added here and not by location.assign(),
// which adds none while this page is still loading: "Done" would then leave the app.
const isStart = () => location.pathname === "/" || /^\/customer\/[^/]+\/$/.test(location.pathname);
function goOn(next) {
  if (going !== null) return void (going = () => goOn(next)); // he is being closed
  const list = location.pathname === "/", over = !entry() && isStart();
  if (entry() && keyboard) sessionStorage.row = history.state.open;
  delete sessionStorage.first;
  if (list || history.state?.first) sessionStorage.first = ""; // for "Done": see saved.js
  if (over) history.pushState(null, "");
  keepTap();
  next();
}
// What comes is under the same finger, so the tap that asked for it goes with it.
function keepTap() {
  if (toggled) sessionStorage.tap = JSON.stringify(toggled);
}
function takeTap() {
  if ("tap" in sessionStorage) toggled = { ...JSON.parse(sessionStorage.tap), at: performance.now() };
  delete sessionStorage.tap;
}

addEventListener("popstate", () => {
  const next = going;
  going = null;
  if (next) replace(next);
  // A form has taken the place of the page: see show(). Or the page of an entry comes from the list: see arrive().
  else if (savedPage.isOpen() || !$("[name=account]")) location.replace(location.pathname);
  else if (entry()) restore(); // "Forward"
  else shut();
});

// The page is as it was, and the focus is on his row or his button, which stays there whatever has happened to him meanwhile.
function shut() {
  const account = opened();
  if (!account) return;
  account.open = false;
  account.style.inset = "";
  fit(account);
  filter(); // somebody may have the name of a new customer by now: then the row is theirs
  focusOn(account.hidden ? placeOf({ name: $(".payment").elements.name.value }) : account, { preventScroll: true });
}

// The search, when no row is there to take the focus.
function focusOn(row, options) {
  (!row || row.hidden ? $("[data-search]") : $("summary", row)).focus(options);
}

// The page is loaded again, or "Forward": the entry says who was open, and what was in the search.
function restore() {
  const { open, search } = history.state;
  if (search !== undefined) $("[data-search]").value = search;
  filter(true);
  const account = [...document.querySelectorAll("[name=account]")].find(({ dataset: { key = "" } }) => key === open); // "": a new customer
  if (!account || (!open && account.hidden)) return closeHim(); // he has no row any more, or somebody has his name now
  account.hidden = false;
  payFor(account);
  account.open = true;
}

// After a payment with a keyboard, the list is a new page.
function backToRow() {
  const row = placeOf({ customer: sessionStorage.row });
  delete sessionStorage.row;
  focusOn(row);
}

addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.isComposing) return;
  const menu = $(".menu[open]");
  if (menu) {
    menu.open = false;
    $("summary", menu).focus();
  } else if (opened()) closeHim();
});

// What opens stands under the finger, and the list too when it is back, or the page that comes after "Save". So the second of
// two quick taps at one place does nothing, but in a field, where it only starts to type. A tap elsewhere, or after something
// was typed, always counts. So does the click that a key or the script makes: it has no place and no `detail`.
const CHOICE = ".sell :is(a.row, .new, .another)";
let toggled; // the tap that has just opened or closed a customer, chosen one for a sale, sent a form or left the page after saving
let stopped; // a second tap has begun on a key
const isSecond = ({ clientX: x, clientY: y, timeStamp: at }) => // half a second, and a finger
  toggled && at - toggled.at < 500 && Math.hypot(x - toggled.x, y - toggled.y) < 48;
addEventListener("click", (event) => {
  const { clientX: x, clientY: y, timeStamp: at, target, detail: finger } = event, second = stopped || (finger && isSecond(event));
  stopped = false;
  toggled = finger && (second || target.closest(`[name=account] > summary, .above, form button:not([type=button]), footer > :is(a, button), ${CHOICE}`)) && { x, y, at };
  if (!second || target.matches("[inputmode]")) return;
  event.preventDefault();
  event.stopImmediatePropagation();
}, true);
// A key of the keypad does not wait for the click. When the finger comes down in time and leaves late, its click does nothing too.
addEventListener("pointerdown", (event) => {
  stopped = isSecond(event) && event.target.closest(".keypad");
  if (stopped) event.stopImmediatePropagation();
}, true);
for (const type of ["input", "keydown"]) addEventListener(type, () => (toggled = stopped = null));

addEventListener("click", (event) => {
  const account = event.target.closest("[data-currency] > summary")?.parentElement;
  if (account?.open) {
    event.preventDefault(); // "popstate" closes him
    closeHim();
  } else if (account) {
    history.pushState({ open: account.dataset.key ?? "", search: $("[data-search]")?.value }, "");
    payFor(account);
  }
  const choice = event.target.closest(CHOICE);
  if (!choice) return;
  event.preventDefault(); // the link stays for a page without the script: here the page stays
  const { dataset, elements: { name, customer, amount } } = choice.closest("form");
  if (!choice.matches(".another")) {
    choose(choice);
    return amount.focus(); // straight to the sum, keyboard open: one tap less. In this handler, or a phone may not open it
  }
  $("[aria-current]")?.removeAttribute("aria-current"); // everybody is back, and what was typed stays
  delete dataset.chosen;
  customer.value = "";
  delete customer.dataset.typed;
  scrollTo(0, 0);
  if (choice.matches(":focus-visible")) name.focus();
  else document.activeElement.blur(); // a finger: no keyboard over the list
});

// The second step of a sale or an old debt. A new customer has no key: the name in the search is the choice.
function choose(row) {
  const { dataset, elements: { name, customer } } = row.closest("form");
  $("[aria-current]")?.removeAttribute("aria-current");
  row.setAttribute("aria-current", "true");
  dataset.chosen = "";
  customer.value = row.dataset.key ?? "";
  if (customer.value) {
    customer.dataset.typed = row.dataset.name;
    name.value = ""; // and everybody is back in the list, for "Other customer"
    filter(true); // without an "input" event: after one, the second of two quick taps would count
  }
  scrollTo(0, 0); // the name was maybe far down the list
}

// A held Enter repeats: it would choose, then save, what nobody confirmed, or open and close a customer again and again.
// Space waits for the release, so it is safe.
addEventListener("keydown", (event) => event.repeat && event.key === "Enter" && event.target.closest(".sell, .rows, [name=account]") && event.preventDefault());
// A link that acts as a button answers Space too, as a button does: on the release of the key.
addEventListener("keydown", (event) => event.key === " " && event.target.matches("a[role=button]") && event.preventDefault());
addEventListener("keyup", (event) => event.key === " " && event.target.matches("a[role=button]") && event.target.click());

// The bottom bar goes away while somebody types (style.css). It comes back when the field is left, but some phones
// close the keyboard and stay in the field: so leave it for them, and also at a tap on an empty place.
const height = () => visualViewport.height * visualViewport.scale; // zooming in or out changes nothing
let least = visualViewport && height();
// The keyboard lies over the page, and a phone may push the page up to show the field: then the open customer has the part
// that is left, with the name at its top and "Save payment" at its end. Not for two fingers that zoom.
function fitScreen() {
  const { scale, offsetTop, height } = visualViewport, account = opened();
  if (account && scale === 1) account.style.inset = `${offsetTop}px 0 ${document.documentElement.clientHeight - offsetTop - height}px`;
}
visualViewport?.addEventListener("scroll", fitScreen);
visualViewport?.addEventListener("resize", () => {
  fitScreen();
  if (height() < least) showField(); // a keyboard that opens
  least = Math.min(least, height());
  if (height() - least < 120) return; // an address bar that folds, not a keyboard that closes
  least = height();
  if (document.activeElement.matches("input, select")) document.activeElement.blur(); // and not a row that has just got the focus
  $("[name=account].tight")?.classList.remove("tight");
});
addEventListener("pointerup", ({ target }) => target.closest("a, button, summary, label, input, select, .keypad") || document.activeElement.blur());

// ---------- When to work

// What is said at the bottom lies over the page (style.css), which grows by its height to end above it, and never shrinks.
function watchNews() {
  let room = 0;
  new ResizeObserver(([{ target }]) => {
    if (target.offsetHeight <= room) return;
    room = target.offsetHeight;
    $("footer").style.marginBlockStart = `${room}px`; // no variable on a parent of the list: each row would be styled again
  }).observe($(".news"));
}
watchNews();

function start() {
  saving = false;
  dropTokens(document);
  sayTime(); // a copy may be of another day
  if (localStorage.left > performance.timeOrigin) doubt(); // something changed while this page was on its way
  if ($("[type=password]")) caches.delete("pages"); // signed out
  showWaiting().then(() => {
    if ($(".said")) showLast(); // the page came with something to say in it
    exchange();
  });
}
if ($("[data-search]")?.value) filter(true); // on a slow network, a name may be typed before this script comes
if ($("[name=account]") && entry()) restore();
else if ($(".rows [name=account]") && "row" in sessionStorage) backToRow();
// The copy of a sale has no customer: without network, the one of the address is chosen here. Not in the list: ask who.
const asked = new URLSearchParams(location.search).get("customer");
const theirs = asked && $(".sell:not([data-chosen])") && placeOf({ customer: asked });
if (theirs) choose(theirs);
takeTap();
if (location.search === "?done") history.replaceState(history.state, "", location.pathname); // the message was said: "Back" may take the copy
start(); // at once: on a network that hangs, an iPhone tells "pageshow" only after the end of loading
addEventListener("pageshow", ({ persisted }) => {
  if (!persisted) return; // else it comes back as it was left
  if (saving || reopened) return location.reload(); // with a form that was sent, or that belongs to another page: not twice
  going = null;
  doubt();
  start();
});
addEventListener("online", exchange);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  sayTime(); // it may be another day
  doubt();
  exchange();
});
navigator.serviceWorker?.register("/sw.js").catch(() => {}); // without network, the one already there goes on
