"""The cases of the plan that concern customers. No database: the lines are built here and only read."""

import random
from datetime import date, timedelta
from uuid import UUID

from django.test import SimpleTestCase

from book.ledger import (
    CURRENCIES,
    DEBTS,
    NO_LINE,
    make_book,
    most_to_bring_back,
    pays_beside_a_debt,
    without_line,
)
from book.models import Entry

KARIM, OTHER_KARIM = UUID(int=1), UUID(int=2)


class Notebook:
    def __init__(self):
        self.entries = []

    def write(self, kind, amount=0, currency="USD", customer=KARIM, day=1, **more):
        """`day` counts from 1 January 2026. Returns the entry, to correct it or to link something to it."""
        entry = Entry(
            kind=kind,
            amount=amount,
            currency=currency,
            customer_id=customer,
            day=date(2026, 1, 1) + timedelta(days=day),
            **more,
        )
        self.entries.append(entry)
        return entry

    def correct(self, entry, kind=None, amount=0, currency="USD", **more):
        return self.write(
            kind or entry.kind, amount, currency, replaces=entry.id, **more
        )

    def cancel(self, entry):
        return self.correct(entry, "cancel")


class LedgerTest(SimpleTestCase):
    def setUp(self):
        self.book = Notebook()
        self.write, self.correct, self.cancel = (
            self.book.write,
            self.book.correct,
            self.book.cancel,
        )

    def account(self, customer=KARIM):
        return make_book(self.book.entries).get(customer, NO_LINE)

    def assertAccount(self, usd=0, lbp=0, advance_usd=0, advance_lbp=0, customer=KARIM):
        account = self.account(customer)
        self.assertEqual(account.owes, {"USD": usd, "LBP": lbp}, "what he owes")
        self.assertEqual(
            account.advance, {"USD": advance_usd, "LBP": advance_lbp}, "his advance"
        )

    def assertMoneyAddsUp(self, account):
        used = dict.fromkeys((line.root for line in account.lines), 0)
        for line in account.lines:
            for share in line.paid_by:
                used[share.source.root] += share.amount
        advance = dict.fromkeys(CURRENCIES, 0)
        for line in account.lines:
            entry = line.record
            advance[entry.currency] += line.unused
            if entry.kind in DEBTS:
                paid = sum(share.amount for share in line.paid_by)
                self.assertEqual(paid + line.left, entry.amount, "paid and left")
            brought = entry.paid if entry.kind in DEBTS else entry.amount
            if entry.kind == "discount":
                self.assertLessEqual(used[line.root], brought, "a discount")
                self.assertEqual(line.unused, 0, "a discount never waits")
            else:
                self.assertEqual(used[line.root] + line.unused, brought, "money")
        self.assertEqual(advance, account.advance, "what waits is the advance")

    def sums_of(self, account):
        """All that settling writes on the lines."""
        return {
            line.root: (
                line.left,
                line.beyond,
                line.unused,
                [(share.source.root, share.amount) for share in line.paid_by],
            )
            for line in account.lines
        }

    def test_a_sale_on_credit_is_owed(self):
        self.write("sale", 18000)
        self.assertAccount(usd=18000)

    def test_part_payments_in_dollars_then_in_pounds(self):
        self.write("sale", 18000)
        self.write("sale", 8950000, "LBP")
        self.write("payment", 5000)
        self.write("payment", 4475000, "LBP")
        self.assertAccount(usd=13000, lbp=4475000)

    def test_a_pack_brought_back_lowers_the_debt_of_its_sale(self):
        sale = self.write("sale", 18000, day=2)
        self.write("sale", 10000, day=1)
        self.write("return", 6000, day=3, sale=sale.id)
        lines = make_book(self.book.entries)[KARIM].lines
        self.assertEqual([line.left for line in lines], [0, 12000, 10000])

    def test_a_return_without_a_known_sale_lowers_the_oldest_debt_or_waits_as_an_advance(
        self,
    ):
        self.write("return", 6000, day=3)
        self.assertAccount(advance_usd=6000)
        self.write("old", 10000, day=1)
        self.assertAccount(usd=4000)

    def test_a_correction_of_a_correction_then_cancelling_back_step_by_step(self):
        sale = self.write("sale", 30000, paid=10000)
        first = self.correct(sale, amount=28000, paid=10000)
        second = self.correct(first, amount=29000, paid=10000)
        self.assertAccount(usd=19000)
        once = self.cancel(second)
        self.assertAccount(usd=18000)
        twice = self.cancel(once)
        self.assertAccount(usd=20000)
        self.cancel(twice)
        self.assertAccount()

    def test_a_sale_written_in_dollars_that_was_in_pounds(self):
        sale = self.write("sale", 18000)
        self.write("payment", 5000)
        self.correct(sale, amount=16110000, currency="LBP")
        self.assertAccount(lbp=16110000, advance_usd=5000)

    def test_a_paid_sale_corrected_to_less_leaves_an_advance(self):
        sale = self.write("sale", 18000, paid=18000)
        self.assertAccount()
        self.correct(sale, amount=17000, paid=18000)
        self.assertAccount(advance_usd=1000)

    def test_an_advance_is_apart_and_giving_it_back_clears_it(self):
        self.write("sale", 8000)
        payment = self.write("payment", 10000)
        self.assertAccount(advance_usd=2000)
        self.write("refund", 2000)
        self.assertAccount()
        self.correct(payment, amount=9000)  # we gave back too much
        self.assertAccount(usd=1000)

    def test_an_advance_given_back_does_not_pay_for_a_sale_of_the_same_day(self):
        for refund, sale in [(1, 2), (2, 1)]:  # whichever id comes first
            self.book.entries.clear()
            self.write("payment", 2000, day=1)
            self.write("sale", 3000, day=2, id=UUID(int=sale))
            self.write("refund", 2000, day=2, id=UUID(int=refund))
            # The sum is $30 in the wrong order too: what tells is the line that is open.
            unpaid = [(line.record.kind, line.left) for line in self.account().unpaid]
            self.assertEqual(unpaid, [("sale", 3000)])

    def test_an_advance_pays_the_next_sale(self):
        self.write("payment", 10000, day=1)
        self.write("sale", 15000, day=2)
        self.assertAccount(usd=5000)

    def test_settling_the_rest_after_a_payment_in_pounds(self):
        self.write("sale", 8950000, "LBP")
        payment = self.write("payment", 8900000, "LBP")
        self.assertAccount(lbp=50000)
        self.write("discount", 50000, "LBP")
        self.assertAccount()
        # he had paid everything: a discount never becomes an advance
        self.correct(payment, amount=8950000, currency="LBP")
        self.assertAccount()

    def test_settling_one_currency_leaves_the_older_debt_in_the_other_one_alone(self):
        self.write("sale", 4475000, "LBP", day=1)
        self.write("sale", 2000, day=2)
        self.write("discount", 5000, day=3)  # more than the debt: the rest is dropped
        self.assertAccount(lbp=4475000)

    def test_a_sale_moved_to_another_customer_takes_its_money_and_its_returns_along(
        self,
    ):
        sale = self.write("sale", 30000, paid=10000, day=1)
        self.write("return", 5000, sale=sale.id, day=2)
        self.write("payment", 2000, day=3)
        self.assertAccount(usd=13000)
        moved = self.correct(sale, amount=30000, paid=10000, customer=OTHER_KARIM)
        self.assertAccount(usd=15000, customer=OTHER_KARIM)
        self.assertAccount(advance_usd=2000)  # a later payment does not move by itself
        self.cancel(moved)
        self.assertAccount(customer=OTHER_KARIM)
        self.assertAccount(usd=13000)

    def test_a_payment_moved_to_another_customer_counts_there_until_it_is_undone(self):
        self.write("sale", 10000)
        self.write("sale", 7000, customer=OTHER_KARIM)
        payment = self.write("payment", 4000)
        moved = self.correct(payment, amount=4000, customer=OTHER_KARIM)
        self.assertAccount(usd=10000)
        self.assertAccount(usd=3000, customer=OTHER_KARIM)
        self.cancel(moved)
        self.assertAccount(usd=6000)
        self.assertAccount(usd=7000, customer=OTHER_KARIM)

    def test_a_return_leaves_with_its_cancelled_sale(self):
        sale = self.write("sale", 18000)
        self.write("return", 6000, sale=sale.id)
        self.cancel(sale)
        self.assertAccount()

    def test_an_old_debt_is_the_first_one_paid_even_when_written_last(self):
        self.write("sale", 10000, day=60)
        self.write("payment", 50000, day=70)
        self.write("old", 75000, day=1)
        account = make_book(self.book.entries)[KARIM]
        self.assertEqual(account.since, date(2026, 1, 2))
        self.assertEqual(account.owes["USD"], 35000)

    def test_a_sum_never_changes_what_is_owed_in_the_other_currency(self):
        pounds = ("old", 4475000, "LBP")  # the older debt, when there is one
        for name, lines, expected in [
            (
                "a payment beside an older debt",
                [pounds, ("old", 10000), ("payment", 10000)],
                {"lbp": 4475000},
            ),
            (
                "a payment larger than the debt",
                [pounds, ("old", 5000), ("payment", 10000)],
                {"lbp": 4475000, "advance_usd": 5000},
            ),
            (
                "a payment after the pounds are paid",
                [pounds, ("payment", 4475000, "LBP"), ("payment", 5000)],
                {"advance_usd": 5000},
            ),
            (
                "a payment with no debt in its currency",
                [("old", 10000), ("payment", 4475000, "LBP")],
                {"usd": 10000, "advance_lbp": 4475000},
            ),
            (
                "a sale after an advance",
                [("payment", 5000), ("sale", 4475000, "LBP")],
                {"lbp": 4475000, "advance_usd": 5000},
            ),
        ]:
            with self.subTest(name):
                self.book.entries.clear()
                for day, line in enumerate(lines, start=1):
                    self.write(*line, day=day)
                self.assertAccount(**expected)

    def test_a_currency_is_the_only_one_owed_when_nothing_is_owed_in_the_other(self):
        for debts, expected in [
            ([], ""),
            ([(10000, "USD")], "USD"),
            ([(4475000, "LBP")], "LBP"),
            ([(10000, "USD"), (4475000, "LBP")], ""),
        ]:
            with self.subTest(debts):
                self.book.entries.clear()
                for amount, currency in debts:
                    self.write("old", amount, currency)
                self.assertEqual(self.account().owes_only, expected)

    def test_goods_of_a_paid_sale_do_not_lower_a_debt_in_the_other_currency(self):
        self.write("old", 4475000, "LBP", day=1)
        sale = self.write("sale", 10000, paid=10000, day=2)
        self.write("return", 3000, sale=sale.id, day=3)
        self.assertAccount(lbp=4475000, advance_usd=3000)

    def test_a_return_stays_in_its_currency_when_its_sale_is_corrected_to_the_other_one(
        self,
    ):
        sale = self.write("sale", 18000, day=1)
        self.write("return", 3000, sale=sale.id, day=2)
        self.correct(sale, amount=16110000, currency="LBP", day=1)
        self.assertAccount(lbp=16110000, advance_usd=3000)

    def test_each_debt_names_the_lines_that_paid_it_and_each_line_keeps_what_it_did_not_use(
        self,
    ):
        for name, lines, paid_by, unused in [
            (
                "a payment that covers two sales",
                {
                    "first": ("sale", 3000),
                    "second": ("sale", 4000),
                    "payment": ("payment", 5000),
                },
                {"first": [("payment", 3000)], "second": [("payment", 2000)]},
                {},
            ),
            (
                "a part paid at once that is more than its sale",
                {"old": ("old", 10000), "sale": ("sale", 5000, 8000)},
                {"old": [("sale", 3000)], "sale": [("sale", 5000)]},
                {},
            ),
            (
                "an advance that pays a later sale, the oldest money first",
                {
                    "payment": ("payment", 2000),
                    "return": ("return", 3000),
                    "sale": ("sale", 4000),
                },
                {"sale": [("payment", 2000), ("return", 2000)]},
                {"return": 1000},
            ),
            (
                "an advance that is given back",
                {
                    "sale": ("sale", 1000, 6000),
                    "refund": ("refund", 5000),
                },
                {"sale": [("sale", 1000)], "refund": [("sale", 5000)]},
                {},
            ),
            (
                "a discount that is more than the debt",
                {"sale": ("sale", 2000), "discount": ("discount", 5000)},
                {"sale": [("discount", 2000)]},
                {},
            ),
        ]:
            with self.subTest(name):
                self.book.entries.clear()
                names = {}
                for day, (label, (kind, amount, *paid)) in enumerate(lines.items()):
                    entry = self.write(kind, amount, day=day, paid=sum(paid))
                    names[entry.id] = label
                account = self.account()
                self.assertEqual(
                    {
                        names[line.root]: [
                            (names[share.source.root], share.amount)
                            for share in line.paid_by
                        ]
                        for line in account.lines
                        if line.paid_by
                    },
                    paid_by,
                )
                self.assertEqual(
                    {names[x.root]: x.unused for x in account.lines if x.unused},
                    unused,
                )

    def test_what_is_left_to_pay_comes_first_the_oldest_at_the_top_then_what_is_paid(
        self,
    ):
        for name, day, *line in [
            ("paid long ago", 1, "sale", 1000, "USD"),
            ("paid later", 2, "old", 2000000, "LBP"),
            ("half paid", 3, "sale", 3000, "USD"),
            ("not paid, in pounds", 4, "sale", 4000000, "LBP"),
            ("not paid", 5, "sale", 5000, "USD"),
            (None, 6, "payment", 2500, "USD"),
            (None, 6, "payment", 2000000, "LBP"),
        ]:
            self.write(*line, day=day, model=name or "")
        self.assertEqual(
            [line.record.model for line in self.account().debts],
            [
                "half paid",
                "not paid, in pounds",
                "not paid",
                "paid later",
                "paid long ago",
            ],
        )

    def test_what_paid_no_debt_waits_or_did_nothing_each_currency_apart(self):
        self.write("discount", 900, day=1)  # nothing was owed
        self.write("sale", 1000, paid=1600, day=2)
        self.write("discount", 700000, "LBP", day=3)
        self.write("payment", 5000, day=4)
        self.write("sale", 2000, day=5)
        self.write("return", 300, day=6)
        self.write("payment", 8000000, "LBP", day=7)
        self.write("old", 500000, "LBP", day=8)
        self.write("discount", 100, day=9)
        account = self.account()
        waiting, idle = (
            {
                currency: [
                    (share.source.record.kind, share.amount, share.is_part)
                    for share in shares
                ]
                for currency, shares in by_currency.items()
            }
            for by_currency in (account.waiting, account.idle)
        )
        self.assertEqual(
            waiting,
            {
                "USD": [("payment", 3600, True), ("return", 300, False)],
                "LBP": [("payment", 7500000, True)],
            },
        )
        self.assertEqual(
            idle,
            {
                "USD": [("discount", 900, False), ("discount", 100, False)],
                "LBP": [("discount", 700000, False)],
            },
        )

    def test_a_discount_that_was_more_than_the_debt_is_no_part_of_another_sum(self):
        self.write("sale", 2000, day=1)
        self.write("discount", 5000, day=2)
        [sale] = self.account().debts
        self.assertEqual(
            [(share.amount, share.is_part) for share in sale.paid_by], [(2000, False)]
        )

    def random_book(self, draw, kinds):
        """The entries of one customer, in any order, then what cancels some of them."""
        book, sales = Notebook(), []
        for _ in range(draw.randint(1, 14)):
            kind, currency = draw.choice(kinds), draw.choice(CURRENCIES)
            amount = draw.randint(1, 50000)
            entry = book.write(
                kind,
                amount,
                currency,
                day=draw.randint(1, 9),
                # up to twice the sale: what is more goes to the other debts
                paid=draw.randint(0, 2 * amount) if kind == "sale" else 0,
                sale=draw.choice([None, *sales]) if kind == "return" else None,
                id=UUID(int=draw.getrandbits(128)),
            )
            if kind == "sale":
                sales.append(entry.id)
        cancelled = {sale for sale in sales if draw.random() < 0.3}
        return book.entries, cancelled

    def book_of(self, entries, cancelled):
        """A cancellation comes after its entry, whatever the order of the others."""
        cancels = [
            Entry(kind="cancel", customer_id=KARIM, replaces=sale) for sale in cancelled
        ]
        return make_book([*entries, *cancels]).get(KARIM, NO_LINE)

    def test_random_books_lose_no_money_in_either_currency(self):
        kinds = ["sale", "old", "payment", "payment", "return", "refund"]
        for seed in range(300):
            entries, cancelled = self.random_book(random.Random(seed), kinds)
            expected = dict.fromkeys(CURRENCIES, 0)
            for entry in entries:
                if entry.id not in cancelled and entry.sale not in cancelled:
                    raised = entry.kind in DEBTS
                    expected[entry.currency] += (
                        entry.amount - entry.paid if raised else -entry.amount
                    )
            with self.subTest(seed=seed):
                account = self.book_of(entries, cancelled)
                self.assertEqual(
                    {c: account.owes[c] - account.advance[c] for c in CURRENCIES},
                    expected,
                )
                self.assertMoneyAddsUp(account)

    def test_the_order_of_arrival_changes_nothing_in_random_books(self):
        kinds = ["sale", "old", "payment", "payment", "return", "refund", "discount"]
        for seed in range(300):
            draw = random.Random(seed)
            entries, cancelled = self.random_book(draw, kinds)
            accounts = [self.book_of(entries, cancelled)]
            draw.shuffle(entries)
            accounts.append(self.book_of(entries, cancelled))
            first, again = (
                (account.advance, self.sums_of(account)) for account in accounts
            )
            with self.subTest(seed=seed):
                self.assertEqual(first, again)
                self.assertMoneyAddsUp(accounts[0])

    def test_returns_are_limited_by_the_sale_they_name_less_the_other_returns(self):
        # paid: goods may still come back
        sale = self.write("sale", 50000, paid=50000, day=1)
        self.write("return", 10000, sale=sale.id, day=2)
        self.write("return", 7000, day=2)  # names no sale: not counted here
        # written before the sale was corrected to dollars: it is not in the currency of the sale
        self.write("return", 8950000, "LBP", sale=sale.id, day=3)
        self.assertEqual(most_to_bring_back(self.account(), "USD", sale.id), 40000)

    def test_a_return_whose_sale_is_cancelled_is_not_compared(self):
        sale = self.write("sale", 50000, day=1)
        self.cancel(sale)
        self.assertIsNone(most_to_bring_back(self.account(), "USD", sale.id))

    def test_a_return_with_no_sale_is_limited_by_all_that_the_customer_took_less_all_his_returns(
        self,
    ):
        """In its own currency only."""
        sale = self.write("sale", 30000, paid=30000, day=1)
        self.write("old", 20000, day=1)
        self.write("sale", 8950000, "LBP", paid=8950000, day=1)
        # a return that names a sale counts too
        self.write("return", 10000, sale=sale.id, day=2)
        self.write("return", 5000, day=3)
        self.write("return", 4475000, "LBP", day=3)
        self.assertEqual(most_to_bring_back(self.account(), "USD"), 35000)
        self.assertEqual(most_to_bring_back(self.account(), "LBP"), 4475000)

    def test_without_a_refund_the_advance_that_it_took_is_there_again(self):
        self.write("payment", 10000, day=3)
        refund = self.write("refund", 10000, day=4)
        account = self.account()
        without = without_line(account, refund.id)
        self.assertEqual(without.advance, {"USD": 10000, "LBP": 0})
        self.assertEqual(account.advance, {"USD": 0, "LBP": 0})  # as it was

    def test_what_a_correction_asks_leaves_the_account_of_the_book_as_it_was(self):
        self.write("old", 10000, day=1)
        sale = self.write("sale", 5000, paid=8000, day=2)
        self.write("return", 1000, sale=sale.id, day=3)
        payment = self.write("payment", 9000, day=4)
        self.write("refund", 1000, day=5)
        account = self.account()
        before = self.sums_of(account)
        without_line(account, sale.id)
        without_line(account, payment.id)
        pays_beside_a_debt(account, Notebook().write("payment", 2000, day=1))
        self.assertEqual(self.sums_of(account), before)

    def test_without_a_sale_its_returns_do_not_count(self):
        sale = self.write("sale", 18000)
        self.write("return", 6000, sale=sale.id)
        without = without_line(self.account(), sale.id)
        self.assertEqual(
            (without.owes, without.advance), (NO_LINE.owes, NO_LINE.advance)
        )

    def test_a_payment_beyond_its_debts_is_beside_a_debt_when_the_other_currency_is_owed(
        self,
    ):
        pounds, dollars = ("old", 4475000, "LBP"), ("old", 10000)
        for name, lines, amount, day, expected in [
            ("all of the debt in its currency", [pounds, dollars], 4475000, 9, False),
            ("one pound more", [pounds, dollars], 4475001, 9, True),
            ("nothing owed in dollars", [pounds], 4475001, 9, False),
            (
                "dated before the payment that it pushes into the advance",
                [pounds, dollars, ("payment", 4475000, "LBP")],
                100000,
                2,
                True,
            ),
            (
                "dated before the discount that it replaces",
                [pounds, dollars, ("discount", 4475000, "LBP")],
                4475000,
                2,
                False,
            ),
        ]:
            with self.subTest(name):
                self.book.entries.clear()
                for place, line in enumerate(lines, start=1):
                    self.write(*line, day=place)
                account = self.account()
                payment = Notebook().write("payment", amount, "LBP", day=day)
                self.assertIs(pays_beside_a_debt(account, payment), expected)
