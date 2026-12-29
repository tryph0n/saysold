// Day or night. The page follows the system until the reader chooses with the button of the header.
// This file goes through Jinja: do not write two braces in a row, or a brace followed by % or #.
(() => {
  const KEY = "saysold-theme"; // the address github.io/ is shared with other pages: the name says whose it is
  const root = document.documentElement;
  const systemIsDark = matchMedia("(prefers-color-scheme: dark)");
  const system = () => (systemIsDark.matches ? "dark" : "light");
  let chosen = null;

  // A browser can refuse the storage: the choice then lasts until the page is left.
  const read = () => { try { return localStorage.getItem(KEY); } catch { return chosen; } };
  const keep = () => {
    try { chosen ? localStorage.setItem(KEY, chosen) : localStorage.removeItem(KEY); } catch { /* see above */ }
  };
  const mark = (element) => {
    if (chosen) element.dataset.theme = chosen;
    else delete element.dataset.theme;
  };
  /** The app screens are pages of their own: each one gets the choice too, at the latest when it has loaded. */
  const markScreen = (frame) => {
    const screen = frame.contentDocument?.documentElement; // null while the screen loads
    if (screen) mark(screen);
  };

  function show() {
    mark(root);
    document.querySelectorAll("iframe").forEach(markScreen);
    document.querySelectorAll('meta[name="theme-color"]').forEach((meta) => {
      meta.media = chosen ? (meta.dataset.theme === chosen ? "all" : "not all") : `(prefers-color-scheme: ${meta.dataset.theme})`;
    });
    document.getElementById("theme")?.setAttribute("aria-pressed", String((chosen ?? system()) === "dark"));
  }
  function load() {
    const kept = read();
    chosen = kept === "light" || kept === "dark" ? kept : null;
    show();
  }

  load(); // in the head, before the first paint
  document.addEventListener("DOMContentLoaded", () => {
    show();
    document.getElementById("theme").addEventListener("click", () => {
      const next = (chosen ?? system()) === "dark" ? "light" : "dark";
      chosen = next === system() ? null : next; // back to the theme of the system: follow it again
      keep();
      show();
    });
  });
  document.addEventListener("load", (event) => { if (event.target.tagName === "IFRAME") markScreen(event.target); }, true);
  window.addEventListener("pageshow", (event) => { if (event.persisted) load(); }); // "Back" after a choice on the other page
  systemIsDark.addEventListener("change", show);
})();
