"""Reads the sums and phone numbers people type, and shows sums and days always the same way."""

import re
import unicodedata
from collections.abc import Callable
from datetime import date

import phonenumbers
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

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


# From this number of signs, a sum may be too wide for a narrow screen: see --share in style.css. The same in queue.js.
LENGTHS = {
    "longest": len("100,000,000,000"),
    "longer": len("1,000,000,000"),
    "long": len("100,000,000"),
}


def length_of(shown: str) -> str:
    """The class of a long sum, with or without its currency. Nothing for a usual one."""
    signs = len(shown.lstrip("$LBP\u00a0"))
    return next((name for name, least in LENGTHS.items() if signs >= least), "")


def show_sums(
    sums: dict[str, int], show: Callable[[int, str], str] = show_amount
) -> str:
    """$100, or $100 and LBP 8,900,000: side by side, never added."""
    shown = [show(left, currency) for currency, left in sums.items() if left]
    if len(shown) == 2:
        return _("%(dollars)s and %(pounds)s") % {
            "dollars": shown[0],
            "pounds": shown[1],
        }
    return "".join(shown)


def _with_year(day: date, form: str) -> str:
    """The year only when it is not this one."""
    return date_format(
        day, form if day.year == timezone.localdate().year else f"{form} Y"
    )


def show_day(day: date) -> str:
    """14 Sep, or 14 Sep 2025."""
    return _with_year(day, "j M")


def show_long_day(day: date) -> str:
    """14 September, or 14 September 2025."""
    return _with_year(day, "j F")


def show_month(day: date) -> str:
    """September, or September 2025."""
    return _with_year(day, "F")


def read_phone(text: str, country_code: str) -> str:
    """The international number without +, as WhatsApp wants it: 03 123 456 gives 9613123456.

    The rule for a zero in front, or one in brackets, differs by country, so the library of
    numbering plans reads the number, and a number without a country code belongs to
    `country_code`. A number is complete when its length is possible in its country, with its area
    code: a length that works only inside one area is refused, and a range that is too new for the
    library is not.

    Raises:
        ValueError: The text is not a complete number. An empty text gives an empty number.
    """
    text = without_marks(text).strip()
    if not text:
        return ""
    if text.startswith("00"):  # the way out of a country is not 00 in every country
        text = "+" + text[2:]
    try:
        number = phonenumbers.parse(
            text, phonenumbers.region_code_for_country_code(int(country_code))
        )
    except phonenumbers.NumberParseException as error:
        raise ValueError(text) from error
    # Not is_possible_number: it also accepts a length that works only inside one area (+963 1234567).
    if (
        phonenumbers.is_possible_number_with_reason(number)
        != phonenumbers.ValidationResult.IS_POSSIBLE
    ):
        raise ValueError(text)
    return phonenumbers.format_number(
        number, phonenumbers.PhoneNumberFormat.E164
    ).removeprefix("+")
