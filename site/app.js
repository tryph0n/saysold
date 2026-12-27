// ---------------------------------------------------------------- helpers

/** Build an element: el("p", {class: "said"}, "text", child). Text is never read as HTML. */
function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node[name] = value;
    else if (value !== null && value !== false) node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.filter((child) => child !== null));
  return node;
}

const fill = (text, values) => text.replace(/\{(\w+)\}/g, (all, key) => values[key] ?? all);

// Invisible marks around an amount: it keeps its own direction inside a right-to-left sentence.
const isolate = (text) => `\u2068${text}\u2069`;

// ---------------------------------------------------------------- the phone

const phone = document.getElementById("phone");

/** An invented notebook. Oldest debt first; each debt is a list of unpaid sales: [date, amount]. */
const state = {
  debts: [
    { id: "hadi", sales: [["date_hadi", 310], ["date_hadi_2", 200]] },
    { id: "rana", sales: [["date_rana", 280]] },
    { id: "samir", sales: [["date_samir", 8400000]], currency: "lbp" },
    { id: "karim", sales: [["date_karim", 420]] },
  ],
  panel: "reminder", // what is open under the list: "customer", "reminder" or "recorded"
  selling: false, // is the form of a new sale open
  customer: "hadi",
  sale: "180", // the amount typed in the form
  payment: "100", // the amount typed under a customer
  error: "",
  changed: null, // the line that has just changed, with its amount before: { id, before }
  previous: null, // the debts before the last entry, for Undo
};

const say = (key) => PHONE[key];
const owed = (debt) => debt.sales.reduce((sum, [, amount]) => sum + amount, 0);
const debtOf = (id) => state.debts.find((debt) => debt.id === id);
const money = (amount, currency = "usd") => isolate(fill(say(currency), { n: amount.toLocaleString("en-US") }));

/** Change the screen: go({ selling: true }). What is not named is closed. */
function go(change) {
  Object.assign(state, { panel: null, selling: false, error: "", changed: null }, change);
  draw();
}

/** Write one entry in the notebook. "write" changes the debt of the customer. */
function record(typed, max, currency, write) {
  const amount = readNumber(typed);
  if (!(amount >= 1 && amount <= max)) { // also refuses an empty box and letters
    state.error = fill(say("wrong_amount"), { max: money(max, currency) });
    draw();
    return;
  }
  const debt = debtOf(state.customer);
  state.previous = structuredClone(state.debts);
  const before = owed(debt);
  write(debt, amount);
  go({ panel: "recorded", changed: owed(debt) === before ? null : { id: debt.id, before } });
}

const sellOnCredit = (debt, amount) => debt.sales.push(["today", amount]);
const sellPaid = () => {}; // written in the notebook, but nothing is owed

/** A payment covers the oldest sale first. */
function pay(debt, amount) {
  for (const sale of debt.sales) {
    const part = Math.min(amount, sale[1]);
    sale[1] -= part;
    amount -= part;
  }
  debt.sales = debt.sales.filter(([, left]) => left > 0);
}

// Every control has a "data-key", so that the focus survives a redraw.
const button = (key, label, onclick, extra = {}) =>
  el("button", { type: "button", "data-key": key, onclick, ...extra }, label);

const amountBox = (key, currency = "usd") => el("label", { class: "line" }, el("span", {}, say("amount")),
  el("span", { class: "box" }, el("i", { "aria-hidden": "true" }, currency === "usd" ? "$" : "LBP"),
    el("input", { type: "text", dir: "ltr", inputmode: "decimal", autocomplete: "off", maxlength: "11", "data-key": key,
      value: state[key], "aria-invalid": String(state.error !== ""), oninput: (event) => { state[key] = event.target.value; } })));

const errorLine = () => el("p", { class: "error", role: "alert" }, state.error);

function owedScreen() {
  const total = (currency) => state.debts.filter((debt) => (debt.currency ?? "usd") === currency)
    .reduce((sum, debt) => sum + owed(debt), 0);
  const open = (id) => {
    const debt = debtOf(id);
    go({ panel: "customer", customer: id, payment: String(Math.min(owed(debt), debt.currency ? 1000000 : 100)) });
  };
  return [
    el("div", { class: "bar" }, el("h2", {}, say("owed_title")), el("span", {}, say("today"))),
    el("p", { class: "sum" }, el("b", {}, money(total("usd"))), el("b", {}, money(total("lbp"), "lbp"))),
    el("ul", { class: "rows" }, ...state.debts.map((debt) => {
      const { id, currency, sales } = debt;
      const before = state.changed?.id === id ? state.changed.before : null;
      return el("li", {}, el("button", {
        type: "button", "data-key": `debt-${id}`, onclick: () => open(id), class: before === null ? "row" : "row changed",
      },
      el("span", { class: "who" }, say(id), el("small", {}, sales.length ? fill(say("since"), { date: say(sales[0][0]) }) : "")),
      el("b", {}, before === null ? null : el("s", {}, money(before, currency)), money(owed(debt), currency))));
    })),
    el("p", { class: "hint" }, say("owed_hint")),
    button("new", say("new_sale"), () => go({ selling: true, customer: "karim" }), { class: "main full" }),
  ];
}

function saleScreen() {
  const max = 100000;
  return [
    el("div", { class: "bar" }, el("h2", {}, say("new_sale")), button("back", say("back"), () => go({}), { class: "back" })),
    el("p", { class: "hint" }, say("customer")),
    el("div", { class: "choice" }, ...["karim", "rana", "hadi"].map((id) =>
      button(`to-${id}`, say(id), () => { state.customer = id; draw(); }, { "aria-pressed": String(state.customer === id) }))),
    amountBox("sale"),
    errorLine(),
    el("div", { class: "pair" },
      button("credit", say("credit"), () => record(state.sale, max, "usd", sellOnCredit), { class: "main" }),
      button("paid", say("paid"), () => record(state.sale, max, "usd", sellPaid))),
  ];
}

/** Under the list: one customer, his reminder, or the line that says that an entry is written. */
const PANELS = {
  customer() {
    const debt = debtOf(state.customer);
    const title = el("h3", {}, say(debt.id), " ", money(owed(debt), debt.currency));
    if (!owed(debt)) return [title];
    return [
      title,
      amountBox("payment", debt.currency),
      errorLine(),
      el("div", { class: "pair" },
        button("pay", say("payment"), () => record(state.payment, owed(debt), debt.currency, pay), { class: "main" }),
        button("remind", say("remind"), () => go({ panel: "reminder" }))),
    ];
  },
  reminder() {
    const { id, sales, currency } = debtOf(state.customer);
    return [
      el("div", { class: "letter" },
        el("p", {}, fill(say("reminder_start"), { name: say(id) })),
        ...sales.map(([date, amount]) => el("p", {}, `${isolate(say(date))}: ${money(amount, currency)}`)),
        el("p", {}, fill(say("reminder_end"), { amount: money(owed({ sales }), currency) }))),
      el("p", { class: "hint" }, say("send_yourself")),
    ];
  },
  recorded: () => [
    el("p", { class: "done" }, el("span", {}, say("recorded")),
      button("undo", say("undo"), () => { state.debts = state.previous; go({}); })),
  ],
};

const screen = el("div", { class: "screen" });
const panel = el("div", { class: "panel", "aria-live": "polite" });
phone.replaceChildren(screen, panel);

function draw() {
  const key = phone.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  screen.replaceChildren(...(state.selling ? saleScreen() : owedScreen()));
  panel.replaceChildren(...(state.panel ? PANELS[state.panel]() : []));
  if (key) (phone.querySelector(`[data-key="${key}"]`) ?? phone.querySelector("button")).focus({ preventScroll: true });
}

/** The three things to try, beside the phone. */
const TRY = {
  sale: () => go({ selling: true, customer: "karim" }),
  payment: () => go({ panel: "customer", customer: "karim", payment: "100" }),
  reminder: () => go({ panel: "reminder", customer: "karim" }),
};
for (const one of document.querySelectorAll("[data-try]")) {
  one.addEventListener("click", () => {
    TRY[one.dataset.try]();
    phone.querySelector(".pair .main, .panel button, .main")?.focus({ preventScroll: true });
    // On a phone the list is under the screen: bring the screen back.
    const box = phone.getBoundingClientRect();
    if (box.top < 0 || box.bottom > innerHeight) {
      const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
      phone.scrollIntoView({ block: box.height > innerHeight ? "end" : "center", behavior: calm ? "auto" : "smooth" });
    }
  });
}
draw();

// ---------------------------------------------------------------- the true cost of one piece

const form = document.getElementById("cost-form");
const show = (id, text) => { document.getElementById(id).textContent = text; };
const FEES = ["freight", "customs", "fees"]; // may stay empty: counted as zero
const EXAMPLE_FIGURES = Object.fromEntries([...form.querySelectorAll("input")].map((input) => [input.id, input.value]));

const SIGNS = { usd: "$", cny: "¥", try: "₺" };
const currency = document.getElementById("currency");
const showsExample = () => currency.value === "usd"
  && [...form.querySelectorAll("input")].every((input) => input.value === EXAMPLE_FIGURES[input.id]);

/**
 * Read what people really type: "8,000", "8.000", "6,50", "٨٠٠٠", "$1200". Returns null when empty, NaN when not a number.
 * In a rate, a dot or a comma is always the decimal mark: 7.012 is about 7, not 7012.
 */
function readNumber(typed, isRate = false) {
  let text = typed
    .replace(/[٠-٩]/g, (digit) => digit.charCodeAt(0) - 0x660)
    .replace(/[۰-۹]/g, (digit) => digit.charCodeAt(0) - 0x6f0)
    .replace(/[٬،]/g, ",").replace(/٫/g, ".").replace(/[−–]/g, "-")
    .replace(/[\s$¥₺\u200e\u200f]/g, "");
  if (text === "") return null;
  if (!isRate && /^-?[1-9]\d{0,2}(,\d{3})+(\.\d*)?$/.test(text)) text = text.replace(/,/g, ""); // 8,000.50
  else if (!isRate && /^-?[1-9]\d{0,2}(\.\d{3})+(,\d*)?$/.test(text)) text = text.replace(/\./g, "").replace(",", "."); // 8.000,50
  else if (/^-?\d+,\d+$/.test(text)) text = text.replace(",", "."); // 6,50
  return /^-?(\d+\.?\d*|\.\d+)$/.test(text) ? Number(text) : NaN;
}

const dollars = (amount) => {
  const text = Math.abs(amount).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return isolate(`${amount < 0 ? "−" : ""}$${text}`);
};
const subtraction = (from, less) => isolate(`${from.toFixed(2)} − ${less.toFixed(2)}`);

function calculate() {
  const value = {};
  let wrong = false;
  const inDollars = currency.value === "usd";
  document.getElementById("rate-field").hidden = inDollars;
  show("rate-label", inDollars ? "" : PAGE[`rate_${currency.value}`]);
  form.querySelector("#goods").previousElementSibling.textContent = SIGNS[currency.value];
  for (const input of form.querySelectorAll("input")) {
    const number = input.id === "rate" && inDollars ? 1 : readNumber(input.value, input.id === "rate");
    let error = "";
    if (Number.isNaN(number)) error = PAGE.not_number;
    else if (input.id === "pieces" && number !== null && (number < 1 || !Number.isInteger(number))) error = PAGE.whole;
    else if (input.id === "rate" && number !== null && number <= 0) error = PAGE.rate_zero;
    else if (number < 0) error = PAGE.below_zero;
    show(`${input.id}-error`, error);
    input.setAttribute("aria-invalid", String(error !== ""));
    wrong ||= error !== "";
    value[input.id] = number;
  }

  const empty = FEES.filter((id) => value[id] === null);
  const labels = empty.map((id) => form.querySelector(`label[for="${id}"]`).textContent);
  const isExample = showsExample();
  const ready = !wrong && value.goods !== null && value.pieces !== null && value.rate !== null;
  const goods = value.goods / value.rate; // in dollars from here on
  show("cost-note", isExample ? PAGE.example
    : ready && empty.length ? fill(PAGE.counted_zero, { fields: labels.join(PAGE.comma) })
    : ready && !inDollars ? fill(PAGE.converted, { amount: dollars(goods) }) : PAGE.yours);

  const priced = ready && value.price !== null;
  const cost = ready ? (goods + value.freight + value.customs + value.fees) / value.pieces : 0;
  const supplier = ready ? goods / value.pieces : 0;
  // Rounded to the cent first, so that the sentence always agrees with the figures shown.
  const cents = (amount) => Math.round(amount * 100) / 100;
  const real = cents(value.price - cost);
  const think = cents(value.price - supplier);

  show("true-cost", ready ? dollars(cost) : "–");
  show("think", priced ? dollars(think) : "–");
  show("real", priced ? dollars(real) : "–");
  show("think-sum", priced ? subtraction(value.price, supplier) : "");
  show("real-sum", priced ? subtraction(value.price, cost) : "");
  document.getElementById("tags").classList.toggle("loss", priced && real < 0);
  show("verdict", wrong ? PAGE.correct
    : value.rate === null ? PAGE.rate_missing
    : !priced ? PAGE.fill
    : real < 0 ? fill(PAGE.loss, { loss: dollars(-real) })
    : real === 0 ? PAGE.zero
    : real === think ? PAGE.same
    : fill(PAGE.gain, { real: dollars(real), think: dollars(think) }));
  show("cost-clear", isExample ? PAGE.clear : PAGE.again);
}

form.addEventListener("input", calculate);
currency.addEventListener("change", () => { form.querySelector("#rate").value = ""; calculate(); }); // a yuan rate is wrong for lira
form.addEventListener("submit", (event) => event.preventDefault());
document.getElementById("cost-clear").addEventListener("click", () => {
  const isExample = showsExample();
  if (!isExample) currency.value = "usd";
  for (const input of form.querySelectorAll("input")) input.value = isExample ? "" : EXAMPLE_FIGURES[input.id];
  calculate();
  if (isExample) form.querySelector("input").focus();
});
calculate();
