// The keypad under the sum of a payment, a sale or an old debt (keypad.html). It is one more way to type in the field: what
// comes from a keyboard, a paste or the menu of the phone stays as it came, and Django alone says which sums it accepts.
// It needs nothing from queue.js but `withCommas`, and tells it nothing but the "input" event of the field.

const keypad = document.querySelector(".app .keypad");
const form = keypad?.closest("form");
const status = keypad?.querySelector("[role=status]");
const told = keypad?.querySelector(".told"); // why a key typed nothing, in the place of the label until the next key

// ---------- Is there room for it?

// It is there only when the whole name, the sum, every key and the button are in sight together. Else the phone opens its own
// keyboard. Nobody is ever without both: inputmode="none" comes and goes with the keys.
function lay() {
  const account = form.closest("[name=account][open]"), sale = form.isConnected && form.matches(".sell[data-chosen]");
  if (!account && !sale) return hush(); // the page of a customer has no keypad
  const shown = !keypad.hidden;
  keypad.hidden = false;
  const fits = account ? fitsPayment(account, shown) : fitsSale();
  keypad.hidden = !fits;
  if (fits !== shown) for (const field of form.querySelectorAll("[inputmode]")) change(field, fits);
  aim();
  if (fits && !shown && next !== form.elements.amount) next.closest(".field").scrollIntoView({ block: "nearest" }); // the phone was turned
}

function fitsPayment(account, shown) {
  const name = account.querySelector("summary"), owing = account.querySelector(".owing"), cut = account.classList.contains("tight");
  watch(account, name);
  // With what is owed under the name, else with both on one line if the name is not cut, else what is owed scrolls away.
  const words = name.querySelector("bdi");
  const fits = [[false, owing?.offsetHeight ?? 0], [true, 0], [false, 0]].some(([tight, more]) => {
    account.classList.toggle("tight", tight);
    return name.offsetHeight + more + form.offsetHeight <= account.clientHeight && words.scrollWidth <= words.clientWidth;
  });
  if (fits) account.style.setProperty("--under", `${form.offsetHeight}px`);
  else {
    account.style.removeProperty("--under");
    account.classList.toggle("tight", cut && !shown);
  }
  return fits;
}

// The name, one row of the fields, the line that says what the others hold, and all that is under it. That line counts for its
// least height: the keys must not go away because of what is typed.
function fitsSale() {
  const [name, line, till, field] = [".customers", ".above", ".till", ".fields .field"].map((part) => form.querySelector(part));
  const words = name.querySelector("[aria-current] bdi");
  watch(name, till);
  const fits = [false, true].some((tight) => { // the name as it is, else on one line if it is not cut
    form.classList.toggle("tight", tight);
    return name.offsetHeight + parseFloat(getComputedStyle(line).minBlockSize) + till.offsetHeight + field.offsetHeight <= document.documentElement.clientHeight
      && words.scrollWidth <= words.clientWidth;
  });
  if (!fits) form.classList.remove("tight");
  form.style.setProperty("--over", `${name.offsetHeight}px`);
  form.style.setProperty("--under", `${fits ? till.offsetHeight : 0}px`);
  return fits;
}

function change(field, ours) {
  field.dataset.keyboard ??= field.inputMode; // the one of the phone. queue.js reads it too
  field.inputMode = ours ? "none" : field.dataset.keyboard;
  if (field !== document.activeElement) return;
  field.blur(); // a phone chooses its keyboard when the field takes the focus
  field.focus({ preventScroll: true });
}

// Again when the screen, the name, the sentence under the sum or the size of the text changes, and when somebody is opened.
const sizes = new ResizeObserver(lay);
let watched = [];
function watch(...boxes) {
  if (boxes.every((box, n) => box === watched[n])) return;
  watched.forEach((box) => sizes.unobserve(box));
  watched = boxes;
  watched.forEach((box) => sizes.observe(box));
}
if (keypad) {
  sizes.observe(form);
  addEventListener("resize", lay); // a long form keeps its height
  form.addEventListener("toggle", lay, true); // a field may be folded away
  form.addEventListener("focusin", ({ target }) => {
    if (!keypad.contains(target)) next = target.matches("[inputmode]") ? target : form.elements.amount;
    lay(); // a customer has just been chosen: the phone must not open its keyboard for a moment
  });
  form.addEventListener("click", ({ target }) => { // Safari gives these no focus at a tap, and may leave it in the field
    if (!target.closest("[type=radio], summary") || next === form.elements.amount) return;
    next.blur();
    next = form.elements.amount;
    aim();
  });
}

// ---------- Where do the keys type?

// In the field in use. It stays so when the focus goes nowhere (the phone was turned, a tap on an empty place): what is typed
// next still belongs to it. When the person goes to something else (a currency, a text), the keys are for the main sum again.
let next = form?.elements.amount;
function aim() {
  if (next.closest("details:not([open])")) next = form.elements.amount;
  for (const field of form.querySelectorAll("[inputmode]")) field.closest(".field, .money").classList.toggle("next", field === next);
  // Packs are whole: no point and no zeros by three. Not "disabled", which would take the focus of the field away.
  for (const key of keypad.querySelectorAll(".usd, .lbp")) key.ariaDisabled = (next.dataset.keyboard ?? next.inputMode) === "numeric";
}

// ---------- A key

// Digits, their commas at the thousands if any, and what follows a point. Any other text only gets the character of the key.
const plainSum = /^(\d*|[1-9]\d{0,2}(,\d{3})+)(\.[\d.]*)?$/;

function press(character) {
  const field = next;
  if (field !== document.activeElement) { // no cursor in sight: at the end
    field.focus({ preventScroll: true });
    field.setSelectionRange(field.value.length, field.value.length);
  }
  const { value, selectionEnd: end } = field, grouped = field.dataset.keyboard !== "numeric" && plainSum.test(value);
  let { selectionStart: start } = field;
  // Erase takes the selection, or what is before the cursor. Not a comma alone: it would come back at once.
  const nothing = () => (grouped ? /^,*$/.test(value.slice(start, end)) : start === end);
  if (!character) while (start > 0 && nothing()) start -= 1;
  const text = value.slice(0, start) + character + value.slice(end);
  // Commas that stand at the thousands are no decimal mark: "1,234" takes one more digit, "12,50" does not.
  const commas = /^[1-9]\d{0,2}(,\d{3})+(?!\d)/.test(value);
  const refused = thousands(text, commas) > thousands(value, commas);
  if (!refused) write(field, text, start + character.length, grouped);
  say(field);
  if (refused) status.textContent = told.textContent;
  field.labels[0].append(told);
  told.hidden = !refused;
}

// How many marks have three digits after them, in any digits that Django reads. The "." of the keypad means cents, and Django reads
// three digits after a mark as thousands: "12.500" is twelve thousand five hundred. So no key makes one more of them. Those of a
// paste stay, and "Erase" goes through them.
function thousands(text, commas) {
  return text.replace(commas ? /,|\p{Cf}/gu : /\p{Cf}/gu, "").match(/[.,\u060c\u066b]\p{Nd}{3}/gu)?.length ?? 0;
}

const ours = new WeakMap(); // by field: its sum, when the commas in it are of the keypad
function write(field, text, cursor, grouped) {
  const [, whole, rest = ""] = (grouped && text.replaceAll(",", "").match(/^(\d*)(\.[\d.]*)?$/)) || [];
  if (whole !== undefined) {
    let digits = text.slice(0, cursor).replaceAll(",", "").length; // before the cursor: they stay before it
    text = (whole.startsWith("0") ? whole : withCommas(whole)) + rest;
    for (cursor = 0; digits; cursor += 1) if (text[cursor] !== ",") digits -= 1;
  }
  const changed = text !== field.value;
  ours.set(field, whole && text);
  field.setRangeText(text, 0, field.value.length);
  field.setSelectionRange(cursor, cursor);
  if (changed) field.dispatchEvent(new Event("input", { bubbles: true }));
}

// A keyboard that goes on after the keys (the phone was turned) finds commas that nobody typed. They follow the digits: "1,234"
// that loses its last one would be "1,23", which Django reads as 1.23.
if (keypad) form.addEventListener("input", ({ target, data }) => {
  told.hidden = true;
  const sum = ours.get(target);
  if (!target.matches("[inputmode]") || target.value === sum) return;
  const goesOn = sum?.includes(",") && target.value.includes(",") && /^[\d.]*$/.test(data ?? "");
  ours.delete(target);
  if (goesOn) write(target, target.value, target.selectionStart, true);
});

// The focus stays in the field, so a screen reader hears nothing of a key: it hears the sum, once the typing pauses.
let pause;
function say(field) {
  clearTimeout(pause);
  pause = setTimeout(() => {
    status.textContent = `${field.dataset.keyboard === "numeric" ? "" : form.querySelector(".figure .unit").innerText} ${field.value || 0}`.trim();
  }, 1000);
}
function hush() {
  clearTimeout(pause);
  status.textContent = "";
  told.hidden = true;
}

// A key types when the finger leaves the screen. Not at "click": two thumbs that overlap give none, and a digit would be lost.
// They type in the order in which they came down. A finger may roll a little over the edge of the key. One that goes away, or
// two that zoom, type nothing.
const KEY = ".key:not([aria-disabled=true])";
const pressed = new Map(); // by finger
const typedAt = new WeakMap(); // by key
keypad?.addEventListener("pointerdown", ({ target, button, pointerId, clientX: x, clientY: y }) => {
  const key = target.closest(KEY);
  if (!button && key) pressed.set(pointerId, { key, x, y });
});
addEventListener("pointercancel", ({ pointerId }) => pressed.delete(pointerId));
addEventListener("pointerup", ({ pointerId, clientX, clientY, timeStamp }) => {
  if (!pressed.has(pointerId)) return;
  for (const [finger, { key, x, y }] of pressed) {
    pressed.delete(finger);
    const last = finger === pointerId;
    if (last && Math.hypot(clientX - x, clientY - y) > 24 && !key.contains(document.elementFromPoint(clientX, clientY))) return;
    typedAt.set(key, timeStamp);
    press(key.value);
    if (last) return;
  }
});
// The click that follows has typed already. One that comes alone is of a screen reader.
keypad?.addEventListener("click", ({ target, detail, timeStamp }) => {
  const key = target.closest(KEY);
  if (key && !(detail && timeStamp - typedAt.get(key) < 1000)) press(key.value);
});
keypad?.addEventListener("mousedown", (event) => event.preventDefault()); // the focus stays where it is, between two keys too
