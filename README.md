# SaySold

A notebook on the phone for clothing wholesalers: who owes you, since when, and what you sold.

![Three screens of the app: everybody who owes you, by month; one customer with each sale and what is left to pay; a new sale with its keypad.](site/readme.png)

**First version: debts and sales, in English. Not used in a real business yet.** The public page, https://tryph0n.github.io/saysold/, shows what it does and what is planned.

```
app/      the tool, in Django: sales, payments, who owes what, and a statement for the customer, in Arabic
          or English, that you send yourself on WhatsApp. The tool keeps what is typed without
          network, and sends it later
design/   the look of the app: its colours, its sizes, how a sum is written, and why
deploy/   the server: one install script, one "saysold" command in Python, systemd units, Caddyfile
docs/     the public page (GitHub Pages serves this folder). Written by the build: never edit it
site/     the source of the public page, its design rules (DESIGN.md), and what is left to do in
          Arabic (TODO-arabic.md)
```

## How it works

Where each thing runs or is kept. The user is the wholesaler or an employee. An entry is one thing that the user writes, for example a sale, an old debt, a payment, a return, a correction or a cancellation. The book holds all the entries of one business.

```mermaid
flowchart TB
    user(["User"])
    customer(["Customer"])

    subgraph phone["Phone"]
        whatsapp["WhatsApp"]
        pages["The app,<br/>in the browser"]
        kept[("Entries that wait,<br/>copies of pages")]
    end

    subgraph server["Server"]
        app["The app,<br/>in Django,<br/>one per business"]
        book[("The book,<br/>in SQLite,<br/>one per business")]
        backup["The backup,<br/>keeps copies<br/>of each book"]
    end

    outside[("Storage outside<br/>the server")]

    user -->|"writes, reads"| pages
    pages -->|"opens, with<br/>a statement"| whatsapp
    whatsapp -->|"brings the statement,<br/>when the user sends it"| customer
    pages -->|"keeps"| kept
    pages -->|"sends entries,<br/>asks for pages<br/>(HTTPS)"| app
    app -->|"adds entries,<br/>reads them"| book
    backup -->|"copies,<br/>every night"| book
    backup -->|"sends the copies,<br/>encrypted, once set up"| outside
```

What happens to a sale, from the tap to the book:

```mermaid
sequenceDiagram
    actor User
    participant Phone as App on<br/>the phone
    participant Server as App on<br/>the server
    participant Book

    User->>Phone: Writes a sale and saves it
    Phone->>Phone: Keeps the sale, with its own id
    Phone-->>User: Says that the phone keeps it
    loop While the server has not confirmed the sale
        Phone->>Server: Sends the sale
        alt The server accepts the sale
            Server->>Book: Adds it, unless this id is already there
            Server-->>Phone: Confirms the sale
            Phone->>Phone: Stops keeping it
            Phone->>User: Says that the book has it
        else The server refuses the sale, or asks a question
            Server-->>Phone: The reason, or the question
            Phone->>User: Shows it
            User->>Phone: Corrects the sale, or answers
        else No network, or no answer
            Phone->>Phone: Still keeps it, and tries again while the app is open
        end
    end
```

Three rules of the design:

- **No entry in the book is changed or erased.** A correction or a cancellation is a new entry, after the one that it corrects or cancels. These two need a network; a new sale or payment does not.
- **What a customer owes is never stored in the book.** The server calculates it from the entries each time, so the two always agree. Without network, the phone shows the last sums that it received, with their time.
- **Two businesses share no data.** Each one has its own address, its own SQLite file and its own Linux user on the server.

## Try it

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or later. One `pyproject.toml` and one `uv.lock` at the root hold every version.

```
uv sync
export SAYSOLD_DEBUG=1
cd app
uv run python manage.py migrate && uv run python manage.py demo && uv run python manage.py add_person karim
uv run python manage.py runserver
```

Then open http://localhost:8000.

`uv sync` installs the app, the public page build, the browser tests and ruff. A server needs only the app: `uv sync --frozen --no-dev`.

On a server, `deploy/install.sh` puts one fixed version of uv in `/opt/saysold/bin`, after it has checked the archive against a SHA-256 written in the script. `saysold update` builds each version from `uv.lock` with the Python of the system and runs `collectstatic`. It does not run the tests (the CI does, so update only to a commit whose CI is green); it checks that the version loads as another user, and `/health` is asked at each start.

## Check

```
uv run ruff check
uv run ruff format --check
uv run python .github/check_catalogues.py         # each .mo says what its .po says
cd app
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py test --exclude-tag=browser
uv run playwright install chromium               # once
FONTCONFIG_FILE=$PWD/../.github/fonts.conf uv run python manage.py test --tag=browser
```

The CI (`.github/workflows/ci.yml`) runs the same checks, the fast tests a second time with `SAYSOLD_DEBUG` off as a server runs them, and the build of the public page, which must change nothing in git. With the variable `CI` set, a missing Playwright or browser fails the browser tests instead of skipping them. The app brings its own font; for the letters that it lacks, the tests run with one font everywhere (`.github/fonts.conf` maps `system-ui` to Liberation Sans), because a width decides where a line is cut.

## Rebuild the public page

```
uv sync
uv run python site/build.py
uv run python -m http.server 8000 -d docs
```

The build lists every text without a translation: it then shows in English. English is the source, Arabic is online as a draft. To add a language, add one line to `PAGES` in `site/build.py` with `"draft": True`, run the build, translate the `page.po` it writes, run the build again.

The app screens on the page are pages of the app: the build runs its views on a notebook with invented names and sums (`site/screens.py`). After a change of a template, a view or the style of the app, run the build and commit `docs/` too: the CI fails when they differ. The scripts of the app do not run in the build: after a change of what `queue.js` or `sale.js` draws, check the `fill_...` functions of `site/screens.py`.

The share image, `site/preview.png`, is drawn from `site/preview.html` by `uv run python site/preview.py`; the build copies it to `docs/`. Other sites show its address, so it keeps its name.

The picture at the top of this file, `site/readme.png`, shows three of the app screens. After a change that a reader can see on them, draw it again with `uv run python site/readme_image.py`, after the build.

## How it is built

The maintainer takes every design decision. AI agents write the code, the tests, the docs and the text of the issues, in a workflow that the maintainer designed. The maintainer reads each issue, and each pull request before its merge. For each issue, one agent builds it, a separate agent checks the result against the issue, and a corrector fixes what it finds. The CI must pass before each merge.

## Licence

MIT, see `LICENSE`. The font of the app, Readex Pro, has its own licence, the SIL Open Font License 1.1: see `app/book/static/book/fonts/OFL.txt`.
