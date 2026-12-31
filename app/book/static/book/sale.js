// What is typed above the total of a sale is saved with it. While a part of it is out of sight, one line right above the total
// says what it holds, or its name if it holds nothing. A tap on this line goes to that part (sell.html).
// It needs nothing from queue.js but `$`, `sumOf`, `withSums` and `showField`, and tells it nothing.

function hiddenParts(form) {
  const { offsetTop = 0, height = innerHeight } = visualViewport ?? {};
  const top = Math.max(offsetTop, $(".customers", form).getBoundingClientRect().bottom); // the name may stay above them
  const bottom = Math.min(offsetTop + height, $(".till", form).getBoundingClientRect().top);
  return [...form.querySelectorAll(".rest > .fields > :is(.field, details)")].filter((part) => {
    const box = part.getBoundingClientRect();
    return box.top < top - 1 || box.bottom > bottom + 1 || (part.matches("details:not([open])") && [...part.querySelectorAll("input")].some(({ value }) => value.trim()));
  });
}

function sign() {
  const line = $(".sell[data-chosen] .above");
  if (!line) return;
  const form = line.closest("form"), currency = form.elements.currency.value;
  const typed = [...form.querySelectorAll(".rest > .fields input:not([type=hidden])")].filter(({ value }) => value.trim()).map(({ name, type, value }) => {
    const text = type === "date" ? new Date(`${value}T12:00`).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })
      : ["paid", "pack_price"].includes(name) ? sumOf(value.trim(), currency) : value.trim().replace(/^(.{20}).{2,}/u, "$1\u2026"); // a long model
    return name === "packs" && text === "1" ? line.dataset.one : line.dataset[name].replace("{}", () => `\u2068${text}\u2069`); // Arabic and Latin side by side
  });
  line.dataset.words ??= line.textContent;
  const words = typed.join(", ") || line.dataset.words;
  if (line.textContent !== words) { // else a tap on a sum would lose it, and do nothing
    line.replaceChildren(document.createElement("span"));
    line.firstChild.append(...withSums(words));
  }
  form.style.setProperty("--line", `${line.offsetHeight}px`);
  line.classList.toggle("gone", !hiddenParts(form).length);
}

addEventListener("click", (event) => {
  const line = event.target.closest(".above");
  if (!line) return;
  event.preventDefault(); // another address would be a "popstate"
  const form = line.closest("form"), part = hiddenParts(form)[0] ?? $(".rest .field", form);
  if (part.matches("details")) part.open = true;
  $("input", part).focus();
  showField();
});

for (const type of ["input", "scroll", "resize", "focusin"]) addEventListener(type, sign, { passive: true });
for (const type of ["scroll", "resize"]) visualViewport?.addEventListener(type, sign);
const places = new ResizeObserver(sign);
const watch = () => document.querySelectorAll(".rest > *").forEach((part) => places.observe(part));
watch();
new MutationObserver(watch).observe(document.body, { childList: true }); // another <main>: see show() in queue.js
