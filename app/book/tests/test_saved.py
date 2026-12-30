"""The page after saving: what it says about each kind of entry, and what it offers."""

import re
from datetime import UTC, datetime
from html import unescape
from unittest import mock
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from book.models import Customer, Entry

from .test_offline import Phone, expect

SEND = " عربي 3arabi English"


@override_settings(TIME_ZONE="Asia/Beirut")
class SavedPageTest(TestCase):
    def setUp(self):
        clock = mock.patch(
            "django.utils.timezone.now",
            return_value=datetime(2030, 6, 15, 9, 0, tzinfo=UTC),
        )
        clock.start()
        self.addCleanup(clock.stop)
        self.rana = get_user_model().objects.create(username="Rana")
        self.client.force_login(self.rana)
        self.karim = Customer.objects.create(name="Karim", phone="9613123456")
        self.nadia = Customer.objects.create(name="Nadia")

    def write(self, kind, amount=0, day="2030-06-15", **more):
        return Entry.objects.create(
            **{"kind": kind, "customer": self.karim, "amount": amount, "day": day}
            | more
        )

    def again(self, entry, **changes):
        """The next version of a line: a correction, a cancellation, or the same thing written again."""
        version = entry.next_version(
            self.rana, replaces=changes.pop("replaces", entry.id)
        )
        for name, value in changes.items():
            setattr(version, name, value)
        version.save()
        return version

    def open(self, entry_id):
        return self.client.get(f"/saved/{entry_id}/")

    def read(self, page):
        """The title, then the words of each card."""
        html = re.sub(
            r'<(span) class="(?:leaf|unsure).*?</span>',
            "",
            page.content.decode().partition("<main")[2].partition("</main>")[0],
        )
        return [
            " ".join(unescape(re.sub(r"<[^>]*>", " ", found)).split())
            for found in re.findall(r"(<h1>.*?</h1>|<section.*?</section>)", html, re.S)
        ]

    def test_each_entry_gives_its_page_with_the_sums_of_the_book(self):
        """The last one that is written is opened. The day of a debt is the one of the ledger, oldest first."""
        write = self.write
        packs = {"kind": "sale", "amount": 10000, "packs": 2, "day": "2030-01-02"}
        old = {"kind": "old", "amount": 5000, "day": "2029-12-20"}
        refund = {"kind": "refund", "amount": 3000, "day": "2030-02-03"}
        plain = {"kind": "sale", "amount": 4000, "day": "2030-03-04"}
        for before, last, expected in [
            (
                [packs],
                {"kind": "payment", "amount": 4000},
                [
                    "Payment written",
                    "Karim $40 For the 2 packs of 2 January Still owed $60",
                ],
            ),
            (
                [old],
                {"kind": "payment", "amount": 5000},
                [
                    "Payment written",
                    "Karim $50 For the old debt of 20 December 2029 Owes nothing now",
                ],
            ),
            (
                [refund],
                {"kind": "payment", "amount": 3000},
                [
                    "Payment written",
                    "Karim $30 For the money given back on 3 February Owes nothing now",
                ],
            ),
            (
                [plain],
                {"kind": "payment", "amount": 4000},
                [
                    "Payment written",
                    "Karim $40 For the sale of 4 March Owes nothing now",
                ],
            ),
            (
                [packs, old, refund, plain],
                {"kind": "payment", "amount": 23000},
                [
                    "Payment written",
                    "Karim $230 $50 for the old debt of 20 December 2029 $100 for the 2 packs of 2 January "
                    "$30 for the money given back on 3 February $40 for the sale of 4 March "
                    "$10 in advance Owes nothing now",
                ],
            ),
            (
                [{"kind": "payment", "amount": 1000, "day": "2030-02-01"}, plain],
                {"kind": "payment", "amount": 5000},
                [
                    "Payment written",
                    "Karim $50 $30 for the sale of 4 March $20 in advance Owes nothing now",
                ],
            ),
            (
                [plain, {"kind": "payment", "amount": 500000, "currency": "LBP"}],
                {"kind": "payment", "amount": 100000, "currency": "LBP"},
                [
                    "Payment written",
                    "Karim LBP 100,000 LBP 100,000 in advance Still owed $40 Paid in advance LBP 600,000",
                ],
            ),
            (
                [plain],
                packs,
                ["Sale written, on credit", "Karim $100 2 packs Still owed $140"],
            ),
            (
                [],
                packs | {"paid": 2500},
                ["Sale written", "Karim $100 2 packs, $25 paid now Still owed $75"],
            ),
            (
                [],
                plain | {"paid": 1500},
                ["Sale written", "Karim $40 $15 paid now Still owed $25"],
            ),
            (
                [],
                packs | {"paid": 10000},
                ["Sale written, paid", "Karim $100 2 packs Owes nothing now"],
            ),
            (
                [],
                plain | {"paid": 4000},
                ["Sale written, paid", "Karim $40 Owes nothing now"],
            ),
            (
                [],
                plain | {"paid": 5500},
                [
                    "Sale written",
                    "Karim $40 $55 paid now Owes nothing now Paid in advance $15",
                ],
            ),
            (
                [],
                old,
                ["Old debt written", "Karim $50 Since 20 December 2029 Still owed $50"],
            ),
            (
                [packs],
                {"kind": "return", "amount": 6000},
                ["Goods brought back", "Karim $60 Still owed $40"],
            ),
            (
                [packs],
                {"kind": "discount", "amount": 10000},
                ["Rest forgotten", "Karim $100 Owes nothing now"],
            ),
            (
                [{"kind": "payment", "amount": 3000}],
                {"kind": "refund", "amount": 3000},
                ["Money given back", "Karim $30 Owes nothing now"],
            ),
        ]:
            with self.subTest(before=before, last=last):
                Entry.objects.all().delete()
                entry = [write(**fields) for fields in [*before, last]][-1]
                if last["kind"] == "payment":  # only a payment has a statement
                    expected[1] += " WhatsApp to Karim :" + SEND
                self.assertEqual(self.read(self.open(entry.id)), expected)

    def test_a_correction_and_what_undoes_it_say_what_counts_now(self):
        sale = self.write("sale", 18000, packs=3)
        self.write("return", 6000, sale=sale.id)
        first = self.again(sale, amount=17000, paid=2000)
        cancelled = self.again(first, kind="cancel")
        again = self.again(first, replaces=cancelled.id)
        gone = [self.again(sale, replaces=again.id, kind="cancel")]
        gone += [self.again(sale, replaces=gone[0].id, kind="cancel")]
        self.assertEqual(
            self.read(self.open(gone[-1].id)),
            [
                "Cancelled",
                "Sale Karim $180 The return of $60 no longer counts. Owes nothing now",
            ],
        )
        for entry, expected in [
            (gone[0], "Cancelled"),
            (again, "Written again"),
            (cancelled, "Cancelled"),
            (first, "Corrected"),
        ]:
            Entry.objects.filter(replaces=entry.id).delete()
            title, card = self.read(self.open(entry.id))
            self.assertEqual(title, expected)
            self.assertEqual(
                card,
                "Sale Karim $170 Only the correction is cancelled. $180 counts again. Still owed $120"
                if title == "Cancelled"
                else "Sale Karim $170 3 packs, $20 paid now Still owed $90",
            )

    def test_a_payment_that_moved_shows_both_customers_each_with_a_statement(self):
        self.write("old", 9000)
        self.write("old", 5000, customer=self.nadia)
        payment = self.write("payment", 4000)
        moved = self.again(payment, customer=self.nadia)
        nadia = "Nadia $40 For the old debt of 15 June Still owed $10 WhatsApp to Nadia : Add WhatsApp number"
        karim = "Karim Still owed $90 WhatsApp to Karim :" + SEND
        self.assertEqual(
            self.read(self.open(moved.id)), ["Corrected", "Payment " + nadia, karim]
        )
        back = self.again(
            payment, replaces=moved.id, kind="cancel", customer=self.nadia
        )
        self.assertEqual(
            self.read(self.open(back.id)),
            [
                "Cancelled",
                "Payment Nadia $40 Only the correction is cancelled. $40 counts again. "
                "Still owed $50 WhatsApp to Nadia : Add WhatsApp number",
                "Karim Still owed $50 WhatsApp to Karim :" + SEND,
            ],
        )

    def test_a_page_opened_after_a_later_change_offers_no_undo_and_leads_to_the_last_one(
        self,
    ):
        sale = self.write("sale", 18000)
        self.assertContains(self.open(sale.id), f'action="/line/{sale.id}/cancel/"')
        corrected = self.again(sale, amount=17000)
        last = self.again(corrected, kind="cancel")
        for entry in (sale, corrected):
            page = self.open(entry.id)
            self.assertContains(page, "This was changed since.")
            self.assertContains(page, f'href="/saved/{last.id}/"')
            self.assertNotContains(page, "Undo")
        page = self.open(last.id)
        self.assertNotContains(page, "This was changed since.")
        self.assertContains(page, f'action="/line/{last.id}/restore/"')

    def test_an_entry_that_is_not_in_the_book_or_was_removed_offers_nothing_but_done(
        self,
    ):
        removed = Entry.objects.create(kind="cancel", day="2030-06-15")
        for entry_id, status, words in [
            (uuid4(), 404, "This is not in the book yet."),
            (removed.id, 200, "Removed"),
        ]:
            page = self.open(entry_id)
            self.assertEqual(page.status_code, status)
            self.assertEqual(self.read(page), [words])
            self.assertRegex(page.content.decode(), r'href="/\?done">Done</a>')
            for undo in ("/cancel/", "/restore/"):
                self.assertNotContains(page, undo, status_code=status)

    def test_without_what_is_owed_the_page_has_no_sum_but_the_one_that_was_written(
        self,
    ):
        self.write("old", 9000)
        self.write("old", 5000, day="2030-01-02")
        payment = self.write("payment", 6000)
        with mock.patch("book.saved.accounts_shown", return_value=None):
            page = self.open(payment.id)
        self.assertEqual(self.read(page), ["Payment written", "Karim $60"])
        self.assertEqual(set(re.findall(r"\$[\d,.]+", page.content.decode())), {"$60"})


class SavedPageOnAPhoneTest(Phone):
    def test_undo_at_the_bottom_of_the_page_brings_the_sums_of_that_moment(self):
        day = {"customer": self.karim, "day": "2026-01-02"}
        Entry.objects.create(**day, kind="sale", amount=100000)
        payment = Entry.objects.create(**day, kind="payment", amount=5000)
        self.page.goto(f"{self.live_server_url}/saved/{payment.id}/")
        owed = self.page.locator("main .receipt")
        expect(owed).to_contain_text("$950")
        self.page.get_by_role("button", name="Undo").click()
        expect(self.title).to_have_text("Cancelled")
        expect(owed).to_contain_text("$1,000")
        self.page.get_by_role("button", name="Undo").press("Enter")
        expect(self.title).to_have_text("Written again")
        expect(owed).to_contain_text("$950")

    def test_on_the_smallest_phone_in_large_text_everything_can_be_reached(self):
        customer = Customer.objects.create(
            name="Establishment Abdel Rahman Kheireddine and Sons", phone="96170123456"
        )
        for day in ("2025-10-02", "2026-01-02"):
            debt = {"kind": "sale", "customer": customer, "currency": "LBP", "day": day}
            Entry.objects.create(**debt, amount=98765432100, packs=120)
        payment = Entry.objects.create(
            **debt | {"kind": "payment"}, amount=100000000000
        )
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.page.goto(f"{self.live_server_url}/saved/{payment.id}/")
        self.text_at(200)
        for part, pieces in [
            ("main", "h1, h2, p:not(.unseen), .sum, .within, a"),
            ("footer.app", "a, button"),
        ]:
            self.assertEqual(self.out_of_reach(self.page.locator(part), pieces), [])
