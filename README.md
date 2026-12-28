# saysold

A free notebook on the phone for clothing wholesalers: who owes you, since when, and what you sold.

**First version: debts and sales, in English. Not used in a real business yet.** What it should become is on the public page, https://tryph0n.github.io/saysold/, with the plan.

```
app/      the tool, in Django: sales, payments, who owes what, and a statement for the customer, in Arabic
          or English, that you send yourself on WhatsApp. The tool keeps what is typed without
          network, and sends it later
deploy/   the server: one install script, one "saysold" command in Python, systemd units, Caddyfile
GUIDE.md  from this folder to a phone: try it, put it on a server, update, back up, restore
docs/     the public page (GitHub Pages serves this folder). Written by the build: never edit it
site/     the source of the public page, and what is left to do in Arabic (TODO-arabic.md)
```

Each business has its own address, its own SQLite file and its own Linux user on the server. Nothing links them.

## Try it

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or later. One `pyproject.toml` and one `uv.lock` at the root hold every version.

```
uv sync
export SAYSOLD_DEBUG=1
cd app
uv run python manage.py migrate && uv run python manage.py demo && uv run python manage.py add_person karim
uv run python manage.py runserver
```

Then open http://localhost:8000. The rest is in [GUIDE.md](GUIDE.md).

`uv sync` installs the app, the public page build, the browser tests and ruff. A server needs only the app: `uv sync --frozen --no-dev`.

## Check

```
uv run ruff check
uv run ruff format --check
cd app && uv run python manage.py test            # the browser tests need: uv run playwright install chromium
```

## Rebuild the public page

```
uv sync
uv run python site/build.py
uv run python -m http.server 8000 -d docs
```

The build lists every text without a translation: it then shows in English. English is the source, Arabic is online as a draft. To add a language, add one line to `PAGES` in `site/build.py` with `"draft": True`, run the build, translate the `page.po` it writes, run the build again.

## Licence

MIT, see `LICENSE`.
