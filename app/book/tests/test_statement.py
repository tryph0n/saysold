"""What a customer reads in WhatsApp, in the three writings, compared with the ledger."""

import random
import re
from datetime import date, timedelta
from unittest import mock
from urllib.parse import unquote
from uuid import UUID

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.utils.translation import gettext, override, pgettext

from book import statement
from book.amounts import read_amount, without_marks
from book.ledger import make_book
from book.models import Customer, Entry

TODAY = date(2026, 12, 26)
RATE = 89500
WRITINGS = ("ar", "ar-latn", "en")


def day(month, number, year=2026):
    return date(year, month, number)


@override_settings(SAYSOLD_NAME="Shop One")
class StatementTest(SimpleTestCase):
    maxDiff = None

    def setUp(self):
        self.customer = Customer(name="Hadi", phone="9613123456")
        self.entries = []
        clock = mock.patch.object(statement.timezone, "localdate", return_value=TODAY)
        clock.start()
        self.addCleanup(clock.stop)

    def write(self, kind, amount, currency="USD", on=TODAY, **more):
        entry = Entry(
            kind=kind,
            amount=amount,
            currency=currency,
            customer=self.customer,
            day=on,
            **more,
        )
        self.entries.append(entry)
        return entry

    def account(self):
        return make_book(self.entries)[0].get(self.customer.pk) or statement.NO_LINE

    def texts(self):
        """The three texts as they leave, by language."""
        links = statement.write_links(self.customer, self.account())
        self.assertEqual(
            {link["url"].partition("?text=")[0] for link in links},
            {"https://wa.me/9613123456"},
        )
        return {
            link["language"]: unquote(link["url"].partition("?text=")[2])
            for link in links
        }

    def assertReads(self, arabic, latin, english):
        """Without the invisible marks. They have their own test."""
        read = {
            language: without_marks(text).replace("\u00a0", " ")
            for language, text in self.texts().items()
        }
        for language, expected in zip(WRITINGS, (arabic, latin, english), strict=True):
            self.assertEqual(read[language], expected)

    def test_a_part_was_paid_today(self):
        self.write("sale", 51000, on=day(12, 6))
        self.write("payment", 11000)
        self.assertReads(
            "مرحبا Hadi،\nحسابك عند Shop One، 26/12\n\nوصلنا اليوم: $110\n\nالباقي عليك:\n6/12: $400 (من $510)\nالمجموع: $400\n\nشكرًا",
            "Mar7aba Hadi,\n7sebak 3and Shop One, 26/12\n\nWasalna lyom: $110\n\nEl be2e 3lek:\n6/12: $400 (men $510)\nEl majmou3: $400\n\nShukran",
            "Hello Hadi,\nYour account with Shop One, 26/12\n\nReceived today: $110\n\nStill to pay:\n6/12: $400 (of $510)\nTotal: $400\n\nThank you.",
        )

    def test_nothing_was_ever_received(self):
        self.write("sale", 51000, on=day(12, 6))
        self.assertReads(
            "مرحبا Hadi،\nحسابك عند Shop One، 26/12\n\nالباقي عليك:\n6/12: $510\nالمجموع: $510\n\nشكرًا",
            "Mar7aba Hadi,\n7sebak 3and Shop One, 26/12\n\nEl be2e 3lek:\n6/12: $510\nEl majmou3: $510\n\nShukran",
            "Hello Hadi,\nYour account with Shop One, 26/12\n\nStill to pay:\n6/12: $510\nTotal: $510\n\nThank you.",
        )

    def test_everything_is_paid(self):
        self.write("sale", 51000, on=day(12, 6))
        self.write("payment", 51000)
        self.assertReads(
            "مرحبا Hadi،\nحسابك عند Shop One، 26/12\n\nوصلنا اليوم: $510\nلا يوجد أي مبلغ متبقٍ عليك.\n\nشكرًا",
            "Mar7aba Hadi,\n7sebak 3and Shop One, 26/12\n\nWasalna lyom: $510\nMa be2e 3lek shi.\n\nShukran",
            "Hello Hadi,\nYour account with Shop One, 26/12\n\nReceived today: $510\nNothing left to pay.\n\nThank you.",
        )

    def test_more_than_everything_is_paid(self):
        self.write("sale", 51000, on=day(12, 6))
        self.write("payment", 53000)
        self.assertReads(
            "مرحبا Hadi،\nحسابك عند Shop One، 26/12\n\nوصلنا اليوم: $530\nلا يوجد أي مبلغ متبقٍ عليك.\nلك عندنا: $20\n\nشكرًا",
            "Mar7aba Hadi,\n7sebak 3and Shop One, 26/12\n\nWasalna lyom: $530\nMa be2e 3lek shi.\nElak 3anna: $20\n\nShukran",
            "Hello Hadi,\nYour account with Shop One, 26/12\n\nReceived today: $530\nNothing left to pay.\nIn your favour: $20\n\nThank you.",
        )

    def test_goods_brought_back_after_they_were_paid_were_not_paid_in_advance(self):
        sale = self.write("sale", 51000, on=day(12, 6))
        self.write("payment", 51000, on=day(12, 7))
        self.write("return", 6000, sale=sale.id)
        read = without_marks(self.texts()["en"])
        self.assertIn(
            "Received on 7/12: $510\nNothing left to pay.\nIn your favour: $60\n", read
        )
        self.assertNotIn("advance", read)

    def test_money_given_back_that_he_owes_again_says_so_on_its_line(self):
        self.write("payment", 2000, on=day(12, 20))
        self.write("refund", 5000)
        self.write("sale", 1000)
        for language, line in zip(
            WRITINGS,
            (
                "26/12: $30 (من $50) (أعدناه لك)",
                "26/12: $30 (men $50) (rajja3nelak yeh)",
                "26/12: $30 (of $50) (given back to you)",
            ),
            strict=True,
        ):
            read = without_marks(self.texts()[language])
            self.assertIn(
                f"\n{line}\n26/12: $10\n", read
            )  # and the sale has nothing beside it

    def test_what_is_paid_with_a_sale_beyond_this_sale_is_money_received(self):
        self.write("sale", 10000, on=day(12, 17))
        self.write("sale", 5000, paid=8000)
        for language, line in zip(
            WRITINGS,
            (
                "وصلنا اليوم: $30 (زيادة عن البيع)",
                "Wasalna lyom: $30 (ziyede 3an el be3a)",
                "Received today: $30 (on top of the sale)",
            ),
            strict=True,
        ):
            self.assertIn(f"\n\n{line}\n\n", without_marks(self.texts()[language]))
        self.assertIn(
            "\n17/12: $70 (of $100)\nTotal: $70\n", without_marks(self.texts()["en"])
        )
        self.write("payment", 1000)  # another money of the same day has its own line
        read = without_marks(self.texts()["en"])
        self.assertIn("Received today: $10\n", read)
        self.assertIn("Received today: $30 (on top of the sale)\n", read)

    def test_the_other_sum_of_what_is_paid_beyond_a_sale_is_only_for_the_other_debts(
        self,
    ):
        self.write(
            "sale", 5000, paid=895000 * 6, paid_currency="LBP", rate=RATE
        )  # $60 for a sale of $50
        self.assertIn(
            "Received today: LBP\u00a0895,000 (on top of the sale)\n",
            without_marks(self.texts()["en"]),
        )  # it waits
        self.write("sale", 10000, on=day(12, 17))
        self.assertIn(
            "Received today: LBP\u00a0895,000 (= $10) (on top of the sale)\n",
            without_marks(self.texts()["en"]),
        )

    def test_two_currencies_two_payments_the_same_day_and_a_debt_of_another_year(self):
        self.write("old", 8400000, "LBP", on=day(11, 21, 2025))
        self.write("sale", 51000, on=day(9, 14))
        # The first one pays the pounds: no other currency to speak of. The ids say which one counts first in the ledger.
        self.write("payment", 8400000, "LBP", on=day(12, 3), rate=RATE, id=UUID(int=1))
        self.write("payment", 895000, "LBP", on=day(12, 3), rate=RATE, id=UUID(int=2))
        self.write("sale", 2000000, "LBP", on=day(12, 5))
        self.assertReads(
            "مرحبا Hadi،\nحسابك عند Shop One، 26/12\n\nوصلنا بتاريخ 3/12: LBP 8,400,000\nوصلنا بتاريخ 3/12: LBP 895,000 (= $10)\n\n"
            "الباقي عليك:\n14/9: $500 (من $510)\n5/12: LBP 2,000,000\nالمجموع: $500\nالمجموع: LBP 2,000,000\n\nشكرًا",
            "Mar7aba Hadi,\n7sebak 3and Shop One, 26/12\n\nWasalna bi 3/12: LBP 8,400,000\nWasalna bi 3/12: LBP 895,000 (= $10)\n\n"
            "El be2e 3lek:\n14/9: $500 (men $510)\n5/12: LBP 2,000,000\nEl majmou3: $500\nEl majmou3: LBP 2,000,000\n\nShukran",
            "Hello Hadi,\nYour account with Shop One, 26/12\n\nReceived on 3/12: LBP 8,400,000\nReceived on 3/12: LBP 895,000 (= $10)\n\n"
            "Still to pay:\n14/9: $500 (of $510)\n5/12: LBP 2,000,000\nTotal: $500\nTotal: LBP 2,000,000\n\nThank you.",
        )
        self.entries.clear()
        self.write("old", 8400000, "LBP", on=day(11, 21, 2025))
        self.assertIn(
            "\n21/11/2025: LBP\u00a08,400,000\n", without_marks(self.texts()["en"])
        )

    def test_the_oldest_ten_then_how_many_more(self):
        for number in range(1, 14):
            self.write("sale", number * 100, on=day(10, number))
        for language, more in zip(
            WRITINGS, ("و3 غيرها", "w 3 ba3d", "and 3 more"), strict=True
        ):
            lines = without_marks(self.texts()[language]).split("\n")
            self.assertEqual(
                lines[4:14], [f"{number}/10: ${number}" for number in range(1, 11)]
            )
            self.assertEqual((lines[14], lines[15].split(": ")[1]), (more, "$91"))
        self.entries = self.entries[:10]
        self.assertNotIn("more", self.texts()["en"])

    def test_a_customer_with_nothing_in_the_book(self):
        self.assertReads(
            "مرحبا Hadi،\nحسابك عند Shop One، 26/12\n\nلا يوجد أي مبلغ متبقٍ عليك.\n\nشكرًا",
            "Mar7aba Hadi,\n7sebak 3and Shop One, 26/12\n\nMa be2e 3lek shi.\n\nShukran",
            "Hello Hadi,\nYour account with Shop One, 26/12\n\nNothing left to pay.\n\nThank you.",
        )

    def test_what_is_paid_for_a_sale_of_the_same_moment_is_not_money_received(self):
        """It has not lowered the other debts: "Received today: $960" would look forgotten."""
        self.write("old", 51000, on=day(9, 14))
        self.write("sale", 96000, paid=96000)
        self.write("sale", 18000, paid=5000)
        self.write("discount", 1000)
        read = without_marks(self.texts()["en"])
        self.assertNotIn("Received", read)
        self.assertIn(
            "\n14/9: $500 (of $510)\n26/12: $130 (of $180)\nTotal: $630\n", read
        )

    def test_a_cancelled_or_corrected_payment(self):
        self.write("sale", 51000, on=day(12, 6))
        self.write("payment", 2000, on=day(12, 7))
        payment = self.write("payment", 51000)
        self.write("payment", 11000, replaces=payment.id)
        self.assertIn(
            "Received today: $110\n\nStill to pay:\n6/12: $380 (of $510)",
            without_marks(self.texts()["en"]),
        )
        for replaces in (
            self.entries[-1].id,
            None,
        ):  # twice: the correction, then the payment itself
            self.write("cancel", 0, replaces=replaces or self.entries[-1].id)
        self.assertIn(
            "Received on 7/12: $20\n\nStill to pay:\n6/12: $490 (of $510)",
            without_marks(self.texts()["en"]),
        )

    def test_both_sums_only_when_the_money_has_paid_a_debt_in_the_other_currency(self):
        advance = self.write(
            "payment", 8950000, "LBP", on=day(12, 1)
        )  # before any debt: no rate was typed
        self.assertIn(
            "Received on 1/12: LBP\u00a08,950,000\n", without_marks(self.texts()["en"])
        )
        self.write("sale", 12000, on=day(12, 3), rate=RATE)
        self.assertIn(
            "Received on 1/12: LBP\u00a08,950,000 (= $100)\n",
            without_marks(self.texts()["en"]),
        )
        self.assertIn("\n3/12: $20 (of $120)\n", without_marks(self.texts()["en"]))
        self.entries.remove(advance)
        self.write("sale", 895000, "LBP", on=day(12, 2))
        self.write(
            "payment", 3000
        )  # the older debt first: ten dollars of it are for the pounds
        self.assertIn(
            "Received today: $30 (= LBP\u00a02,685,000)\n",
            without_marks(self.texts()["en"]),
        )

    def test_just_after_midnight_the_phone_is_one_day_ahead_of_the_server(self):
        self.write("sale", 51000, on=day(12, 6))
        self.write("payment", 11000, on=day(12, 27))
        self.assertIn(
            "Your account with Shop One, 27/12\n\nReceived today: $110\n",
            without_marks(self.texts()["en"]),
        )

    def test_the_sums_are_those_of_the_ledger_in_random_books(self):
        days = r"\d+/\d+(?:/\d+)?"
        for seed in range(200):
            draw = random.Random(seed)
            self.entries.clear()
            for _ in range(draw.randint(1, 16)):
                kind = draw.choice(
                    [
                        "sale",
                        "sale",
                        "old",
                        "payment",
                        "payment",
                        "return",
                        "refund",
                        "discount",
                    ]
                )
                currency, unit = draw.choice([("USD", 1), ("USD", 1), ("LBP", 895)])
                paid, paid_unit = draw.choice([("USD", 1), ("LBP", 895)])
                more = (
                    {"paid": draw.randint(0, 120000) * paid_unit, "paid_currency": paid}
                    if kind == "sale"
                    else {}
                )
                self.write(
                    kind,
                    draw.randint(1, 90000) * unit,
                    currency,
                    on=TODAY - timedelta(days=draw.randint(0, 500)),
                    rate=draw.choice([None, RATE]),
                    id=UUID(int=draw.getrandbits(128)),
                    **more,
                )
            account = self.account()
            for language, text in self.texts().items():
                with self.subTest(seed=seed, language=language), override(language):
                    text = without_marks(text)

                    def sums(pattern):
                        """What the text says at this place, read again as numbers."""
                        found = re.findall(
                            pattern.replace("SUM", r"(\$|LBP\u00a0)([\d,.]+)"),
                            text,  # noqa: B023 - called inside this turn
                            re.M,
                        )
                        currencies = {"$": "USD", "LBP\u00a0": "LBP"}
                        return [
                            (currencies[sign], read_amount(typed, currencies[sign]))
                            for sign, typed in found
                        ]

                    def words(sentence):
                        return "^" + re.escape(
                            pgettext("statement", sentence)
                            % {"sum": "SUM", "day": "DAY"}
                        ).replace("DAY", days)

                    self.assertEqual(
                        sums(f"^{days}: SUM"),
                        [
                            (line.record.currency, line.left)
                            for line in account.unpaid[:10]
                        ],
                    )
                    self.assertEqual(
                        sums(words("Total: %(sum)s") + "$"),
                        [(c, left) for c, left in account.owes.items() if left],
                    )
                    self.assertEqual(
                        sums(words("In your favour: %(sum)s") + "$"),
                        [(c, left) for c, left in account.advance.items() if left],
                    )
                    received = sums(words("Received today: %(sum)s")) + sums(
                        words("Received on %(day)s: %(sum)s")
                    )
                    money = [
                        (line.record.day, line.record.currency, line.record.amount)
                        if line.record.kind == "payment"
                        else (line.record.day, line.record.paid_currency, line.beyond)
                        for line in reversed(account.lines)
                        if line.record.kind == "payment" or line.beyond
                    ]
                    self.assertEqual(
                        received,
                        [
                            (currency, amount)
                            for on, currency, amount in money
                            if on == money[-1][0]
                        ],
                    )
                    nothing = "Nothing left to pay."  # apart, or makemessages would find it here too
                    self.assertEqual(
                        pgettext("statement", nothing) in text,
                        not any(account.owes.values()),
                    )

    def test_the_invisible_marks_that_keep_the_order_of_the_words(self):
        self.customer.name = "Rana (old market)"
        self.write("sale", 51000, on=day(9, 14))
        self.write("payment", 895000, "LBP", rate=RATE)
        texts = self.texts()
        for language, side in [
            ("ar", "\u200f"),
            ("ar-latn", "\u200e"),
            ("en", "\u200e"),
        ]:
            self.assertIn(
                f"\n{side}14/9: \u2068$500\u2069 (", texts[language]
            )  # a line without any word: its side is said
            self.assertIn("\u2068Rana (old market)\u2069", texts[language])
            self.assertIn("\u2068Shop One\u2069", texts[language])
            self.assertIn("\u2068LBP\u00a0895,000 (= $10)\u2069", texts[language])
            self.assertFalse(
                re.search("[٠-٩۰-۹]", texts[language])
            )  # digits 0 to 9, on every phone


class WordingTest(SimpleTestCase):
    """A sentence without a translation would leave in English, or in Arabic letters among the Latin ones.

    gettext reads
    `ar` when `ar_Latn` has nothing. So this reads each catalogue, and not only what Django makes of it.
    """

    in_the_code = set(
        re.findall(
            r'pgettext\("statement", "(.+?)"\)',
            open(statement.__file__, encoding="utf-8").read(),
        )
    )

    def catalogue(self, locale):
        text = (
            settings.LOCALE_PATHS[0] / locale / "LC_MESSAGES" / "django.po"
        ).read_text(encoding="utf-8")
        return dict(
            re.findall(
                r'^msgctxt "statement"\nmsgid "(.+)"\nmsgstr "(.*)"$', text, re.M
            )
        )

    def test_every_sentence_is_translated_and_compiled(self):
        self.assertEqual(len(self.in_the_code), 13)
        for language, locale in [("ar", "ar"), ("ar-latn", "ar_Latn")]:
            catalogue = self.catalogue(locale)
            self.assertEqual(set(catalogue), self.in_the_code, "run makemessages")
            for sentence, translated in catalogue.items():
                with self.subTest(sentence, locale=locale), override(language):
                    self.assertTrue(translated)
                    self.assertEqual(
                        bool(re.search("[ء-ي]", translated)),
                        locale == "ar",
                        "the wrong alphabet",
                    )
                    self.assertEqual(
                        sorted(re.findall(r"%\(\w+\)s", translated)),
                        sorted(re.findall(r"%\(\w+\)s", sentence)),
                    )
                    self.assertEqual(
                        pgettext("statement", sentence),
                        translated,
                        "run compilemessages",
                    )

    def test_these_words_are_not_those_of_the_screens(self):
        for language in ("ar", "ar-latn"):
            with override(language):
                self.assertEqual(
                    {gettext(sentence) for sentence in self.in_the_code},
                    self.in_the_code,
                )
