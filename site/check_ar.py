#!/usr/bin/env python3
"""Check the Arabic of a .po file with free tools. Usage: python3 check_ar.py path/to/ar/file.po.

1. msgfmt (gettext): broken file, lost placeholders such as %(name)s.
2. Gaps: strings that are missing or still marked fuzzy.
3. LanguageTool (public API, no account): spelling and some grammar.

LanguageTool is noisy in Arabic: it also flags correct sentences. Read each line, never apply a suggestion blindly.
It sends the interface texts to languagetool.org: never run it on customer data.
"""

import json
import subprocess
import sys
import urllib.parse
import urllib.request

import polib

API = "https://api.languagetool.org/v2/check"
# Suggestions to add vowel marks: correct Arabic for an interface is written without them.
IGNORED_RULES = {"AR_DIACRITICS_REPLACE"}
MAX_CHARS = 9000  # the public API refuses long texts


def batches(entries):
    batch, size = [], 0
    for entry in entries:
        if batch and size + len(entry.msgstr) > MAX_CHARS:
            yield batch
            batch, size = [], 0
        batch.append(entry)
        size += len(entry.msgstr) + 2
    if batch:
        yield batch


def language_tool(text):
    data = urllib.parse.urlencode({"text": text, "language": "ar"}).encode()
    with urllib.request.urlopen(API, data, timeout=60) as response:
        return json.load(response)["matches"]


def main(path):
    result = subprocess.run(
        ["msgfmt", "--check", "-o", "/dev/null", path], capture_output=True, text=True
    )
    print("msgfmt:", "ok" if result.returncode == 0 else result.stderr.strip())

    po = polib.pofile(path)
    for entry in po.untranslated_entries():
        print("MISSING:", entry.msgid)
    for entry in po.fuzzy_entries():
        print("FUZZY:", entry.msgid)

    flagged = 0
    for batch in batches(po.translated_entries()):
        text = "\n\n".join(entry.msgstr for entry in batch)
        for match in language_tool(text):
            if match["rule"]["id"] in IGNORED_RULES:
                continue
            start, end = match["offset"], match["offset"] + match["length"]
            position = 0
            for entry in batch:
                if start < position + len(entry.msgstr):
                    break
                position += len(entry.msgstr) + 2
            suggestions = (
                ", ".join(r["value"] for r in match["replacements"][:3]) or "none"
            )
            print(
                f"LOOK: {entry.msgid}\n  {entry.msgstr}\n  word: {text[start:end]} | suggested: {suggestions} | rule: {match['rule']['id']}"
            )
            flagged += 1
    print(f"{len(po.translated_entries())} strings read, {flagged} to look at")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
