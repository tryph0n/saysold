#!/usr/bin/env python3
"""Build the public page in every language from one template.

    python site/build.py

1. Collects the English strings of the templates into locale/page.pot.
2. Brings the locale/<language>/LC_MESSAGES/page.po of each page up to date with it.
3. Lists every string that is missing, marked fuzzy, or has lost a placeholder: it shows in English.
4. Writes docs/index.html (English, the source) and docs/ar/index.html (Arabic, a draft).
5. Copies the share image, preview.png. preview.py draws it.

A string to fix ends the script with an error code, except for a language marked as a draft.
"""

import re
import shutil
import sys
from io import BytesIO
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_file
from babel.messages.pofile import read_po, write_po
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

SRC = Path(__file__).resolve().parent
DOCS = SRC.parent / "docs"  # the folder that GitHub Pages serves
LOCALE = SRC / "locale"
SITE_URL = "https://tryph0n.github.io/saysold/"  # a share image needs a whole address

# One line for each page. "draft": the page says so, search engines are told to leave it, untranslated strings are allowed.
PAGES = {
    "en": {"dir": "ltr", "name": "English", "file": "index.html", "draft": False},
    "ar": {"dir": "rtl", "name": "العربية", "file": "ar/index.html", "draft": True},
}
TEMPLATES = ["page.html", "phone_strings.html"]
HEADERS = {
    "project": "saysold public page",
    "version": "1",
    "msgid_bugs_address": "https://github.com/tryph0n/saysold/issues",
    "last_translator": "Machine translation, no fluent reader yet",
    "language_team": "none",
}
PLACEHOLDER = re.compile(r"%\(\w+\)s|\{\w+\}")


def save(path, catalog, **options):
    """Write a .pot or .po file, but only if something else than its date has changed."""
    text = BytesIO()
    write_po(text, catalog, width=100, **options)
    new, old = text.getvalue(), path.read_bytes() if path.exists() else b""
    without_date = re.compile(rb'"POT-Creation-Date: [^"]*"')
    if without_date.sub(b"", new) != without_date.sub(b"", old):
        path.write_bytes(new)


def collect():
    """Read the English strings of the templates and write the .pot model."""
    pot = Catalog(
        **HEADERS,
        charset="utf-8",
        fuzzy=False,
        header_comment="# Model of the translations of the saysold page. Written by build.py: do not edit.",
    )
    for name in TEMPLATES:
        found = extract_from_file(
            "jinja2.ext:babel_extract", SRC / name, comment_tags=["Translators:"]
        )
        for line, message, comments, context in found:
            pot.add(
                message,
                locations=[(name, line)],
                auto_comments=comments,
                context=context,
            )
    save(LOCALE / "page.pot", pot)
    return pot


def translations(language, pot):
    """Bring one .po file up to date, then return its catalog and the list of its problems."""
    path = LOCALE / language / "LC_MESSAGES" / "page.po"
    path.parent.mkdir(parents=True, exist_ok=True)
    catalog = Catalog(locale=language, **HEADERS, charset="utf-8", fuzzy=False)
    if path.exists():
        with open(path, "rb") as source:
            catalog = read_po(source, locale=language)
    header = catalog.header_comment
    catalog.update(pot, update_header_comment=False)
    catalog.header_comment = header
    save(path, catalog, ignore_obsolete=True)

    problems = []
    for message in catalog:
        if not message.id:
            continue
        if not message.string:
            problems.append(("MISSING", message))
        elif message.fuzzy:
            problems.append(("FUZZY", message))
        elif sorted(PLACEHOLDER.findall(message.id)) != sorted(
            PLACEHOLDER.findall(message.string)
        ):
            problems.append(("PLACEHOLDER LOST", message))
    return catalog, problems


def reader(catalog):
    """Gettext and pgettext for one catalog. No text, or a fuzzy one: the English source."""

    def pgettext(context, text):
        if not catalog:
            return text
        message = catalog.get(text, context)
        if message and message.string and not message.fuzzy:
            return message.string
        return f"\u2066{text}\u2069"  # invisible marks: English keeps its own direction in a right-to-left page

    return (lambda text: pgettext(None, text)), pgettext


def ltr(text):
    """An amount stays left to right, also inside an Arabic sentence."""
    return Markup('<bdi dir="ltr">{}</bdi>').format(text)


def usd(amount):
    return ltr(f"${amount:,.2f}")


def main():
    pot = collect()
    to_fix = 0
    for language, page in PAGES.items():
        catalog, problems = (
            (None, []) if language == "en" else translations(language, pot)
        )
        env = Environment(
            loader=FileSystemLoader(SRC),
            autoescape=True,
            undefined=StrictUndefined,
            extensions=["jinja2.ext.i18n"],
            trim_blocks=True,
            lstrip_blocks=True,
        )
        env.policies["json.dumps_kwargs"] = {"ensure_ascii": False, "sort_keys": False}
        gettext, pgettext = reader(catalog)
        env.install_gettext_callables(
            gettext,
            lambda one, many, n: gettext(one if n == 1 else many),  # noqa: B023 - renders in this turn
            newstyle=True,
            pgettext=pgettext,
        )
        env.filters.update(usd=usd, ltr=ltr)
        html = env.get_template("page.html").render(
            language=language,
            page=page,
            pages=PAGES,
            up="../" * page["file"].count("/"),
            site_url=SITE_URL,
        )
        target = DOCS / page["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html.lstrip() + "\n", encoding="utf-8")
        print(f"written  {target}")

        if problems:
            count = sum(1 for message in catalog if message.id)
            state = "draft, allowed" if page["draft"] else "TO FIX"
            print(
                f"\n{'!' * 72}\n!!  {language}: {len(problems)} strings of {count} show in English ({state})\n{'!' * 72}"
            )
            for kind, message in problems:
                print(f"{language}  {kind}: {message.id}")
            if not page["draft"]:
                to_fix += len(problems)
    shutil.copyfile(SRC / "preview.png", DOCS / "preview.png")
    return 1 if to_fix else 0


if __name__ == "__main__":
    sys.exit(main())
