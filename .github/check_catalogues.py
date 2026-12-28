"""Fail when a compiled catalogue (.mo) does not hold what its source (.po) says.

    uv run python .github/check_catalogues.py

The git repository keeps the .mo files, because the server does not compile them.
The two are compared by what they say, not byte by byte: the bytes of a .mo depend on
the version of gettext that wrote it. A fuzzy or empty translation is not compiled.
"""

import sys
from pathlib import Path

from babel.messages.mofile import read_mo
from babel.messages.pofile import read_po

LOCALE = Path(__file__).resolve().parent.parent / "app" / "locale"


def text(context):
    """Return a message context as text: Babel gives bytes for a .mo and text for a .po."""
    return context.decode() if isinstance(context, bytes) else context or ""


def said(catalogue):
    """Return what a catalogue says, as {(context, text): translation}."""
    return {
        (text(message.context), message.id): message.string
        for message in catalogue
        if message.id and any(message.string) and not message.fuzzy
    }


def differences(po_path):
    """Return a line for each message that the .mo of a .po does not match."""
    mo_path = po_path.with_suffix(".mo")
    if not mo_path.exists():
        return [f"{mo_path} is missing"]
    with po_path.open("rb") as source, mo_path.open("rb") as compiled:
        wanted, found = said(read_po(source)), said(read_mo(compiled))
    lines = [f"{mo_path}: missing {key}" for key in wanted.keys() - found.keys()]
    lines += [
        f"{mo_path}: not in the .po {key}" for key in found.keys() - wanted.keys()
    ]
    lines += [
        f"{mo_path}: {key} differs"
        for key in wanted.keys() & found.keys()
        if wanted[key] != found[key]
    ]
    return lines


def main():
    """Print each difference and return the exit code."""
    problems = [
        line
        for path in sorted(LOCALE.glob("*/LC_MESSAGES/*.po"))
        for line in differences(path)
    ]
    for line in problems:
        print(line)
    if problems:
        print(
            "Compile the catalogues with: cd app && uv run python manage.py compilemessages"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
