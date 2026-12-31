"""The screens of the app on the public page: pages of the app itself, not pictures of it.

build.py calls this. The views of the app run on an empty notebook, with invented customers, at a fixed moment. Their pages
then lose what a still picture must not have: addresses, tokens, scripts. So a screen changes when a template, a view or
the style of the app changes, and in no other case: two builds on two days write the same files.

What the phone itself writes on a page (queue.js, sale.js) is not in the templates. The functions fill_... do it here, with
the pieces that the page carries for these scripts. They stop the build when a piece is not there any more, but they
do not follow a change of the scripts: look at the screens after one.
"""

import copy
import logging
import os
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

APP = Path(__file__).resolve().parent.parent / "app"
STATIC = APP / "book" / "static" / "book"

NOW = datetime(2026, 12, 3, 9, 41, tzinfo=ZoneInfo("Asia/Beirut"))
BEFORE = NOW.replace(hour=9, minute=12)  # the phone lost the network after this

# The invented notebook: day, customer, kind, sum in cents or in pounds, currency, and the rest of the line. The page, its
# captions tell the same story with the same sums.
STORY = [
    (date(2026, 8, 21), "Abou Ali Kids", "sale", 41_771_000, "LBP", {}),
    (date(2026, 9, 10), "Hadi Mansour", "sale", 900_00, "USD", {"packs": 12}),
    (date(2026, 10, 2), "Nadine Saida", "sale", 900_00, "USD", {"packs": 14}),
    (date(2026, 10, 20), "Rana, old market", "sale", 580_00, "USD", {"packs": 10}),
    (date(2026, 10, 20), "Hadi Mansour", "payment", 250_00, "USD", {}),
    (date(2026, 10, 20), "Nadine Saida", "payment", 300_00, "USD", {}),
    (date(2026, 11, 5), "كريم حدّاد", "sale", 8_400_000, "LBP", {}),
    (date(2026, 11, 8), "Rana, old market", "payment", 300_00, "USD", {}),
    (date(2026, 11, 14), "Nadine Saida", "sale", 860_00, "USD", {"packs": 8}),
    (date(2026, 11, 22), "Nadine Saida", "return", 60_00, "USD", {}),
    (date(2026, 11, 24), "Maya Boutique", "sale", 960_00, "USD", {}),
    (date(2026, 11, 27), "كريم حدّاد", "sale", 420_00, "USD", {}),
    (date(2026, 12, 1), "Nadine Saida", "payment", 60_00, "USD", {}),
    (date(2026, 12, 1), "Ziad Tripoli", "sale", 1150_00, "USD", {}),
    (date(2026, 12, 2), "Samir", "sale", 120_00, "USD", {"paid": 50_00}),
    (date(2026, 12, 2), "Hadi Mansour", "payment", 140_00, "USD", {}),
]


def fixed_id(name):
    """The same id in each build, where the app draws one."""
    return uuid5(NAMESPACE_URL, f"screens/{name}")


class Page(HTMLParser):
    """Reads a page of the app into a tree. An element that is never closed stops the build, like any surprise here."""

    ALONE = {"br", "hr", "img", "input", "link", "meta"}

    def __init__(self, html):
        super().__init__()
        self.builder, self.open = ET.TreeBuilder(), []
        self.feed(html)
        self.close()
        if self.open:
            sys.exit(f"screens.py: <{self.open[-1]}> is never closed")
        self.root = self.builder.close()

    def handle_starttag(self, tag, attributes):
        self.builder.start(tag, {name: value or "" for name, value in attributes})
        if tag in self.ALONE:
            self.builder.end(tag)
        else:
            self.open.append(tag)

    def handle_startendtag(self, tag, attributes):
        self.handle_starttag(tag, attributes)
        if tag not in self.ALONE:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            sys.exit(f"screens.py: </{tag}> closes nothing, line {self.getpos()[0]}")
        self.builder.end(tag)

    def handle_data(self, data):
        if self.open:
            self.builder.data(data)


def one(tree, **wanted):
    """The only element with this word in an attribute, like id="waiting" or class_="owing"."""
    ((name, word),) = wanted.items()
    name = name.rstrip("_")
    found = [e for e in tree.iter() if word in e.get(name, "").split()]
    if len(found) != 1:
        sys.exit(
            f'screens.py: {len(found)} elements with {name}="{word}" in a page of the app, and not one. '
            "The app has changed: see what its scripts do now, and do the same here."
        )
    return found[0]


def drop(parent, child):
    """Take an element away, and keep the text that follows it."""
    place = list(parent).index(child)
    if place:
        parent[place - 1].tail = (parent[place - 1].tail or "") + (child.tail or "")
    else:
        parent.text = (parent.text or "") + (child.tail or "")
    parent.remove(child)


def fill_payment(page, amount):
    """The payment, open over the page of a customer, with a sum typed: tellDebt in queue.js."""
    account = one(page, name="account")
    account.set("open", "")
    who = one(account, class_="who")
    owing = one(account, class_="owing")
    for part in [one(account, class_="sums"), one(who, class_="note")]:
        part = copy.deepcopy(part)
        part.tail = ""
        owing.append(part)
    one(account, name="amount").set("value", amount)


def fill_sale(page, **typed):
    """A sale with its fields typed. All of them are in sight, so the line that would name them is not: sign in sale.js."""
    for name, value in typed.items():
        one(page, name=name).set("value", value)
    one(page, class_="above").set("class", "above gone")


def fill_offline(page, waiting):
    """No network, and entries that wait in the phone, the last one first: sayOffline, showWaiting and mark in queue.js."""
    del one(page, id="offline").attrib["hidden"]
    box = one(page, id="waiting")
    del box.attrib["hidden"]
    row, rows = box.find("template/li"), box.find("details/ul")
    for words in waiting:
        rows.append(copy.deepcopy(row))
        typed = one(rows[-1], class_="typed")
        for word in words:
            ET.SubElement(typed, "bdi").text = word
    box.find("details/summary//b").text = str(len(waiting))
    one(box, class_="last").text = ", ".join(waiting[0])
    tag = one(page, class_="unsent")[0]
    for name, *_ in waiting:
        account = next(e for e in page.iter("details") if e.get("data-name") == name)
        account.find("summary").append(copy.deepcopy(tag))


def clean(page, style):
    """Keep what is seen. No address, no token, nothing that a tap or a script could send.

    The scripts of the app stay out, except the one of the keypad, which measures the page to know if its keys have room.
    """
    root, head = page, page.find("head")
    root.set("class", "script")  # queue.js: the style of a page that has its scripts
    drawn = {use.get("href") for use in root.iter("use")}
    read = set(re.findall(r"\[(data-[\w-]+)", style))
    for parent in list(root.iter()):
        for child in list(parent):
            if (
                child.tag in ("script", "template", "link")
                or (child.tag == "meta" and child.get("name") != "viewport")
                or (child.tag == "input" and child.get("type") == "hidden")
                or (child.tag == "symbol" and f"#{child.get('id')}" not in drawn)
            ):
                drop(parent, child)
    for element in root.iter():
        for name in list(element.attrib):
            if (
                name in ("action", "autofocus", "method", "rel", "target")
                or (name == "href" and element.tag != "use")
                or (name.startswith("data-") and name not in read)
            ):
                del element.attrib[name]
    head.insert(0, ET.Element("meta", charset="utf-8"))
    ET.SubElement(head, "meta", name="robots", content="noindex")
    ET.SubElement(head, "link", rel="stylesheet", href="style.css")
    if any("keypad" in e.get("class", "").split() for e in root.iter()):
        ET.SubElement(head, "script", type="module", src="keypad.js")
    html = ET.tostring(root, encoding="unicode", method="html")
    return "<!doctype html>\n" + re.sub(r"\s*\n\s*", "\n", html) + "\n"


def for_a_screen(style):
    """The style of the app, with what a phone of the public page needs."""

    def change(old, new):
        nonlocal style
        if old not in style:
            sys.exit(
                f"screens.py: '{old}' is not in the style of the app any more. See for_a_screen()."
            )
        style = style.replace(old, new)

    # The app follows the phone, by day or by night. A screen also follows the button of the page, which sets data-theme.
    dark = re.findall(
        r"@media \(prefers-color-scheme: dark\) \{\s*:root \{[^{}]*\}\s*\}", style
    )
    if len(dark) != 1 or style.count("prefers-color-scheme") != 1:
        sys.exit(
            "screens.py: the colours of the night are not in one block "
            "'@media (prefers-color-scheme: dark) { :root { ... } }' of the style of the app any more. "
            "Without it, the button for day or night would not change the screens."
        )
    night = dark[0].split("{")[2].split("}")[0].rstrip()
    change(
        dark[0],
        dark[0].replace(":root", ":root:not([data-theme])")
        + '\n:root[data-theme="light"] { color-scheme: light; }'
        + f'\n:root[data-theme="dark"] {{\n    color-scheme: dark;{night}\n}}',
    )
    # The font may come late here: "optional" would leave the screen in another font.
    change("font-display: optional", "font-display: swap")
    # The strip that a phone with round corners keeps free. A browser on a computer says 0.
    change("env(safe-area-inset-bottom)", "20px")
    style = re.sub(r"\s*/\*.*?\*/", "", style, flags=re.DOTALL).lstrip()
    # A still screen has no scrollbar, and draws all its rows at once: also in a print, and before it is in sight.
    return (
        style
        + "html { scrollbar-width: none; }\n"
        + "* { content-visibility: visible !important; }\n"
    )


def start_app(data):
    """Start the app on an empty notebook in the folder `data`, whatever the settings of this machine are."""
    for name in list(os.environ):
        if name.startswith("SAYSOLD_"):
            del os.environ[name]
    os.environ |= {
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "SAYSOLD_DATA_DIR": data,
        "SAYSOLD_DEBUG": "1",
        "SAYSOLD_NAME": "Nour Textiles",
        "SAYSOLD_TIME_ZONE": "Asia/Beirut",
    }
    sys.path.insert(0, str(APP))

    import django
    from django.core.management import call_command

    django.setup()
    # A question comes with the status 422, and Django would warn about it.
    logging.getLogger("django.request").setLevel(logging.ERROR)
    call_command("migrate", verbosity=0)


def write_story():
    """Write the invented notebook. Returns the id of each customer, by name."""
    from book.models import Customer, Entry

    ids = {}
    for number, (day, name, kind, amount, currency, more) in enumerate(STORY):
        if name not in ids:
            ids[name] = fixed_id(name)
            # Only its presence shows: with a number, the page of a payment offers the statement. This one calls nobody.
            Customer.objects.create(id=ids[name], name=name, phone="no number")
        Entry.objects.create(
            id=fixed_id(number),
            customer_id=ids[name],
            kind=kind,
            amount=amount,
            currency=currency,
            day=day,
            **more,
        )
    return ids


def draw():
    """Every screen as a tree, by the name of its file, and the message that Nadine receives after her payment."""
    from django.contrib.auth import get_user_model
    from django.test import Client

    client = Client(SERVER_NAME="localhost")

    def show(address, sent=None, status=200):
        answer = (
            client.post(address, sent, follow=True)
            if sent
            else client.get(address, follow=True)
        )
        if answer.status_code != status:
            sys.exit(f"screens.py: {address} answers {answer.status_code}")
        return Page(answer.content.decode()).root

    def write(name, address, **sent):
        return show(address, {"id": fixed_id(name), "currency": "USD", **sent})

    client.force_login(get_user_model().objects.create_user("nour"))
    screens = {"first-day": show("/")}
    ids = write_story()
    hadi, nadine, rana = (
        ids[name] for name in ("Hadi Mansour", "Nadine Saida", "Rana, old market")
    )
    with patch("django.utils.timezone.now", return_value=BEFORE):
        screens["offline"] = show("/")
    fill_offline(
        screens["offline"],
        [("Maya Boutique", "$300", "On credit"), ("Samir", "$40", "Payment")],
    )
    screens["home"] = show("/")
    screens["customer"] = show(f"/customer/{nadine}/")
    screens["payment"] = copy.deepcopy(screens["customer"])
    fill_payment(screens["payment"], "340")
    screens["sale-customer"] = show("/sell/")
    screens["sale"] = show(f"/sell/?customer={hadi}")
    sale = {"packs": "10", "paid": "200", "amount": "750"}
    fill_sale(screens["sale"], **sale)
    screens["question"] = show(
        "/sell/",
        {"customer": rana, "amount": "50", "currency": "LBP", "pay": "credit"},
        status=422,
    )
    fill_sale(screens["question"])
    screens["saved-sale"] = write("sale", "/sell/", customer=hadi, pay="credit", **sale)
    screens["saved"] = write("payment", "/pay/", customer=nadine, amount="340")
    send = one(screens["saved"], class_="send")
    english = next(link for link in send.iter("a") if link.get("lang") == "en")
    message = parse_qs(urlsplit(english.get("href")).query)["text"][0]
    return screens, message


def write(folder):
    """Write every screen with its style, its font and its keypad in this folder, which is emptied first.

    Returns the message of the statement, for the page.
    """
    with (
        tempfile.TemporaryDirectory() as data,
        patch.dict(os.environ),
    ):
        start_app(data)
        with patch("django.utils.timezone.now", return_value=NOW):
            screens, message = draw()

        from django.db import connection

        connection.close()
    # Emptied first: a screen that the page does not show any more must not stay online.
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(STATIC / "fonts", folder / "fonts")
    shutil.copyfile(STATIC / "keypad.js", folder / "keypad.js")
    style = for_a_screen((STATIC / "style.css").read_text(encoding="utf-8"))
    (folder / "style.css").write_text(style, encoding="utf-8")
    for name, page in screens.items():
        (folder / f"{name}.html").write_text(clean(page, style), encoding="utf-8")
    return message
