// The page after saving, /saved/<id>/. The phone has one copy for all these addresses (in_phone.html), with no entry in it.
// This file shows what is true of the entry of the address: what the phone still holds, or what the server says of it.
// queue.js keeps and sends the entries, and tells this file what happens to them. It comes after, and gives $, say, mark...

const savedPage = (() => {
  const COMMON = "/saved/";
  const addressOf = (id) => `${COMMON}${id}/`;
  const id = () => (location.pathname.startsWith(COMMON) ? location.pathname.slice(COMMON.length, -1) : "");
  const states = Object.fromEntries([...document.querySelectorAll("template[data-state]")].map(({ dataset, content }) => [dataset.state, content]));
  let state = document.querySelector("main .receipt[data-name]") ? "written" : ""; // or one of the templates, or "left"
  let last = document.querySelector("main")?.outerHTML; // what the server wrote in <main>, or "" when the phone wrote there

  // The way to the page of a new entry. Its copy is written at its own address too: a sw.js of an earlier version knows
  // no other. No copy yet: the first screen, whose rows say what waits.
  async function pathTo(id) {
    try {
      const pages = await caches.open("pages"), copy = await pages.match(COMMON);
      if (!copy) return "/";
      await pages.put(addressOf(id), copy);
      return addressOf(id);
    } catch {
      return "/"; // no room left
    }
  }
  const dropCopy = async () => (await caches.open("pages")).delete(location.pathname);
  if (id()) dropCopy().catch(() => {});

  // Another content. Its title is heard once: it takes the focus of what goes away, or else the line that is there for it says it.
  function change(write) {
    const before = $("main h1")?.textContent, focused = document.activeElement;
    write();
    const title = $("main h1"), fresh = title.textContent !== before;
    if (fresh) {
      document.title = title.textContent;
      scrollTo(0, 0);
    }
    if (!before || (focused !== document.body && document.activeElement === document.body)) focusTitle();
    else if (fresh) $("footer > [role=status]").textContent = title.textContent;
  }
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
    });
    state = name;
    last = "";
  }

  // What was typed. Only the server reads a sum, and counts.
  function fill(content, { url, name, typed, fields }) {
    const { day, amount, currency } = Object.fromEntries(fields), kind = url.match(/(\w+)\/$/)[1], title = $("h1", content);
    const date = new Date(`${day}T12:00`), { lang } = document.documentElement, thisYear = date.getFullYear() === new Date().getFullYear();
    title.textContent = title.dataset[kind];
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
    more.textContent = kind === "sell" ? typed.slice(1).filter((word) => word !== text).join(", ") : ""; // On credit. The other titles say it all
    more.hidden = !more.textContent;
  }

  // What the queue holds has changed. Once the server has said what it knows, this page follows the server.
  function follow(items) {
    if (!id() || state === "written") return;
    const item = items.find((one) => one.id === id());
    if (item?.html) return goTo("/"); // refused, or a question: its row is there
    const now = item ? "waiting" : items.some((one) => isRemoval(one, id())) ? "removed" : "";
    if (now && now !== state) put(now, item);
    else if (!now && state === "waiting") state = "left"; // from another tab. What is there stays until renew() or noNetwork()
    if (state === "waiting") $("main .waits span").textContent = item.noAnswer ? $("main .receipt").dataset.noAnswer : $(".waits span", states.waiting).textContent;
  }
  const isRemoval = ({ url }, id) => url.endsWith(`/line/${id}/cancel/`);

  // The page of the server, in the place of what is there. "Done" is the same button: a finger may be on its way.
  function show(page) {
    if (state !== "written") doubt(); // as in say(): what was offered before does not count this entry
    say(page);
    dropTokens(page);
    const main = $("main", page), html = main.outerHTML;
    document.body.dataset.written = page.body.dataset.written;
    unsent = unsent.filter((item) => item.id !== id()); // it is written now
    if (html !== last) {
      change(() => {
        $("main").replaceWith(main);
        changeUndo($("footer > form", page));
      });
      last = html;
      mark();
    }
    state = "written";
    sayOffline(false);
    for (const box of document.querySelectorAll("main .send")) {
      if (removing(box)) box.dataset.old = "";
      else delete box.dataset.old;
    }
  }
  function changeUndo(fresh) {
    const old = $("footer > :is(form, .gone)"), button = old && $("button", old);
    if (fresh) old ? old.replaceWith(fresh) : $("footer > a").before(fresh);
    else if (button) {
      button.classList.add("gone"); // its place stays, for "Done"
      old.replaceWith(button);
    }
  }

  // The sums and the statement of the page come together: another phone may write for this customer.
  async function renew() {
    if (!id() || (await waiting()).some((item) => item.id === id() || isRemoval(item, id()))) return;
    const doubts = () => [...document.querySelectorAll("main .send")].map((box) => box.doubts).join(), before = doubts();
    const { response, page } = await askSignedIn(location.pathname);
    if (!(response.ok || response.status === 404) || !page.body.dataset.written) throw new Error("not one of our pages");
    if (saving) return; // "Undo" is on its way, and this answer may be older
    const doubted = doubts() !== before;
    show(page);
    if (doubted) doubt();
  }

  // This browser keeps nothing: the page of the entry comes with the answer, and there is no second request that could fail.
  function arrive(id, page) {
    goTo(() => {
      history.replaceState(null, "", addressOf(id));
      dropTokens(page);
      last = $("main", page).outerHTML;
      state = "written";
      document.title = page.title;
      document.body.replaceWith(page.body);
      scrollTo(0, 0);
      focusTitle();
      watchNews();
      takeTap();
      start();
    });
  }

  // The copy of the first screen, in the place of this page: a link would add one more to the history.
  addEventListener("click", (event) => {
    if (!id() || !event.target.closest("footer > a")) return;
    event.preventDefault();
    goTo("/");
  });

  const noNetwork = () => id() && (state === "left" || !$("main h1")) && put("missing");
  return { isOf: (item) => item.id === id(), pathTo, follow, show, renew, arrive, noNetwork };
})();
