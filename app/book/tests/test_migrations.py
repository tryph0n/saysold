"""The migration that takes the rate and the second currency out of a book, and the way back."""

from uuid import UUID

from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import TransactionTestCase

from book.ledger import make_book

KARIM = UUID(int=1)
BEFORE, AFTER = "0001", "0002"


class RemoveRateTest(TransactionTestCase):
    """Not a TestCase: SQLite changes no table inside the transaction of a test."""

    def setUp(self):
        self.addCleanup(call_command, "migrate", "book", verbosity=0)
        self.migrate(BEFORE)
        apps = MigrationLoader(connection).project_state(("book", "0001_initial")).apps
        self.entries = apps.get_model("book", "Entry").objects
        # Before the way forward, which a rate would stop for the tests that come next.
        self.addCleanup(lambda: self.entries.all().delete())
        apps.get_model("book", "Customer").objects.create(id=KARIM, name="Karim")

    def migrate(self, name):
        call_command("migrate", "book", name, verbosity=0)

    def write(self, **fields):
        return self.entries.create(customer_id=KARIM, day="2026-01-01", **fields)

    def whole_book(self):
        """Each table with its rows, and which migrations it has had, as SQL."""
        return [*connection.connection.iterdump()]

    def test_a_book_with_no_rate_keeps_its_sums_and_can_go_back(self):
        self.write(kind="sale", amount=18000, paid=5000)
        self.write(
            kind="sale",
            amount=8950000,
            currency="LBP",
            paid=950000,
            paid_currency="LBP",
        )
        # Nothing paid at once: the page left $ there.
        self.write(kind="sale", amount=500000, currency="LBP", paid_currency="USD")
        self.write(kind="payment", amount=1000)

        self.migrate(AFTER)
        account = make_book(self.entries.defer("rate", "paid_currency"))[KARIM]
        self.assertEqual(account.owes, {"USD": 12000, "LBP": 8500000})
        self.assertEqual(account.advance, {"USD": 0, "LBP": 0})

        self.migrate(BEFORE)
        self.assertEqual(
            [*self.entries.values_list("amount", "paid", "paid_currency", "rate")],
            [
                (18000, 5000, "USD", None),
                (8950000, 950000, "LBP", None),
                (500000, 0, "LBP", None),
                (1000, 0, "USD", None),
            ],
        )

    def test_a_rate_or_a_part_paid_in_another_currency_stops_it_and_changes_nothing(
        self,
    ):
        for reason, first in [
            (
                "an entry holds a rate",
                {
                    "kind": "payment",
                    "amount": 4475000,
                    "currency": "LBP",
                    "rate": 89500,
                },
            ),
            (
                "a part paid in another currency",
                {
                    "kind": "sale",
                    "amount": 18000,
                    "paid": 895000,
                    "paid_currency": "LBP",
                },
            ),
        ]:
            with self.subTest(reason):
                self.entries.all().delete()
                entry = self.write(**first)
                # Corrected since, and "Undo" would bring the first version back.
                self.write(kind=entry.kind, amount=5000, replaces=entry.id)
                before = self.whole_book()
                with self.assertRaisesRegex(
                    CommandError, f"(?s){reason}.*Delete.*Try it"
                ):
                    self.migrate(AFTER)
                self.assertEqual(self.whole_book(), before)
