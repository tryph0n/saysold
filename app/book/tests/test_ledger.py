"""The cases of the plan that concern customers. No database: the lines are built here and only read."""

import random
from datetime import date, timedelta
from uuid import UUID

from django.test import SimpleTestCase

from book.ledger import (
    DEBTS,
    Account,
    make_book,
    most_to_bring_back,
    return_needs_rate,
    without_line,
)
from book.models import Entry

KARIM, OTHER_KARIM = UUID(int=1), UUID(int=2)
RATE = 89500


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

    def assertAccount(self, usd=0, lbp=0, advance_usd=0, advance_lbp=0, customer=KARIM):
        account = make_book(self.book.entries)[0].get(customer)
        self.assertEqual(
            account.owes if account else {"USD": 0, "LBP": 0},
            {"USD": usd, "LBP": lbp},
            "what he owes",
        )
        advance = account.advance if account else {"USD": 0, "LBP": 0}
        self.assertEqual(
            advance, {"USD": advance_usd, "LBP": advance_lbp}, "his advance"
        )

    def test_a_sale_on_credit_is_owed(self):
        self.write("sale", 18000)
        self.assertAccount(usd=18000)

    def test_part_payments_in_dollars_then_in_pounds(self):
        self.write("sale", 18000)
        self.write("payment", 5000)
        self.write("payment", 4475000, "LBP", rate=RATE)
        self.assertAccount(usd=8000)

    def test_a_payment_in_pounds_is_rounded_to_the_nearest_cent(self):
        self.write("sale", 10000)
        self.write("payment", 500000, "LBP", rate=RATE)  # $5.5866
        self.assertAccount(usd=9441)

    def test_a_payment_counts_at_its_own_rate_not_at_the_one_of_the_debt(self):
        self.write("sale", 10000, rate=RATE)
        self.write("payment", 1000000, "LBP", rate=100000)
        self.assertAccount(usd=9000)

    def test_a_sum_paid_at_once_keeps_its_own_currency(self):
        self.write("sale", 10000, paid=895000, paid_currency="LBP", rate=RATE)
        self.assertAccount(usd=9000)

    def test_a_pack_brought_back_lowers_the_debt_of_its_sale(self):
        sale = self.write("sale", 18000, day=2)
        self.write("sale", 10000, day=1)
        self.write("return", 6000, day=3, sale=sale.id)
        lines = make_book(self.book.entries)[0][KARIM].lines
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
        self.correct(sale, amount=16110000, currency="LBP", rate=RATE)
        self.assertAccount(lbp=11635000)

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
            self.write("sale", 1790000, "LBP", day=2, rate=RATE, id=UUID(int=sale))
            self.write("refund", 2000, day=2, id=UUID(int=refund))
            self.assertAccount(lbp=1790000)

    def test_an_advance_pays_the_next_sale(self):
        self.write("payment", 10000, day=1)
        self.write("sale", 15000, day=2)
        self.assertAccount(usd=5000)

    def test_settling_the_rest_after_a_payment_in_pounds(self):
        self.write("sale", 10000)
        payment = self.write("payment", 8900000, "LBP", rate=RATE)
        self.assertAccount(usd=56)
        self.write("discount", 56)
        self.assertAccount()
        self.correct(
            payment, amount=10000
        )  # he had paid everything: a discount never becomes an advance
        self.assertAccount()

    def test_settling_one_currency_leaves_the_older_debt_in_the_other_one_alone(self):
        self.write("sale", 10000, day=1, rate=RATE)
        self.write("sale", 20000, "LBP", day=2)
        self.write("discount", 20000, "LBP", day=3)
        self.assertAccount(usd=10000)

    def test_a_sale_moved_to_another_customer_takes_its_money_and_its_returns_along(
        self,
    ):
        sale = self.write("sale", 30000, paid=10000, day=1)
        self.write("return", 5000, sale=sale.id, day=2)
        self.write("payment", 2000, day=3)
        self.correct(sale, amount=30000, paid=10000, customer=OTHER_KARIM)
        self.assertAccount(usd=15000, customer=OTHER_KARIM)
        self.assertAccount(advance_usd=2000)  # a later payment does not move by itself

    def test_a_return_leaves_with_its_cancelled_sale(self):
        sale = self.write("sale", 18000)
        self.write("return", 6000, sale=sale.id)
        self.cancel(sale)
        self.assertAccount()

    def test_an_old_debt_is_the_first_one_paid_even_when_written_last(self):
        self.write("sale", 10000, day=60)
        self.write("payment", 50000, day=70)
        self.write("old", 75000, day=1)
        account = make_book(self.book.entries)[0][KARIM]
        self.assertEqual(account.since, date(2026, 1, 2))
        self.assertEqual(account.owes["USD"], 35000)

    def test_money_covers_the_oldest_debt_whatever_its_currency(self):
        self.write("sale", 10000, day=2)
        self.write("sale", 895000, "LBP", day=1)
        self.write("payment", 3000, rate=RATE, day=3)
        self.assertAccount(usd=8000)

    def test_without_any_rate_the_two_currencies_stay_apart(self):
        self.write("sale", 10000)
        self.write("payment", 8950000, "LBP")
        self.assertAccount(usd=10000, advance_lbp=8950000)

    def test_a_payment_without_a_rate_takes_the_last_one_typed_before_it_even_for_somebody_else(
        self,
    ):
        self.write("payment", RATE, "LBP", customer=OTHER_KARIM, day=1, rate=RATE)
        self.write("sale", 895000, "LBP", day=2)
        self.write("payment", 400, day=3)
        self.assertAccount(lbp=537000)

    def test_the_rate_proposed_is_the_one_of_the_latest_day(self):
        self.write("payment", 100000, "LBP", rate=90000, day=9)
        self.write("payment", 100000, "LBP", rate=80000, day=5)
        self.assertEqual(make_book(self.book.entries)[1], 90000)

    def test_random_books_lose_no_money_and_the_order_of_arrival_changes_nothing(self):
        for seed in range(300):
            draw, book, expected = random.Random(seed), Notebook(), 0
            for _ in range(draw.randint(1, 14)):
                kind = draw.choice(
                    ["sale", "old", "payment", "payment", "return", "refund"]
                )
                currency, unit = draw.choice([("USD", 1), ("USD", 1), ("LBP", 895)])
                amount = draw.randint(1, 50000) * unit
                paid = draw.randint(0, amount) if kind == "sale" else 0
                book.write(
                    kind,
                    amount,
                    currency,
                    day=draw.randint(1, 9),
                    paid=paid,
                    paid_currency=currency,
                    rate=RATE,
                    id=UUID(int=draw.getrandbits(128)),
                )
                expected += (amount - paid if kind in DEBTS else -amount) / unit
            with self.subTest(seed=seed):
                account = make_book(book.entries)[0][KARIM]
                in_cents = [
                    side["USD"] + side["LBP"] / 895
                    for side in (account.owes, account.advance)
                ]
                self.assertAlmostEqual(
                    in_cents[0] - in_cents[1], expected, delta=len(book.entries)
                )  # one cent of rounding each
                draw.shuffle(book.entries)
                again = make_book(book.entries)[0][KARIM]
                self.assertEqual(
                    (again.owes, again.advance), (account.owes, account.advance)
                )

    def account(self):
        nothing = Account([], {"USD": 0, "LBP": 0})
        return make_book(self.book.entries)[0].get(KARIM, nothing)

    def assertRate(self, needed, amount, currency="USD", sale=None, day=5):
        """Without writing the return: is a rate needed for it?"""
        back = Notebook().write("return", amount, currency, sale=sale, day=day)
        with self.subTest(amount=amount, currency=currency, sale=sale, day=day):
            self.assertIs(return_needs_rate(self.account(), back), needed)

    def test_a_return_needs_a_rate_for_a_sale_or_a_debt_in_the_other_currency(self):
        paid = self.write("sale", 20000, paid=20000, day=1)
        cancelled = self.write("sale", 20000, day=1)
        self.cancel(cancelled)
        self.write("old", 8950000, "LBP", day=1)  # the only open debt
        self.assertRate(True, 5000)
        self.assertRate(False, 4475000, "LBP")  # the sale in dollars is paid
        self.assertRate(True, 4475000, "LBP", sale=paid.id)
        self.assertRate(True, 5000, sale=paid.id)  # it lowers the debt in pounds
        self.assertRate(False, 5000, sale=cancelled.id)  # it does not count

    def test_the_rest_of_a_return_needs_a_rate_when_the_oldest_debt_is_in_the_other_currency(
        self,
    ):
        sale = self.write("sale", 20000, paid=15000, day=2).id
        self.write("old", 8950000, "LBP", day=3)
        self.assertRate(False, 5000, sale=sale)  # all that is left on the sale
        self.assertRate(True, 5001, sale=sale)
        self.write("old", 1000, day=4)  # not the oldest: the rest does not go there
        self.assertRate(True, 5001, sale=sale)
        self.write("old", 1000, day=1)
        self.assertRate(False, 6000, sale=sale)
        self.assertRate(True, 6001, sale=sale)

    def test_a_return_needs_a_rate_for_a_debt_that_was_paid_after_it(self):
        self.write("sale", 5000, day=1)
        self.write("payment", 5000, day=3)
        self.assertRate(True, 895000, "LBP", day=2)
        self.assertRate(False, 895000, "LBP", day=4)

    def test_returns_are_limited_by_the_sale_they_name_less_the_other_returns(self):
        sale = self.write(
            "sale", 50000, paid=50000, day=1
        )  # paid: goods may still come back
        self.write("return", 10000, sale=sale.id, day=2)
        self.write("return", 7000, day=2)  # names no sale: not counted here
        self.write("return", 8950000, "LBP", rate=RATE, sale=sale.id, day=3)
        self.write("return", 8950000, "LBP", sale=sale.id, day=3)
        # 8,950,000 at 89,500 is $100, whatever the currency and the rate of the return that is typed now
        limit = (50000 - 10000 - 10000, "USD")
        self.assertEqual(most_to_bring_back(self.account(), "USD", sale.id), limit)
        self.assertEqual(
            most_to_bring_back(self.account(), "LBP", sale.id, 2 * RATE), limit
        )

    def test_a_return_whose_sale_is_cancelled_is_not_compared(self):
        sale = self.write("sale", 50000, day=1)
        self.cancel(sale)
        self.assertIsNone(most_to_bring_back(self.account(), "USD", sale.id))

    def test_a_return_with_no_sale_is_limited_by_all_that_the_customer_took_less_all_his_returns(
        self,
    ):
        sale = self.write("sale", 30000, paid=30000, day=1)
        self.write("old", 20000, day=1)
        self.write("sale", 8950000, "LBP", paid=8950000, paid_currency="LBP", day=1)
        self.write(
            "return", 10000, sale=sale.id, day=2
        )  # a return that names a sale counts too
        self.write("return", 8950000, "LBP", rate=RATE, day=3)  # $100
        self.write("return", 8950000, "LBP", day=3)  # no rate: left out
        dollars = 30000 + 20000 - 10000 - 10000
        self.assertEqual(most_to_bring_back(self.account(), "USD"), (dollars, "USD"))

    def test_with_no_sale_the_other_currency_counts_at_the_rate_of_the_return_that_is_typed(
        self,
    ):
        self.write("sale", 20000, day=1)
        self.write("return", 15000, day=2)  # no rate: it closed dollars with dollars
        self.assertEqual(
            most_to_bring_back(self.account(), "LBP", rate=RATE), (4475000, "LBP")
        )
        self.write("return", 1000, day=3, rate=2 * RATE)  # keeps its own: 1,790,000
        self.assertEqual(
            most_to_bring_back(self.account(), "LBP", rate=RATE), (2685000, "LBP")
        )

    def without(self, entry, customer=KARIM):
        """What is owed and the advance, as if this entry was never written."""
        account = without_line(make_book(self.book.entries)[0], customer, entry.id)
        return account.owes, account.advance

    def test_without_a_refund_the_advance_that_it_took_is_there_again(self):
        self.write("payment", 8950000, "LBP", day=3, rate=RATE)
        refund = self.write("refund", 10000, day=4)  # in dollars, from the pounds
        book = make_book(self.book.entries)[0]
        self.assertEqual(book[KARIM].advance, {"USD": 0, "LBP": 0})
        self.assertEqual(
            without_line(book, KARIM, refund.id).advance, {"USD": 0, "LBP": 8950000}
        )
        self.assertEqual(book[KARIM].advance, {"USD": 0, "LBP": 0})  # as it was

    def test_without_a_line_the_lines_after_it_lose_the_rate_that_it_gave_them(self):
        """The accounts of all customers change: a rate serves the later lines of everybody."""
        self.write("payment", 8950000, "LBP", day=1)
        back = self.write("return", 4475000, "LBP", day=2, rate=RATE)
        self.write("sale", 10000, day=3)
        self.write("payment", 8950000, "LBP", customer=OTHER_KARIM, day=1)
        self.write("sale", 10000, customer=OTHER_KARIM, day=3)
        apart = ({"USD": 10000, "LBP": 0}, {"USD": 0, "LBP": 8950000})
        self.assertEqual(self.without(back), apart)
        self.assertEqual(self.without(back, OTHER_KARIM), apart)
        # with an earlier rate in the book, this one takes over: 8,950,000 is worth $50
        self.write("payment", 100, customer=UUID(int=3), day=1, rate=2 * RATE)
        self.assertEqual(
            self.without(back), ({"USD": 5000, "LBP": 0}, {"USD": 0, "LBP": 0})
        )

    def test_without_a_sale_its_returns_do_not_count(self):
        sale = self.write("sale", 18000)
        self.write("return", 6000, sale=sale.id)
        self.assertEqual(
            self.without(sale), ({"USD": 0, "LBP": 0}, {"USD": 0, "LBP": 0})
        )
