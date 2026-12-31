# The look of the app

These rules hold for each page of the app. The colours, the sizes and the pieces are in `app/book/static/book/style.css`; the icons are in `app/book/templates/book/icons.html`. The public page (`site/`) shows the same look and has its own rules, in `site/DESIGN.md`.

The app is read in full sun and used with one thumb, by people who are in the middle of a sale. The first thing to read is who owes what, and since when. The calendar leaf stands for "since when": it is the sign of the app, on its icon too.

The aim is [WCAG 2.2](https://www.w3.org/TR/WCAG22/) at level AA. The numbers in brackets below are its success criteria.

## Colours

Each colour has one job. Write its name in the CSS, never its value.

| Name | Job | Day | Night |
| --- | --- | --- | --- |
| `--ground` | behind everything | `#8fd0ff` | `#0a1730` |
| `--card` | what is written lies on a card | `#ffffff` | `#172a4b` |
| `--inset` | a quiet part inside a card | `#e3f3ff` | `#233c66` |
| `--ink` | text, and the edge of the field in use | `#0a1a33` | `#eef6ff` |
| `--soft` | second text, and the edge of a field | `#3f4f6b` | `#b5c9e4` |
| `--line` | between two rows of a card | `#d3e6f5` | `#2c4570` |
| `--action`, `--on-action` | the main button and its words | `#0a1a33`, `#ffffff` | `#8fd0ff`, `#0a1a33` |
| `--mark` | the top of a calendar leaf | `#c8370c` | `#e2501f` |
| `--wait`, `--on-wait` | "not sent yet", and nothing else | `#ffe38a`, `#33270a` | `#4a3c10`, `#ffe9a8` |
| `--alert` | words that say a real problem | `#b3260a` | `#ff9d85` |

- Day or night is the choice of the phone. The app has no setting for it.
- A debt, a question and a lost network are never red: none of them is a mistake.
- No colour says that somebody pays late or well. The month and the sum say it already.
- A colour never says something alone: words say it too (1.4.1).

### Measured contrasts

Text needs 4.5 (1.4.3). The edge of a field or of a button needs 3 (1.4.11). The values are rounded down.

| Text | on | Day | Night |
| --- | --- | --- | --- |
| `--ink` | `--ground` | 10.45 | 16.34 |
| `--ink` | `--card` | 17.37 | 13.11 |
| `--ink` | `--inset` | 15.33 | 10.08 |
| `--soft` | `--ground` | 4.97 | 10.55 |
| `--soft` | `--card` | 8.26 | 8.46 |
| `--soft` | `--inset` | 7.28 | 6.51 |
| `--alert` | `--card` | 6.56 | 7.08 |
| `--alert` | `--inset` | 5.79 | 5.45 |
| `--on-action` | `--action` | 17.37 | 10.45 |
| `--on-wait` | `--wait` | 11.56 | 8.98 |

| Edge | against | Day | Night |
| --- | --- | --- | --- |
| `--soft`, a field | `--ground` | 4.97 | 10.55 |
| `--soft`, a field | `--card` | 8.26 | 8.46 |
| `--ink`, the field in use | `--card` | 17.37 | 13.11 |
| `--ink`, what has the focus | `--ground` | 10.45 | 16.34 |
| `--action`, the main button | `--ground` | 10.45 | 10.72 |

Two pairs are too low, and this gives two rules:

- **Red words stand on a card or an inset, never on the ground.** There they have 3.95 by day.
- **Each field has an edge**, 2 px in `--soft`, and 3 px in `--ink` while it is in use. A field without an edge has 1.66 against the ground by day and 1.24 by night.

Who changes a colour measures its pairs again, by day and by night, and changes these tables. The bar of the browser (`base.html`, `views.py`) and the two icon files repeat the ground. `icon-512.png` is `icon.svg` drawn at 512 px: draw it again when the icon changes, with the leaf inside the circle that [maskable icons](https://www.w3.org/TR/appmanifest/#icon-masks) keep visible.

## Text

One font, Readex Pro, for Latin and Arabic. The app hosts it, and its licence stays beside it (`fonts/OFL.txt`). A letter that it lacks comes from the phone: the letters of Persian and Urdu, and a few Latin ones, such as `ş` and `ğ`.

Seven sizes:

| Name | At the usual text size | For |
| --- | --- | --- |
| `--size-hero` | 52 px | the one sum of a page, also while it is typed |
| `--size-total` | 38 px | the totals |
| `--size-sum-1` | 31 px | the sums that come first |
| `--size-title` | 26 px | the title of a page, the keys of the keypad |
| `--size-sum` | 22 px | every other sum |
| `--size-text` | 18 px | names, buttons, fields |
| `--size-small` | 15 px | dates and second text |

Two pieces have sizes of their own, and nothing else has:

- The calendar leaf: 17 px for a month, 22 px and 14 px for a day and its month. The large leaf, on the first day and on the sign-in page, has 56 px and 24 px. They do not grow with the text, because the leaf does not.
- The parts of a sum follow the size of the sum: "LBP" is smaller than its figures, but never under 15 px. A long sum is smaller only on a screen that is too narrow for it (see below).

- No text is smaller than 15 px, except on the calendar leaf, which goes down to 14 px. The leaf is hidden from screen readers, and the same date is always in words beside it.
- Text can be made twice as large, and two fingers can always zoom (1.4.4).
- The figures of the font do not all have the same width. Never line up sums in a column.

## How a sum is written

- Dollars first, then pounds: `$420`, `LBP 8,400,000`. The two are never added, and no exchange rate is shown.
- A sum is never cut, never shortened ("8.4M") and never on two lines: a part of a sum reads as another sum. This is why the width of the screen limits its size, and why it grows less than other text when somebody asks for large text. WCAG warns about sizes tied to the screen ([failure F94](https://www.w3.org/WAI/WCAG22/Techniques/failures/F94)). Here a wrong sum is worse than a smaller one, and two fingers can still zoom.
- A sum has the full size of its place until the screen is too narrow for its number of figures. From nine figures (`long`), ten (`longer`) and twelve (`longest`), cents included, it may take less of the width for the height of its letters. So usual sums stay large, and a long one gets smaller only where it would be cut. The limits are for round sums, because 0 is the widest figure: try a new place with LBP 400,000,000 at 320 px, with normal and with double text.
- It is `<bdi class="sum" dir="ltr">`: from left to right in Arabic too. In a sentence it is `class="within"`: it has the size of the words, up to the width of the screen. A message, a question and what waits are such sentences too.
- The browser draws the choice of a list, with no element around its sum. So the list of the sales of a return has one size, from its longest sum: it does not change with the choice.
- What lowers a debt has a minus sign before the currency: `−$300`.

## How a row is written

- In this order: the name, the sums on their own line, then a note or a tag. The whole row is one link.
- A name is written as it was typed, in `<bdi>`, on two lines when it is long. One exception: one cut line while a sum is typed and there is no room.
- A line divides two rows of a card. The ground divides two cards.
- The height of a row is constant while the page is open. The room for "Not sent yet" is always there under the sums, also when nothing waits. When a sum becomes longer, its row keeps its height and its words get smaller, down to half.

## How the list is written

- One card for each month, the oldest at the top. A customer is once in the list, under the month of the oldest debt, with everything that is owed.
- The leaf of the month stays in sight along its customers. Beside it, in words: "Since September" and "3 months", or "This month". The year is there only when it is another one.
- The sums of the first card are the largest and those of the second one a little smaller: the oldest debts are the ones to ask for. All the others have the usual size.
- The last card has no month and no leaf. It is for who owes nothing and is found by a search, for who is new since the page was opened, and for the payment of a new customer. Nobody changes card while the page is open.
- A card goes away with its last row: a search leaves no empty card.
- The time of the sums is always beside "Owed to you", with the day when it is not today.
- When nothing is written yet, a large leaf shows today, and one sentence says what to do first. When nobody owes anything, the title says it.

## How a payment is written

- A tap on a customer opens the payment over the whole list, the bottom bar too. "Payment" on the page of a customer opens the same thing over this page. What was refused, what waits for the others and "No network" are one "Back" away: nothing comes between the sum and the button that saves it.
- From the top: "Back" and the name, what is owed and since when, the time of these sums, what waits for this customer, then a card with "Send on WhatsApp", which is folded, and "Sales and payments". This card is not there over the page of the customer, which has both. At the bottom, near the thumb: the sum, its keys and "Save payment". They never leave the screen, and what is above them scrolls behind them.
- The time of the sums is always there, with and without network.
- What waits is on yellow, under the sums. Once it is sent, its place stays until the customer is closed.
- A new name has no sums, no statement and no page. Who owes nothing has "Owes nothing", and "Paid in advance" when there is an advance.
- The card of the sum is the field: it has the edge of a field, and the thick edge while somebody types. A tap on an empty part of it, or on the currency before the sum, goes to the sum. It holds "Payment", the two currencies, the sum after its currency, and the sentence on other notes when the currency is not the one of the debt.
- A sum that is typed becomes smaller when it is long, and stays whole. The height of its line does not change. The currency and the sum go from left to right in Arabic too.
- The keypad is one more way to type, next to the keyboards of the phone and of a table. It is there only when the whole name, the sum, the two currencies, every key and "Save payment" are in sight together, else the phone opens its own keyboard. So there is always one of the two.
- Its keys: the digits, "Erase", and one that follows the currency, "." in dollars and "000" in pounds. A key types at the cursor or in place of what is selected. It never saves and moves nothing on the page.
- Commas come at the thousands while the keys are used and the field holds only digits, a point and such commas. Any other sum stays as it was typed or pasted: a key adds its character, and the server reads the sum or says that it is not clear.
- Apart from its own commas at the thousands, no key makes a new group of three digits after a mark: the server reads "12.500" as twelve thousand five hundred. The key types nothing, and "Cents have two digits." takes the place of the word "Payment" until the next key. It moves nothing. A keyboard and a paste stay free: there, "1.500" may mean thousands, and "Erase" goes through it.
- With little room, the name goes on one line, beside what is owed. The sum of the debt is there only when it fits whole. Over the keypad this line is used only when it holds the whole name. Else what is owed is scrolled to.
- Nothing changes place because a field takes or loses the focus: the first tap on a currency or on "Save payment" would miss.

## How a sale or an old debt is typed

- Two steps on one page: who, then how much. "Who is buying?" has the names without their sums: the customer stands in front and may see the screen. The name that is chosen stays at the top of the second step, with "Other customer" beside it, and what is typed stays when the customer changes.
- The second step has the card of a sum, as a payment, with "Packs" and "Paid now" above it. "Model and price of a pack" is folded. An old debt has "Since" alone, which is always required. "Paid now" has the currency of the sale in its label.
- The keypad is the one of a payment, and types in the field in use. "Packs" are whole: there the extra key is off and no commas come. "Cents have two digits." takes the place of the label of the field in use. "Model" is a text, and has the keyboard of the phone.
- When the phone is turned or an empty place is tapped, no field has the focus. The keys then go on in the field that was in use, and it keeps its thick edge. After a currency, "Model" or the fold, they are for the total again. The total, and the sum of a payment, have this edge without the focus as soon as the keypad is there: the keys type in them.
- The keypad counts the name, one row of the fields, one line above the total, and all that is under it. On the smallest screen the name goes to one smaller line, and only when it is not cut. The fields scroll between the name and the total.
- **What is typed is never out of sight without a sign.** While a field above the total is not wholly in sight, one line stands right above the total: "Packs, paid now, model", or what is typed: "10 packs, $200 paid now". A tap on it goes to the first field that is out of sight, and opens the folded part. A model of more than 21 letters is shortened there, a sum never. Without the script the line is always there, as a link.
- "On credit" is the main button and "Paid" the second one: the Enter key saves on credit.
- The buttons stand where names stood: the second of two quick taps does nothing.
- What comes back with a question or a refusal has the same fields and all that was typed, no keypad, and its folded part open when it holds something.

## The menu

What is used once a month is behind one pill, "Menu", at the top. It is a `<details>`: it opens without the script. Its card lies over the page and moves nothing. A dark veil covers the rest of the page, and a tap on it closes the menu and touches nothing under it.

## How the page of a customer is written

- At the top, on the sky: the name, since when something is owed, how much, the time of these sums, what waits for this customer, and "Send on WhatsApp", which is folded.
- One card for each debt. The day is on a leaf, and in words for a screen reader. The words are there for everybody when it is a day of another year, because the leaf has no year. Then what was sold ("14 packs", or "Sale"), and its amount.
- Then one step for each sum that paid it: "Paid 20 Oct" and "−$200". When the money also paid something else: "Paid 20 Oct, part of $500" and "−$300". Money of the sale itself: "Paid at once".
- At the end: "Left to pay $240", "Nothing paid yet" or "All paid". The amount, the steps and what is left always add up.
- First the debts with something left, the oldest at the top. Then the paid ones, the newest at the top.
- After the debts, for each currency: "Paid in advance", with each sum that waits, and "Used for nothing", with each discount that came when nothing was owed.
- A tap on a debt, or on a step, opens its line to correct it.
- What another phone cancelled, or gave to another customer, while the page is open stays at its place, crossed out, with "Removed". What it wrote comes at the end of its card, or after the other cards.
- At the bottom: "Payment" is the main button, and "New sale" has this customer chosen. What is rare is on the last card of the page.
- "Forget the rest" and "Give the advance back" ask before they save, because it is money. The question names the action, the sum and the customer: "Forget the rest of $100 for Karim? It will not be paid." Before the script runs, or without it, a page comes instead whose title asks the same thing: "Forget the rest for Karim? It will not be paid." Nothing is written before its "Save". The title has no sum, because the sum can still be changed under it.

## How the other forms are written

A return, the correction of a line, the name and the number of a customer: each has a page of its own, with one thing to do.

- The title says what the page is about: "Payment: Karim", or the name alone. Under it, one card (`class="card sheet"`) holds every field, and the page scrolls. There is no keypad: the phone opens its own keyboard.
- The main button ends the card, right after the last field. At the bottom of the screen it would be far from a short form, and the keyboard would cover it.
- What is refused is in red at the top of the card. A question comes right after its field. Both stay on the card, next to what they are about, and the page opens where the question is.
- What undoes a line, "Cancel this payment" or "Undo the last correction", is apart, on a card of its own under the form. It looks like a thing to do, not like the second button of the form: nobody cancels a payment by looking for the way out. What failed there is said under it.
- The last line, on the ground, says who wrote it.

Signing in is such a form too. Over its card stand the large leaf of today, the name of the business and the date in words. A wrong password is said at the top of the card, and the name stays typed.

A page for no network is one card: its title says what is true, the line under it says what to do, and the main button leads back to the first screen. The phone keeps these pages before anybody signs in, and shows them days later. So they hold no name, no sum and no date.

## How the page after saving is written

One page says what was written and what is owed now. It is the answer to "is it in the book?", so it is read at one look.

An old debt has no such page. Old debts are copied one after the other, so its form comes back at once for the next one, and the bar at the bottom says what was written, with its "Undo".

- On the ground: the day of the entry on a leaf, and what was done as the title: "Payment written". The day is also in words, for a screen reader, and for everybody when it is a day of another year.
- One card: the name, the sum that was written, which is the largest thing of the page, and the other facts, one short sentence each. Then, on an inset, what is owed now. "Owes nothing now" is written in words, never as a zero.
- The name comes before the sum, as in the sentence that people say: "Karim, $200".
- An entry that moved to another customer has two cards: the customer it went to, then the one it came from.
- After a payment, the statement is open, not folded: this is the moment when it is sent.
- At the bottom: "Done" is the main button, and "Undo" the second one. "Undo" is there only while it undoes what the page says. After a later change, a card at the top says so and leads to the last one.
- When somebody else has changed the line first, "Nothing was saved" is the title of one card, which leads to the last change. It is not red: nothing is wrong, a person must look again.
- No tick and no green: a payment and a cancellation look alike, and the words say which one it is.
- "Undo" keeps its place when it is not there, and "Done" is the same button from the start to the end: it never moves, and it leads to the first screen.

Until the server has answered, the same page says what the phone knows, and nothing more. It comes at once, with or without network.

- The title says where the entry is: "Payment kept in this phone". The leaf, the name and the sum are at the places that they keep afterwards.
- The sum is the one that was typed. The phone does not calculate, so the page has no "Still owed", no statement and no hour of the sums.
- One yellow line says what waits: "Not sent yet. It leaves by itself, and then counts in the sums." After a try without an answer: "No answer yet. It will try again."
- "Undo" is there from the start. It takes the entry out of the phone without a question, and the first screen comes: the entry is a row there, "Removed", until the server knows it. An entry that had arrived is cancelled, and the bar at the bottom says so.
- When the answer comes, the page of the server takes its place, with nothing to tap. A screen reader says the new title once.
- What was removed before it left has one card, "Removed". When neither the phone nor the network can tell: "No network. This page cannot be shown now."
- "Back" of the phone shows the page that was there before the form, the first screen or the page of the customer, and never a form that was filled. "Forward" shows the page of the entry again.
- An entry that was refused, or that has a question, needs a person: "This is not in the book yet." The reason stands in the card, under what was typed. The words of a refusal are red, those of a question are not. "Correct it" is the main button there, and "Remove" the second one, at the places of "Done" and "Undo". The first screen shows the entry too, with the same two buttons.

A correction, "Undo" and a cancellation wait for the answer on their own page, because only the server has the line that they change.

- The answer is the page itself, with its sums and its statement. Nothing more is asked, so nothing can fail after the book has changed.
- Without an answer, what is true stands beside the button that was tapped: "No network. This was not saved: the book has not changed." or "No answer. We do not know if this was done." The page then stays as it is, and only its statement goes away: the same button is tapped again, and counts once. On the page of an entry the words stand above "Undo" and "Done", across the whole width, so neither button moves.
- "Undo" in the bar at the bottom leads to this page from the first screen and from the page of a customer. Over a form it stays, and the bar says what was done: what is half typed would be lost.

## Buttons, fields and messages

- One main button on a page, at the bottom, at the end side. A form with a page of its own has it at the end of its card. In a payment it has the whole width. A second one stands beside it, at the start side. With large text, one is above the other.
- A button says what it does: "Save payment", never "OK".
- What is touched is at least 44 px high. The place between two keys belongs to the nearest one.
- An icon always has words, except the arrow of a row, and the erase key, which has a name for screen readers.
- A question stands on the card of its field, in the usual colours and without a warning sign. Its words, and those of a refusal, may hold a sum, so the width of the screen limits them in large text.
- Nothing moves under a finger. A line that comes by itself comes at the bottom, above the main button.
- These lines take a third of the screen at most, then they scroll. The page gets longer by their height, so that its last row can still be read.
- They come in this order: the network, what waits, what was just saved.
- What waits is on the yellow card. One entry is shown whole, with "Remove". Several are folded under their number and the last one, "Not sent yet: 2", and the card opens to show each of them with its "Remove". An entry that is removed is crossed out and has the word "Removed".
- An entry that was refused, or that has a question, is never folded and is not yellow: it needs a person. It has a white card with the reason, and "Correct it" and "Remove" under it, side by side.
- A customer is never "he" or "she": "Still owed", not "He still owes you".

## What is never done

- A table, a second font, an emoji, a shadow under a card.
- A size or a colour for one page only.
- `left` and `right` in the CSS: `inline-start` and `inline-end` serve Arabic too. Sums and the keys to type them stay from left to right.
- A page that needs the network, the script or a finger to be read: it also works without network, without JavaScript and with a keyboard only.
