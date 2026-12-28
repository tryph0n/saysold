"""When are two names the same name? The phone asks itself the same question, with plain() in queue.js.

Both sides follow the same rule, and the tests of both read the same table, tests/names.py: a phone that says
"new customer" when the server says "known", or the other way round, puts money in the wrong account.
"""

import unicodedata

LETTERS = str.maketrans(
    {
        "ة": "ه",
        "ى": "ي",
        "ی": "ي",
        "ک": "ك",
        "\u0640": None,
    }  # the last one only makes an Arabic word longer
    | {chr(zero + digit): str(digit) for zero in (0x660, 0x6F0) for digit in range(10)}
)


def plain(name: str) -> str:
    """Without capitals, accents, spaces and invisible marks: فاطمة and فاطمه, Élie and ELIE, Abu Ali and Abuali."""
    kinds = (
        (letter, unicodedata.category(letter))
        for letter in unicodedata.normalize("NFKD", name)
    )
    kept = "".join(
        letter
        for letter, kind in kinds
        if kind[0] not in "MZ" and kind not in ("Cc", "Cf")
    )
    return kept.translate(LETTERS).lower()
