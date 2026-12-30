# Design rules of the public page

The page looks like the new design of the app. When in doubt, open `app/book/static/book/style.css` and do what it does.

The screens are pages of the app itself. `screens.py` runs its views on an invented notebook, at a fixed moment, and writes what they answer. So a change of a template, a view or the style of the app changes the screens: run the build, look at them, commit `docs/` with the change. The CI fails until then. The message to the customer on the page is the one that the app writes for the same payment.

What the scripts of the app write in the phone (a sum typed, no network, an entry that waits) is done again in the `fill_...` functions of `screens.py`, with the pieces of the page of the app. A change of `queue.js` or `sale.js` may need the same change there. Only `keypad.js` runs in a screen: without scripts, the sale and the payment show no keypad.

## Files

| File | Holds |
| --- | --- |
| `page.html` | The content, the two font declarations, every visible text in `_()` |
| `style.css` | 1. the app's tokens, 2. the app's parts, 3. the page. Additions are marked `ADD` |
| `theme.js` | The button for day or night. The page reads without it |
| `screens.py` | The invented notebook, and each screen from the app, with its style and font. `build.py` calls it |
| `static/` | Copied as it is to `docs/` by `build.py`: the icon |
| `preview.png` | The share image, drawn by `preview.py`. Other sites show its address: the file keeps its name |
| `readme.png` | The picture of the README, drawn by `readme_image.py` from the built page |

## Colours

| Token | Day | Night | Used for |
| --- | --- | --- | --- |
| `--ground` | `#8fd0ff` | `#0a1730` | Page background |
| `--card` | `#ffffff` | `#172a4b` | Cards, fields, pills |
| `--inset` | `#e3f3ff` | `#233c66` | A calm part inside a card |
| `--ink` | `#0a1a33` | `#eef6ff` | Text, focus ring |
| `--soft` | `#3f4f6b` | `#b5c9e4` | Secondary text |
| `--line` | `#d3e6f5` | `#2c4570` | Line between two rows |
| `--mark` | `#c8370c` | `#e2501f` | The top of a calendar leaf. Nothing else |

The theme follows the visitor's system. The button of the header (sun by day, moon by night) sets `data-theme` on `<html>` of the page and of each screen, and the browser keeps the choice. A second press goes back to the theme of the system, and the page follows it again.

## Text

One font, Readex Pro, served with the page. Sizes are in `rem`, never in `px`.

| Token | px at default | Used for |
| --- | --- | --- |
| `--size-total` | 38 | Page title on a phone |
| `--size-title` | 26 | Section titles |
| `--size-sum` | 22 | Lead on a wide screen |
| `--size-text` | 18 | Body text, line height 1.4 |
| `--size-small` | 15 | Notes and labels |

Two extra sizes: the page title on a wide screen, 68px (4.25rem), and the word on the calendar leaf, 30px (1.875rem).

Sums are written `$420` and `LBP 8,400,000`. Never cut or shorten a sum.

## Spacing and shapes

- Steps: 8, 14, 20, 28px (`--s2` to `--s5`).
- Cards stand 10px from the edge of a phone (`--edge`), text outside a card 20px (`--side`).
- Between two parts of the page: 56px, 80px on a wide screen (`--section`).
- Corners: card 26px, calm part 16px, calendar leaf 22px.
- Touch targets: 44px at least, 48px by default.
- No shadow. Rows are separated by a 1.5px line.

## Width

| From | What changes |
| --- | --- |
| 320px | Smallest width. One column. The screens of a gesture slide sideways |
| under 22em | Language links get less padding |
| 46em | Screens wrap side by side, function list in two columns |
| 75em | 4-column screen grid, hero in two columns |
| 85em | Screens shown larger |

Breakpoints are in `em`, so large text gets the small layout. Content is 1320px wide at most.

A phone is 390 x 844px, scaled by `--k` (0.6564, 0.62 from 75em, 0.68 from 85em): the clock of the phone, drawn by the page, then a screen in an `iframe` of 390 x 800px.
The 8px edge of the phone is part of its width. Keep `inert`, `loading="lazy"` and a `title`.

## Languages

- Add a language with one line in `PAGES` of `build.py`, `"draft": True`.
- Use only `inline-start` and `inline-end`, never `left` or `right`.
- Titles, buttons and rows must take a text 30% longer without cutting it: no fixed height, no `nowrap` on words.
- The header must hold two language links at 320px.
- The app screens and the share image are in English.

## What not to do

- No new colour, no other font, no gradient, no shadow, no decoration without a meaning.
- Not a plain stack of white cards: use the app's rows, calm part and calendar leaf.
- No request to another site. No library. No cookie, no visitor count.
- No animation that delays reading.
- No invented user count, testimonial, logo or feature. A feature that is not built stands only under "Features to come".
- Simple English, short sentences. A button says what it does. A customer is never "he" or "she".
