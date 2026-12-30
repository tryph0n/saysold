// The page after saving, /saved/<id>/. The phone has one copy for all these addresses (in_phone.html), with no entry in it.
// This file shows what is true of the entry of the address: what the phone still holds, or what the server says of it.
// queue.js keeps and sends the entries, and tells this file what happens to them. It comes after, and gives $, say, mark...

const savedPage = (() => {
  const COMMON = "/saved/";
  const addressOf = (id) => `${COMMON}${id}/`;
  const id = () => (location.pathname.startsWith(COMMON) ? location.pathname.slice(COMMON.length, -1) : "");
  const states = Object.fromEntries([...document.querySelectorAll("template[data-state]")].map(({ dataset, content }) => [dataset.state, content]));
  let state = document.querySelector("main .receipt[data-name]") ? "written" : ""; // or one of the templates, "left", or "held"
  // "held": no answer takes the place of what is there, a form that is open or a refusal. Nor of the words beside "Undo" when
  // no answer came: this "Undo" may have changed the entry, and the second tap must find it, and not another button.
  const isHeld = () => state === "held" || Boolean(id() && $("footer > form[data-sent]")); // not the one of the bar, about another entry
  let mine; // the entry as the queue last had it: another tab may send it before "Undo" is tapped
  let last = document.querySelector("main")?.outerHTML; // what the server wrote in <main>, or "" when the phone wrote there

  // The way to the page of a new entry. Its copy is written at its own address too: a sw.js of an earlier version knows
  // no other. No copy yet: "", for the first screen, whose rows say what waits.
  async function pathTo(id) {
    try {
      const pages = await caches.open("pages"), copy = await pages.match(COMMON);
      if (!copy) return "";
      await pages.put(addressOf(id), copy);
      return addressOf(id);
    } catch {
      return ""; // no room left
    }
  }
  const dropCopy = async () => (await caches.open("pages")).delete(location.pathname);
  if (id()) dropCopy().catch(() => {});

  // Right over the first screen: then "Done" goes back to it, or the history would have it twice.
  function noteFirst() {
    if (id() && "first" in sessionStorage) history.replaceState({ first: true }, "");
    delete sessionStorage.first;
  }
  noteFirst();
  function toFirst() {
    if (!history.state?.first) return goTo("/");
    keepTap();
    goBack();
  }

  // Another content. Its title is heard once: it takes the focus of what goes away, or else the line that is there for it
  // says it. This line says a question too, or what is wrong.
  function change(write) {
    const before = $("main h1")?.textContent, focused = document.activeElement;
    write();
    const title = $("main h1"), fresh = title.textContent !== before, moved = !before || (focused !== document.body && !inSight(focused));
    if (fresh) {
      document.title = title.textContent;
      scrollTo(0, 0);
    }
    if (moved) focusTitle();
    const words = [fresh && !moved && title.textContent, $("main .problem p")?.textContent].filter(Boolean).join(" ");
    if (words) $("footer > [role=status]").textContent = words;
  }
  const inSight = (piece) => piece.getClientRects().length && getComputedStyle(piece).visibility === "visible";
  function focusTitle() {
    const title = $("main h1");
    title.tabIndex = -1;
    title.focus({ preventScroll: true });
  }

  function put(name, item) {
    if (!states[name]) return; // the server has just written this page, with the entry in it
    const content = states[name].cloneNode(true);
    if (item) fill(content, item);
    change(() => {
      $("main").replaceChildren(content);
      $("main").dataset.phone = "";
      setButtons(name);
    });
    state = name;
    last = "";
  }

  // "Undo" is there while the entry waits. "Remove" and "Correct it" take the two places while a person has to decide.
  function setButtons(name) {
    for (const button of document.querySelectorAll("footer > :is(a, button)")) {
      button.hidden = (name === "refused") !== ["remove", "correct"].includes(button.dataset.do);
    }
    $("footer > [data-do=undo]")?.classList.toggle("gone", name !== "waiting");
  }

  // What was typed. Only the server reads a sum, and counts.
  function fill(content, { url, name, typed, fields, reason, asks }) {
    const { day, amount, currency } = Object.fromEntries(fields), kind = url.match(/(\w+)\/$/)[1], title = $("h1", content), said = title.dataset[kind], problem = $(".problem", content);
    const date = new Date(`${day}T12:00`), { lang } = document.documentElement, thisYear = date.getFullYear() === new Date().getFullYear();
    if (said) title.textContent = said;
    if (problem) {
      problem.classList.toggle("question", Boolean(asks));
      $("p", problem).textContent = reason;
    }
    $(".leaf b", content).textContent = date.getDate();
    $(".leaf small", content).textContent = date.toLocaleDateString(lang, { month: "short" });
    $("header p", content).className = thisYear ? "unseen" : "note"; // as in saved.html
    $("header p", content).textContent = [date.getDate(), date.toLocaleDateString(lang, { month: "long" }), !thisYear && date.getFullYear()].filter(Boolean).join(" "); // as show_long_day in amounts.py
    $("h2 bdi", content).textContent = name || typed[0];
    const sum = $(".sum", content), more = $(".more", content), text = amount.trim() && sumOf(amount.trim(), currency);
    sum.textContent = text.split("\u00a0").at(-1);
    sum.hidden = !text; // packs alone
    sum.classList.toggle("long", sum.textContent.length > "999,999,999".length);
    if (text.includes("\u00a0")) sum.prepend(Object.assign(document.createElement("small"), { textContent: `${currency}\u00a0` }));
    more.textContent = kind === "sell" || !said ? typed.slice(1).filter((word) => word !== text).join(", ") : ""; // On credit. The other titles say it all
    more.hidden = !more.textContent;
  }

  // What the queue holds has changed. Once the server has said what it knows, this page follows the server.
  function follow(items) {
    if (!id() || saving || state === "written" || isHeld()) return;
    const item = items.find((one) => one.id === id());
    if (item) mine = item;
    const now = item?.html ? "refused" : item ? "waiting" : items.some((one) => isRemoval(one, id())) ? "removed" : "";
    if (now && now !== state) put(now, item);
    else if (!now && ["waiting", "refused"].includes(state)) { // from another tab. What is there stays until renew() or noNetwork()
      if (state === "refused") setButtons("left");
      state = "left";
    }
    if (state === "waiting") $("main .waits span").textContent = item.noAnswer ? $("main .receipt").dataset.noAnswer : $(".waits span", states.waiting).textContent;
  }
  const isRemoval = ({ url }, id) => url === removalOf(id);

  // The page of the server, in the place of what is there. "Done" is the same button: a finger may be on its way.
  function show(page, sure) {
    if (saving || isHeld()) return; // "Undo" is on its way, and this answer may be older
    say(page, sure);
    dropTokens(page);
    const main = $("main", page), html = main.outerHTML;
    document.body.dataset.written = page.body.dataset.written;
    if (html !== last) {
      change(() => {
        $("main").replaceWith(main);
        setButtons("written");
        changeUndo($("footer > form", page));
      });
      last = html;
      mark();
    }
    state = "written";
    sayOffline(false);
    offer(document.querySelectorAll("main .send"), sure);
  }
  function changeUndo(fresh) {
    const old = $("footer > :is(form, .gone, [data-do=undo])"), button = old && $("button", old);
    if (fresh) old ? old.replaceWith(fresh) : $("footer > a").before(fresh);
    else if (button) {
      button.classList.add("gone"); // its place stays, for "Done"
      old.replaceWith(button);
    }
  }

  // The sums and the statement of the page come together: another phone may write for this customer.
  async function renew() {
    const { body } = document;
    if (!id() || isHeld() || (await waiting()).some((item) => item.id === id() || isRemoval(item, id()))) return;
    const { response, page, sure } = await askSignedIn(location.pathname);
    if (body !== document.body) return; // arrive() has put another page here meanwhile, with an address of its own
    if (!(response.ok || response.status === 404) || !page.body.dataset.written) throw new Error("not one of our pages");
    show(page, sure());
  }

  // After a correction or "Undo", or in a browser that keeps nothing: the page of the entry comes with the answer, and there
  // is no second request that could fail. When somebody else was first, nothing was written: the page says so, at the address
  // of their change.
  function arrive(page, sure, refused) {
    goOn(() => {
      const current = sure();
      history.replaceState(null, "", page.body.dataset.address);
      noteFirst();
      dropTokens(page);
      last = $("main", page).outerHTML;
      state = refused ? "held" : "written";
      document.title = page.title;
      document.body.replaceWith(page.body);
      scrollTo(0, 0);
      focusTitle();
      watchNews();
      takeTap();
      start();
      offer(document.querySelectorAll("main .send"), current); // start() takes every statement away after a change, this one too
    });
  }

  // A link would add one more page to the history.
  addEventListener("click", (event) => {
    const button = id() && event.target.closest("footer > :is(a, [data-do])");
    if (!button) return;
    event.preventDefault();
    if (button.dataset.do) act(button);
    else toFirst();
  });

  async function act(button) {
    const items = await waiting(), item = items.find((one) => one.id === id()); // as it is now: another tab has the same buttons
    if (saving) return;
    if (button.dataset.do === "undo") {
      if (items.some((one) => isRemoval(one, id()))) return toFirst();
      return remove(item ?? mine); // the server may have it: it is told, from the first screen
    }
    if (!item) return follow(items);
    if (button.dataset.do === "correct") {
      state = "held";
      reopen(item);
      document.querySelectorAll("main .problem").forEach((problem) => problem.removeAttribute("role")); // it was heard here already
      return focusTitle();
    }
    if (mayRemove(button, item)) remove(item);
  }
  async function remove(item) {
    saving = true;
    try {
      await discard(item);
    } catch { // the phone could not write it: the entry is still there, as the page says, and the button can be tapped again
      saving = false;
      return;
    }
    toFirst();
  }

  const noNetwork = () => id() && !isHeld() && (state === "left" || !$("main h1")) && put("missing");
  return { isOpen: () => Boolean(id()), isOf: (item) => item.id === id(), pathTo, follow, show, renew, arrive, noNetwork, isHeld };
})();
