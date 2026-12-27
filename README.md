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

```
cd app && python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export SAYSOLD_DEBUG=1
python manage.py migrate && python manage.py demo && python manage.py add_person karim
python manage.py runserver
```

Then open http://localhost:8000. The rest is in [GUIDE.md](GUIDE.md).

## Rebuild the public page

```
python3 -m venv .venv
.venv/bin/pip install -r site/requirements.txt
.venv/bin/python site/build.py
python3 -m http.server 8000 -d docs
```

The build lists every text without a translation: it then shows in English. English is the source, Arabic is online as a draft. To add a language, add one line to `PAGES` in `site/build.py` with `"draft": True`, run the build, translate the `page.po` it writes, run the build again.

## Licence

MIT, see `LICENSE`.
