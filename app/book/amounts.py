"""Reads the sums and phone numbers people type, and shows sums and days always the same way."""

import re
import unicodedata
from datetime import date

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from .ledger import convert

LARGEST = 10**13
# 1500 or 1,500 or 1 500 000, then cents if any. In Python, \d and int() know the Arabic digits too.
SUM = re.compile(
    r"(?P<whole>\d{1,3}(?:(?P<mark>[., ])\d{3})(?:(?P=mark)\d{3})*|\d+)(?:(?P<point>[.,])(?P<cents>\d{1,2}))?"
)
# The other thousands marks become a space. The Arabic decimal mark and comma become ours.
MARKS = str.maketrans(
    {
        "\u00a0": " ",
        "\u202f": " ",
        "'": " ",
        "\u066c": " ",
        "\u066b": ".",
        "\u060c": ",",
    }
)


def without_marks(text: str) -> str:
    """WhatsApp and the contacts of a phone put invisible marks around what is copied."""
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def read_amount(text: str, currency: str) -> int:
    """'1.500' and '1,500' are fifteen hundred, '1500.5' has cents. ValueError when in doubt."""
    seen = without_marks(text)
    found = SUM.fullmatch(seen.translate(MARKS).strip())
    if re.search(
        r"\u066b\d{3}", seen
    ):  # a decimal mark, then three digits as after a thousands mark
        raise ValueError(text)
    if not found or (
        found["mark"]
        and (found["mark"] == found["point"] or int(found["whole"][0]) == 0)
    ):
        raise ValueError(text)
    whole = int(re.sub(r"[., ]", "", found["whole"]))
    cents = int((found["cents"] or "0").ljust(2, "0"))
    if currency == "LBP" and cents:
        raise ValueError(
            text
        )  # nobody uses the cents of the pound: 1.5 may be a million and a half
    amount = whole if currency == "LBP" else whole * 100 + cents
    if not 0 < amount <= LARGEST:
        raise ValueError(text)
    return amount


def plain_amount(amount: int, currency: str) -> str:
    """1,500 or 1,500.50: as it goes back into a field."""
    if currency == "LBP":
        return f"{amount:,}"
    return f"{amount // 100:,}" + (f".{amount % 100:02}" if amount % 100 else "")


def show_amount(amount: int, currency: str) -> str:
    return ("$" if currency == "USD" else "LBP\u00a0") + plain_amount(amount, currency)


def show_sums(sums: dict[str, int]) -> str:
    """$100, or $100 and LBP 8,900,000: side by side, never added."""
    shown = [show_amount(left, currency) for currency, left in sums.items() if left]
    if len(shown) == 2:
        return _("%(dollars)s and %(pounds)s") % {
            "dollars": shown[0],
            "pounds": shown[1],
        }
    return "".join(shown)


def show_worth(amount: int, currency: str, rate: int) -> str:
    """The same sum in the other currency."""
    other = "LBP" if currency == "USD" else "USD"
    return show_amount(convert(amount, currency, other, rate), other)


def show_day(day: date) -> str:
    """14 Sep, and the year only when it is not this one."""
    return date_format(day, "j M" if day.year == timezone.localdate().year else "j M Y")


def read_phone(text: str, country_code: str) -> str:
    """The international number without +, as WhatsApp wants it: 03 123 456 gives 9613123456."""
    text = without_marks(text).strip()
    digits = "".join(str(int(c)) for c in text if c.isdecimal())
    if digits.startswith("00"):
        return digits[2:]
    if (
        not digits
        or text.startswith("+")
        or (digits.startswith(country_code) and len(digits) > 9)
    ):
        return digits
    return country_code + digits.removeprefix("0")
