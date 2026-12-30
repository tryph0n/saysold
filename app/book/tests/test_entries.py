import io
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from html import unescape
from html.parser import HTMLParser
from unittest import mock
from urllib.parse import unquote
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.forms.models import model_to_dict
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.datastructures import MultiValueDict
from openpyxl import load_workbook

from book.amounts import without_marks
from book.ledger import make_book
from book.models import Customer, Entry
from book.names import plain
from book.sign_in import SignInForm
from book.store import load_book
from book.views import EXPORTING

from .names import DIFFERENT, SAME

User = get_user_model()

# Every test here lives on this day. It is not the one of the real clock, so a page that reads the real clock fails at once,
# and not one night, when a server runs these tests before an update.
NOW = datetime(2030, 6, 15, 9, 0, tzinfo=UTC)


class PageForm(HTMLParser):
    """What a browser would send with a form of a page, as it stands: the first one, or the first after some words."""

    def __init__(self, page, after=""):
        super().__init__()
        self.fields, self.select = MultiValueDict(), ""
        html = page.content.decode()
        start = html.index("<form", html.index(after))
        self.feed(html[start : html.index("</form>", start)])

    def handle_starttag(self, tag, attributes):
        field = dict(attributes)
        if tag == "input" and (field.get("type") != "radio" or "checked" in field):
            self.fields.appendlist(field["name"], field.get("value", ""))
        elif tag == "select":
            self.select = field["name"]
        elif tag == "option" and (
            "selected" in field or self.select not in self.fields
        ):
            self.fields[self.select] = field["value"]


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)  # quick, for tests only
@override_settings(
    SAYSOLD_NAME="saysold", SAYSOLD_COUNTRY_CODE="961", TIME_ZONE="Asia/Beirut"
)  # whatever this computer is set for
class EntriesTest(TestCase):
    def setUp(self):
        self.set_clock(NOW)
        self.client.force_login(
            User.objects.create_user("Rana", password="cotton-and-linen")
        )
        self.karim = Customer.objects.create(name="Karim", phone="9613123456")

    def set_clock(self, moment):
        clock = mock.patch("django.utils.timezone.now", return_value=moment)
        clock.start()
        self.addCleanup(clock.stop)

    def sell(self, amount="180", **more):
        data = {
            "customer": self.karim.pk,
            "amount": amount,
            "currency": "USD",
            "pay": "credit",
        }
        return self.client.post(reverse("sell"), data | more)

    def pay(self, **data):
        return self.client.post(
            reverse("pay"), {"customer": self.karim.pk, "currency": "USD"} | data
        )

    def answer(self, page, **changes):
        """Send the form of a page as it stands, but for what the person changes."""
        return self.client.post(
            page.request["PATH_INFO"], PageForm(page).fields | changes
        )

    def account(self, customer=None):
        return make_book(list(Entry.objects.all())).get((customer or self.karim).pk)

    def test_a_sale_raises_the_debt_and_says_so_with_undo(self):
        page = self.client.get(self.sell().url)
        self.assertContains(page, "Sale written, on credit")
        self.assertContains(page, "<h2><bdi>Karim</bdi></h2>")
        self.assertContains(page, reverse("cancel", args=[Entry.objects.get().id]))
        self.assertNotContains(self.client.get("/"), "Sale written")  # said once
        self.client.post(reverse("cancel", args=[Entry.objects.get().id]))
        self.assertIsNone(self.account())

    def test_undo_and_undo_again_from_page_to_page_bring_the_whole_entry_back(self):
        """Two quick taps on each of them count once."""
        self.pay(amount="30")
        saved = self.sell("180", paid="50", packs="3", model="2041")
        page = self.client.get(saved.url)
        sale, account = Entry.objects.last(), self.account()
        for title in ["Cancelled", "Written again"]:
            undo, tapped = page.context["undo"], PageForm(page).fields
            for _ in range(2):
                page = self.client.post(undo, tapped, follow=True)
                self.assertContains(page, f"<h1>{title}</h1>")
        self.assertEqual(Entry.objects.count(), 4)
        self.assertEqual(Entry.objects.last().content, sale.content)
        self.assertEqual(self.account().owes, account.owes)
        self.assertEqual(self.account().advance, account.advance)

    def test_an_old_debt_leads_to_the_form_for_the_next_one_which_says_it(self):
        """Old debts are copied in a series."""
        old = {"customer": self.karim.pk, "amount": "420", "currency": "USD"}
        answer = self.client.post("/old/", old | {"day": "2029-12-20"})
        self.assertRedirects(answer, "/old/?done", fetch_redirect_response=False)
        self.assertContains(self.client.get(answer.url), "Old debt written: ")

    def test_the_same_id_sent_twice_counts_once(self):
        same = uuid4()
        for _ in range(
            2
        ):  # both answers name it as done: this is what lets the phone forget it
            self.assertContains(
                self.sell(id=same, answer="message"), f'data-done="{same}"'
            )
        self.assertEqual(Entry.objects.count(), 1)

    def test_the_answer_to_an_entry_whose_page_is_open_is_this_page(self):
        """A second request for it could fail after the entry has left the phone."""
        same = uuid4()
        for _ in range(2):
            page = self.sell(id=same, answer="page")
            self.assertContains(page, f'data-done="{same}"')
            self.assertContains(page, "<h1>Sale written, on credit</h1>")
            self.assertContains(page, f'action="/line/{same}/cancel/"')
        self.assertEqual(Entry.objects.count(), 1)
        page = self.pay(id=uuid4(), amount="1.5000", answer="page")
        self.assertEqual(page.status_code, 422)
        self.assertNotContains(page, "data-done", status_code=422)

    def test_the_answer_to_a_change_is_its_page_too_with_the_address_of_it(self):
        self.sell("180")
        for name, more, title in [
            ("correct", {"amount": "170"}, "Corrected"),
            ("cancel", {}, "Cancelled"),
            ("restore", {}, "Written again"),
        ]:
            with self.subTest(name):
                url, count = (
                    reverse(name, args=[Entry.objects.last().id]),
                    Entry.objects.count(),
                )
                fields = (
                    PageForm(self.client.get(url)).fields if name == "correct" else {}
                )
                same = uuid4()
                for _ in range(2):  # the first answer was lost
                    page = self.client.post(
                        url, fields | more | {"id": same, "answer": "page"}
                    )
                    self.assertContains(page, f'data-done="{same}"')
                    self.assertContains(page, f'data-address="/saved/{same}/"')
                    self.assertContains(page, f"<h1>{title}</h1>")
                self.assertEqual(Entry.objects.count(), count + 1)

    def test_a_sale_whose_answer_was_lost_is_announced_once(self):
        """Two lines, each with its "Undo", would look like two sales."""
        same = uuid4()
        for _ in range(2):
            page = self.sell(id=same, answer="message")
        self.assertContains(page, "Sale written", count=1)
        self.assertNotContains(self.client.get("/"), "Sale written")

    def test_undo_after_signing_in_again_shows_the_line_and_its_button(self):
        self.sell()
        sale = Entry.objects.get().id
        page = self.client.get(
            reverse("cancel", args=[sale]), follow=True
        )  # where signing in leads
        self.assertContains(page, "Cancel this sale")
        self.client.post(reverse("cancel", args=[sale]))
        self.assertRedirects(
            self.client.get(
                reverse("restore", args=[Entry.objects.last().id]), follow=True
            ),
            "/",
        )
        self.assertIsNone(self.account())  # to open an address changes nothing

    def test_a_payment_sent_twice_counts_once(self):
        same = uuid4()
        for _ in range(2):
            self.assertContains(
                self.pay(id=same, amount="50", answer="message"), f'data-done="{same}"'
            )
        self.assertEqual(self.account().advance["USD"], 5000)

    def test_an_entry_removed_before_it_arrives_does_not_count_when_it_does(self):
        late, removal = uuid4(), uuid4()
        for _ in range(2):  # the answer to the removal may be lost too
            removed = self.client.post(
                reverse("cancel", args=[late]), {"id": removal, "answer": "message"}
            )
            self.assertContains(removed, f'data-done="{removal}"')
            removed = self.client.post(reverse("cancel", args=[late]))
            self.assertRedirects(removed, f"/saved/{late}/")  # "Removed"
        self.assertContains(self.sell(id=late, answer="message"), f'data-done="{late}"')
        self.assertIsNone(self.account())
        self.assertEqual(self.client.get("/export/").status_code, 200)

    def test_the_day_is_the_one_of_the_phone(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        self.sell(day=yesterday)
        self.assertEqual(Entry.objects.get().day, yesterday)

    def write_dated(self, kind, day, **more):
        """The entry of each kind that is written from a phone, as the phone sends it."""
        typed = {"amount": "30"} | more
        if kind == "sale":
            return self.sell(day=day, **typed)
        if kind == "payment":
            return self.pay(day=day, **typed)
        return self.client.post(
            reverse("write", args=[self.karim.pk, "return"]),
            {"currency": "USD", "day": day} | typed,
        )

    def test_a_day_ahead_of_the_server_comes_back_in_a_field_and_is_saved_once_right(
        self,
    ):
        today = timezone.localdate()
        self.sell("100")
        for kind in ["sale", "payment", "return"]:
            with self.subTest(kind):
                ahead = str(today + timedelta(days=5))
                before = Entry.objects.count()
                page = self.write_dated(kind, ahead)
                self.assertContains(page, "Check the date", status_code=422)
                self.assertEqual(PageForm(page).fields["day"], ahead)
                self.assertContains(page, 'type="date" name="day"', status_code=422)
                self.assertEqual(Entry.objects.count(), before)
                self.answer(page, day=str(today - timedelta(days=2)))
                self.assertEqual(
                    (
                        Entry.objects.count(),
                        Entry.objects.last().kind,
                        Entry.objects.last().day,
                    ),
                    (before + 1, kind, today - timedelta(days=2)),
                )

    def test_the_normal_pages_of_a_sale_and_a_payment_show_no_date_field(self):
        self.sell("100")
        for url in [
            reverse("sell"),
            reverse("owed"),
            reverse("customer", args=[self.karim.pk]),
        ]:
            self.assertNotContains(self.client.get(url), 'name="day"')

    def test_a_page_that_comes_back_for_another_reason_carries_the_day_in_a_hidden_field(
        self,
    ):
        day = str(timezone.localdate() - timedelta(days=6))
        for kind in ["sale", "payment"]:
            with self.subTest(kind):
                page = self.write_dated(kind, day, amount="x")
                self.assertContains(page, "is not clear", status_code=422)
                self.assertNotContains(page, 'type="date" name="day"', status_code=422)
                self.assertEqual(PageForm(page).fields["day"], day)

    def test_a_sale_of_2001_is_questioned_and_yes_keeps_its_day(self):
        page = self.sell("100", day="2001-03-04")
        self.assertContains(
            page, "The date is 4 Mar 2001. Is it right?", status_code=422
        )
        self.assertEqual(PageForm(page).fields["day"], "2001-03-04")
        self.assertFalse(Entry.objects.exists())
        self.answer(page)
        self.assertEqual(str(Entry.objects.get().day), "2001-03-04")

    def test_another_date_typed_instead_of_the_questioned_one_is_saved_without_question(
        self,
    ):
        page = self.sell("100", day="2001-03-04")
        self.answer(page, day="2030-06-10")
        self.assertEqual(str(Entry.objects.get().day), "2030-06-10")

    def test_a_yes_for_one_day_does_not_cover_another(self):
        page = self.sell("100", day="2001-03-04")
        again = self.answer(page, day="2001-03-05")
        self.assertContains(
            again, "The date is 5 Mar 2001. Is it right?", status_code=422
        )
        self.assertFalse(Entry.objects.exists())

    def test_a_day_is_questioned_after_30_days_and_not_before(self):
        today = timezone.localdate()
        for days, questioned in [(30, False), (31, True)]:
            with self.subTest(days=days):
                page = self.sell("100", day=str(today - timedelta(days=days)))
                self.assertEqual(page.status_code, 422 if questioned else 302)

    def test_an_old_debt_is_not_questioned_for_its_day(self):
        self.client.post(
            reverse("old"),
            {
                "customer": self.karim.pk,
                "amount": "100",
                "currency": "USD",
                "day": "2001-03-04",
            },
        )
        self.assertEqual(str(Entry.objects.get().day), "2001-03-04")

    def test_a_late_payment_answers_the_day_and_the_sum_once(self):
        late = str(timezone.localdate() - timedelta(days=40))
        page = self.pay(amount="6oo", currency="LBP", day=late)
        self.assertContains(page, "<p>The date is", status_code=422)
        page = self.answer(page, amount="600")
        self.assertContains(page, "Is it $600?", status_code=422)
        self.assertNotContains(
            page, "<p>The date is", status_code=422
        )  # the yes to the day came along
        self.assertEqual(self.answer(page).status_code, 302)
        entry = Entry.objects.get()
        self.assertEqual((entry.amount, str(entry.day)), (60000, late))  # "Yes": $600

    def test_a_correction_that_keeps_an_old_day_gets_no_question_on_it(self):
        old = timezone.localdate() - timedelta(days=90)
        sale = Entry.objects.create(
            kind="sale", customer=self.karim, amount=10000, day=old
        )
        page = self.client.get(reverse("correct", args=[sale.id]))
        moved = self.answer(page, amount="120", day=str(old - timedelta(days=1)))
        self.assertContains(moved, "Is it right?", status_code=422)
        corrected = self.answer(page, amount="120", day=str(old))
        self.assertEqual(corrected.status_code, 302)
        self.assertEqual(Entry.objects.last().day, old)

    def test_the_correction_of_an_old_debt_with_a_refused_date_comes_back_with_it_in_the_field(
        self,
    ):
        debt = Entry.objects.create(
            kind="old", customer=self.karim, amount=10000, day="2029-01-01"
        )
        ahead = str(timezone.localdate() + timedelta(days=9))
        page = self.answer(
            self.client.get(reverse("correct", args=[debt.id])), day=ahead
        )
        self.assertContains(page, "Check the date", status_code=422)
        self.assertEqual(PageForm(page).fields["day"], ahead)

    def test_a_payment_for_a_customer_who_is_not_in_the_book_is_not_done(self):
        """After an older copy of the book is put back, for example. No number could point to somebody else."""
        page = self.pay(id=uuid4(), customer=uuid4(), name="Nadia", amount="50")
        self.assertContains(
            page, "This customer is not in the book any more.", status_code=422
        )
        self.assertFalse(Entry.objects.exists())
        self.answer(page)  # the page that comes back holds the name, and it is enough
        self.assertEqual(
            self.account(Customer.objects.get(name="Nadia")).advance["USD"], 5000
        )

    def test_a_sale_and_a_payment_by_name_make_one_customer_in_any_order(self):
        """Written without network for somebody new. Two phones, or a refusal, may turn the order around."""
        for name, order in [
            ("Nadia", [self.sell, self.pay]),
            ("Walid", [self.pay, self.sell]),
        ]:
            for write in order:
                write(
                    customer="", name=name, amount="100" if write == self.sell else "40"
                )
            self.assertEqual(
                self.account(Customer.objects.get(name=name)).owes["USD"], 6000
            )

    def test_two_names_are_the_same_or_not(self):
        for one, other in SAME:
            self.assertEqual(plain(one), plain(other), (one, other))
        for one, other in DIFFERENT:
            self.assertNotEqual(plain(one), plain(other), (one, other))

    def test_a_name_written_in_another_way_is_the_same_customer_everywhere(self):
        """The phone finds فاطمة under فاطمه. A second account here would keep the payment away from the debt."""
        Customer.objects.all().delete()
        for one, other in SAME:
            with self.subTest(one=one, other=other):
                self.sell("200", customer="", name=one)
                self.pay(customer="", name=other, amount="80")
                self.client.post(
                    reverse("old"),
                    {
                        "name": other,
                        "amount": "5",
                        "currency": "USD",
                        "day": "2026-01-01",
                    },
                )
                [customer] = Customer.objects.all()
                self.assertEqual(self.account(customer).owes["USD"], 12500)
                Customer.objects.create(name="Somebody", phone="9613000001")
                page = self.client.get(
                    reverse("edit", args=[Customer.objects.get(name="Somebody").pk])
                )
                self.assertContains(
                    self.answer(page, name=other),
                    "Another customer already has this name.",
                    status_code=422,
                )
                Entry.objects.all().delete()
                Customer.objects.all().delete()

    def test_a_customer_can_be_written_better_and_keeps_his_account(self):
        page = self.client.get(reverse("edit", args=[self.karim.pk]))
        self.answer(page, name="  KARIM\u200f  ")
        self.assertEqual(Customer.objects.get().name, "KARIM")
        self.assertContains(
            self.answer(page, name="\u200f"), "Type a name.", status_code=422
        )

    def test_a_book_that_already_holds_two_spellings_keeps_two_accounts(self):
        """From before this rule: Elie and Élie. Letter for letter first, then however it is written."""
        first, second = [
            Customer.objects.create(name=name, phone="") for name in ("Elie", "Élie")
        ]
        for typed, customer in [
            ("Élie", second),
            ("Elie", first),
            (" Élie\u200f ", second),
            ("ELIE", first),
        ]:
            with self.subTest(typed):
                self.pay(customer="", name=typed, amount="40")
                self.assertEqual(Entry.objects.last().customer, customer)
        for customer, phone in [
            (first, "03 000 001"),
            (second, "03 000 002"),
        ]:  # and both can still get a number
            page = self.client.get(reverse("edit", args=[customer.pk]))
            self.assertEqual(self.answer(page, phone=phone).status_code, 302)
        page = self.client.get(reverse("edit", args=[first.pk]))
        self.assertContains(
            self.answer(page, name="ÉLIE"),
            "Another customer already has this name.",
            status_code=422,
        )

    def test_the_same_number_on_two_customers_is_a_question(self):
        """One wrong digit, and the account of somebody goes to somebody else."""
        rana = Customer.objects.create(name="Rana", phone="9613000001")
        page = self.client.get(reverse("edit", args=[rana.pk]))
        page = self.answer(page, phone="03 123 456")
        self.assertContains(
            page,
            "\u2068Karim\u2069 already has this number. Is it right for both?",
            status_code=422,
        )
        rana.refresh_from_db()
        self.assertEqual(rana.phone, "9613000001")
        page = self.answer(
            page, phone="03 123 457"
        )  # corrected instead: saved, without a question
        self.assertEqual(
            (page.status_code, Customer.objects.get(name="Rana").phone),
            (302, "9613123457"),
        )
        page = self.client.get(reverse("edit", args=[rana.pk]))
        self.assertEqual(
            self.answer(self.answer(page, phone="+961 3 123 456")).status_code, 302
        )  # "Yes, save": they share a phone
        self.assertEqual(Customer.objects.filter(phone="9613123456").count(), 2)
        page = self.client.get(reverse("edit", args=[rana.pk]))
        self.assertEqual(
            self.answer(page, name="Rana M").status_code, 302
        )  # the number did not change: nothing to ask
        page = self.client.get(reverse("edit", args=[self.karim.pk]))
        Customer.objects.create(name="Ziad")  # he has no number either
        self.assertEqual(self.answer(page, phone="").status_code, 302)

    def test_the_book_is_never_calculated_while_the_others_wait(self):
        """It is long in a large book, and inside a transaction nobody else can write."""
        outside, calculated = len(connection.savepoint_ids), []

        def watched(records):
            calculated.append(len(connection.savepoint_ids) - outside)
            return make_book(records)

        with (
            mock.patch("book.store.make_book", watched),
        ):
            self.sell("180", paid="50")
            self.sell("180", paid="500,000")  # refused, with a question
            for answer in [{"answer": "message"}, {"answer": "page"}, {}]:
                self.pay(amount="10", **answer)
                for name in ["cancel", "restore", "correct"]:
                    url = reverse(name, args=[Entry.objects.last().id])
                    fields = (
                        PageForm(self.client.get(url)).fields
                        if name == "correct"
                        else {}
                    )
                    self.client.post(url, fields | answer, follow=True)
        self.assertGreater(len(calculated), 12)
        self.assertEqual(set(calculated), {0})

    def test_the_search_without_javascript_finds_the_same_names(self):
        Customer.objects.create(name="Karim Haddad", phone="9613000001")
        Customer.objects.create(name="فاطمة", phone="9613000002")
        for typed, found in [
            ("haddad KARIM", ["Karim Haddad"]),
            ("فاطمه", ["فاطمة"]),
            ("x", []),
        ]:
            others = self.client.get("/", {"q": typed}).context["others"]
            self.assertEqual([customer.name for customer, _account in others], found)

    def test_a_refused_payment_comes_back_with_its_customer(self):
        self.sell("100")
        for who in ({}, {"customer": "", "name": "Nadia"}):
            page = self.pay(amount="1.5000", **who)
            self.assertContains(page, "is not clear", status_code=422)
            self.answer(page, amount="40")
        self.assertEqual(self.account().owes["USD"], 6000)
        self.assertEqual(
            self.account(Customer.objects.get(name="Nadia")).advance["USD"], 4000
        )
        self.assertRedirects(
            self.client.get(reverse("pay")), "/"
        )  # where signing in again leads

    def test_the_page_of_a_customer_takes_a_payment_without_javascript(self):
        self.sell("100")
        page = self.client.get(self.karim.get_absolute_url())
        form = PageForm(page, after='<details name="account"')
        self.client.post(reverse("pay"), form.fields | {"amount": "40"})
        self.assertEqual(self.account().owes["USD"], 6000)

    def test_a_rest_is_forgotten_without_javascript_only_after_the_page_with_its_sum(
        self,
    ):
        self.sell("100")
        page = self.client.get(self.karim.get_absolute_url())
        address = reverse("write", args=[self.karim.pk, "discount"])
        shown = self.client.post(address, PageForm(page, after="Goods brought").fields)
        self.assertEqual(self.account().owes["USD"], 10000)
        self.assertContains(shown, "Forget the rest for <bdi>Karim</bdi>?")
        self.assertEqual(PageForm(shown).fields["amount"], "100")
        self.answer(shown)
        self.assertEqual(
            Entry.objects.get(kind="discount").amount, 10000
        )  # once, and not a second page

    def test_an_advance_goes_back_without_javascript_only_after_a_page_that_asks(self):
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=3000, day="2030-01-01"
        )
        page = self.client.get(self.karim.get_absolute_url())
        address = reverse("write", args=[self.karim.pk, "refund"])
        shown = self.client.post(address, PageForm(page, after="Goods brought").fields)
        self.assertFalse(Entry.objects.filter(kind="refund").exists())
        self.assertContains(shown, "Give an advance back to <bdi>Karim</bdi>?")
        self.answer(shown)
        self.assertEqual(Entry.objects.get(kind="refund").amount, 3000)

    def test_the_page_of_a_customer_says_where_each_sum_went(self):
        """Every way to pay a debt, a payment on two debts, what waits, what paid nothing, and two currencies."""
        for kind, amount, day, more in [
            ("sale", 10000, "2029-12-20", {"packs": 2, "paid": 3000}),
            ("sale", 20000, "2030-03-05", {"model": "Linen shirts"}),
            ("payment", 12000, "2030-04-01", {}),
            ("return", 4000, "2030-04-10", {}),
            ("sale", 8900000, "2030-05-01", {"currency": "LBP"}),
            ("sale", 6000, "2030-05-02", {"packs": 1, "paid": 6000}),
            ("discount", 11000, "2030-06-11", {}),
            ("sale", 5000, "2030-06-12", {"paid": 7500}),
            ("payment", 2000, "2030-06-13", {}),
            ("discount", 500, "2030-06-14", {}),
        ]:
            Entry.objects.create(
                kind=kind, customer=self.karim, amount=amount, day=day, **more
            )
        html = self.client.get(self.karim.get_absolute_url()).content.decode()

        def texts(pattern):
            return [
                " ".join(unescape(re.sub(r"<[^>]*>", " ", found)).split())
                for found in re.findall(pattern, html, re.DOTALL)
            ]

        self.assertEqual(
            texts(r'<section class="card steps">(.*?)</section>'),
            [
                "1 May 1 May Sale LBP 8,900,000 Nothing paid yet LBP 8,900,000",
                "12 Jun 12 June Sale $50 Paid at once, part of $75 \u2212$50 All paid",
                "2 May 2 May 1 pack $60 Paid at once \u2212$60 All paid",
                "5 Mar 5 March Sale $200 Linen shirts Paid 1 Apr, part of $120 \u2212$50 "
                "Goods brought back 10 Apr \u2212$40 Rest forgotten 11 Jun \u2212$110 All paid",
                "20 Dec 20 December 2029 2 packs $100 Paid at once \u2212$30 "
                "Paid 1 Apr, part of $120 \u2212$70 All paid",
                "Paid in advance Paid with the sale of 12 Jun, part of $75 $25 Paid 13 Jun $20",
                "Used for nothing Rest forgotten 14 Jun $5",
            ],
        )
        self.assertEqual(  # the days in words, for a screen reader
            texts(r"<h2>(.*?)</h2>"),
            [
                "1 May Sale",
                "12 June Sale",
                "2 May 1 pack",
                "5 March Sale",
                "20 December 2029 2 packs",
                "Paid in advance",
                "Used for nothing",
            ],
        )
        self.assertEqual(
            set(re.findall(r'href="/line/([^/]*)/"', html)),
            {str(pk) for pk in Entry.objects.values_list("id", flat=True)},
        )

    def test_a_new_name_is_a_new_customer_only_once(self):
        for _ in range(2):  # two phones, before either has heard of him
            self.sell(customer="", name="Walid")
        self.assertEqual(
            self.account(Customer.objects.get(name="Walid")).owes["USD"], 36000
        )

    def test_paid_at_once_or_in_part(self):
        self.sell(pay="all")
        self.sell(paid="50")
        self.assertEqual(self.account().owes["USD"], 13000)

    def test_paid_means_everything_even_after_a_part_was_typed(self):
        self.sell(paid="50", pay="all")
        self.assertEqual(self.account().owes["USD"], 0)

    def test_packs_times_price_when_the_total_is_empty(self):
        self.sell(amount="", model="2041", packs="٣", pack_price="58.50")
        self.assertEqual(Entry.objects.get().amount, 17550)
        for packs in ["1.000", "1,000"]:  # one pack or a thousand
            self.assertContains(
                self.sell(amount="", packs=packs, pack_price="5"),
                "Write the packs with digits only",
                status_code=422,
            )

    def test_a_refused_entry_says_why_and_gives_back_what_was_typed(self):
        page = self.sell(amount="1.5000")
        self.assertContains(page, "“1.5000” is not clear", status_code=422)
        self.assertContains(page, 'value="1.5000"', status_code=422)
        self.assertFalse(Entry.objects.exists())
        page = self.sell(amount="1.5", currency="LBP")
        self.assertContains(page, "In LBP, write it like 1,500,000.", status_code=422)

    def test_a_number_that_is_not_complete_is_refused_but_an_empty_one_is_not(self):
        page = self.client.get(reverse("edit", args=[self.karim.pk]))
        self.assertContains(
            self.answer(page, phone="03 12"),
            "This is not a complete number.",
            status_code=422,
        )
        self.assertEqual(Customer.objects.get().phone, "9613123456")
        self.assertEqual(self.answer(page, phone="").status_code, 302)

    def test_an_old_number_that_the_rules_refuse_stays_when_the_name_changes(self):
        """The form shows it with a +, and the new rules would read it as another number."""
        for old in ["96103123456", "9613"]:
            with self.subTest(old):
                Customer.objects.update(phone=old, name="Karim")
                page = self.client.get(reverse("edit", args=[self.karim.pk]))
                self.assertContains(page, f'value="+{old}"')
                self.assertEqual(
                    self.answer(page, name="Karim Haddad").status_code, 302
                )
                self.assertEqual(
                    Customer.objects.get().phone, old
                )  # as it was, not 9613123456

    def test_the_app_does_not_start_with_a_calling_code_that_no_country_uses(self):
        for code in ["999", "800", "+961"]:
            with self.subTest(code):
                start = subprocess.run(
                    [sys.executable, "-c", "from config import settings"],
                    cwd=settings.BASE_DIR,
                    env=os.environ
                    | {
                        "SAYSOLD_DEBUG": "1",
                        "PYTHONDONTWRITEBYTECODE": "1",
                        "SAYSOLD_COUNTRY_CODE": code,
                    },
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(start.returncode, 0)
                self.assertIn("SAYSOLD_COUNTRY_CODE", start.stderr)

    def test_a_new_number_shows_at_once(self):
        """At an address of which the phone has no copy: its copy would still ask for the number."""
        page = self.client.get(reverse("edit", args=[self.karim.pk]))
        answer = self.answer(page, phone="+90 532 123 45 67")
        self.assertRedirects(answer, f"/customer/{self.karim.pk}/?done")
        self.assertEqual(Customer.objects.get().phone, "905321234567")

    def test_a_name_is_text_never_html(self):
        self.sell(customer="", name="<b>Bold</b>")
        self.assertNotContains(self.client.get("/"), "<b>Bold")

    def test_the_currency_offered_is_the_last_one_of_the_same_person(self):
        self.sell("8,950,000", currency="LBP")
        self.assertEqual(PageForm(self.client.get("/sell/")).fields["currency"], "LBP")
        self.client.force_login(User.objects.create_user("Sami"))
        self.assertEqual(PageForm(self.client.get("/sell/")).fields["currency"], "USD")

    def test_a_sum_in_the_wrong_currency_is_questioned_and_yes_saves_the_other_one(
        self,
    ):
        since = {"day": "2026-01-01"}
        for typed, currency, question, saved in [
            ("180", "LBP", "Is it $180?", (18000, "USD")),
            ("25,000,000", "USD", "Is it LBP\u00a025,000,000?", (25000000, "LBP")),
        ]:
            for write in (
                self.sell,
                self.pay,
                lambda **data: self.client.post(
                    "/old/", data | since | {"customer": self.karim.pk}
                ),
            ):
                page = write(amount=typed, currency=currency)
                self.assertContains(page, question, status_code=422)
                self.assertFalse(Entry.objects.exists())
                self.answer(page)
                self.assertEqual(
                    Entry.objects.values_list("amount", "currency").get(), saved
                )
                Entry.objects.all().delete()
        self.answer(
            self.sell("180", currency="LBP"), currency="LBP"
        )  # it was really that
        self.assertEqual(self.account().owes["LBP"], 180)

    def test_a_sum_in_pounds_worth_less_than_a_dollar_is_questioned(self):
        for typed, question in [
            ("1,000", True),
            ("1,500", True),
            ("8,950", True),
            ("99,999", True),
            ("100,000", False),
        ]:
            for write in (self.sell, self.pay):
                with self.subTest(typed, write=write.__name__):
                    page = write(amount=typed, currency="LBP")
                    self.assertEqual(page.status_code, 422 if question else 302)
                    if question:
                        self.answer(page)
                        self.assertEqual(Entry.objects.get().currency, "USD")
                    Entry.objects.all().delete()

    def paid_now(self, page):
        """Tap "Yes, save" on a question, and read what was written: the sum, and what was paid now."""
        self.assertEqual(
            self.answer(page).status_code, 302
        )  # one question page for one entry, never two
        entry = Entry.objects.last()
        return entry.amount, entry.paid, entry.currency

    def test_a_part_paid_now_may_be_more_than_the_sale(self):
        for amount, currency, paid, question, written in [
            (
                "180",
                "USD",
                "200",
                "Paid now: $200 is more than the sale. Right?",
                (18000, 20000, "USD"),
            ),
            (
                "8,950,000",
                "LBP",
                "50",
                "Paid now: LBP\u00a050 is worth almost nothing. Right?",
                (8950000, 50, "LBP"),
            ),
        ]:
            with self.subTest(paid=paid, currency=currency):
                page = self.sell(amount, currency=currency, paid=paid)
                self.assertEqual(page.context["form"].errors, {"paid": [question]})
                self.assertEqual(self.paid_now(page), written)
        self.assertEqual(self.sell("180", paid="180").status_code, 302)

    def test_what_is_paid_above_a_sale_lowers_an_older_debt_or_stays_as_an_advance(
        self,
    ):
        self.answer(self.sell("180", paid="200"))
        self.assertEqual(self.account().advance, {"USD": 2000, "LBP": 0})
        Entry.objects.all().delete()
        self.sell("100")
        self.answer(self.sell("180", paid="200"))
        self.assertEqual(self.account().owes, {"USD": 8000, "LBP": 0})
        self.assertEqual(self.account().advance, {"USD": 0, "LBP": 0})

    def test_one_page_asks_about_the_total_and_about_the_part_paid_now(self):
        page = self.sell("8,950", currency="LBP", paid="50")  # both were dollars
        self.assertEqual(self.paid_now(page), (895000, 5000, "USD"))
        page = self.sell("500,000", paid="200,000")  # both were pounds
        self.assertEqual(
            page.context["form"].errors,
            {"amount": ["$500,000 is a lot of money. Is it LBP\u00a0500,000?"]},
        )
        self.assertEqual(self.paid_now(page), (500000, 200000, "LBP"))

    def test_a_part_paid_that_an_older_page_sends_in_another_currency_is_refused(self):
        """With a rate too: only the two people know which sum they agreed on. The digits stay."""
        pounds = {"paid": "4,475,000", "paid_currency": "LBP"}
        old_question = (
            "Paid now: $4,475,000 is more than the sale. Is it LBP\u00a04,475,000?"
        )
        for sale, older, typed, currency in [
            ("USD", pounds, "LBP\u00a04,475,000", "USD"),
            ("USD", pounds | {"rate": "89,500"}, "LBP\u00a04,475,000", "USD"),
            ("USD", pounds | {"sure": old_question}, "LBP\u00a04,475,000", "USD"),
            ("LBP", {"paid": "50", "paid_currency": "USD"}, "$50", "LBP"),
            ("USD", {"paid": "4.47", "paid_currency": "LBP"}, "LBP 4.47", "USD"),
            ("USD", {"paid": "50", "paid_currency": "EUR"}, "EUR 50", "USD"),
        ]:
            with self.subTest(older, sale=sale):
                # LBP 180 is strange too. Its question waits: it would change the currency in which to type the part.
                page = self.sell("180", currency=sale, **older)
                self.assertEqual(page.status_code, 422)
                self.assertEqual(
                    page.context["form"].errors,
                    {
                        "paid": [
                            f"The part paid now was typed as {typed}. Write it in {currency}, the currency of this sale."
                        ]
                    },
                )
                self.assertFalse(Entry.objects.exists())
                fields = PageForm(page).fields
                self.assertEqual(
                    (fields["paid"], fields["currency"]), (older["paid"], sale)
                )
        page = self.sell("180", **pounds, rate="89,500")
        self.assertEqual(self.answer(page, paid="50").status_code, 302)
        entry = Entry.objects.get()
        self.assertEqual((entry.paid, entry.currency), (5000, "USD"))

    def test_a_sale_of_an_older_page_with_nothing_to_agree_on_is_saved(self):
        """Its part paid is in the currency of the sale, or the button "Paid" says that it is the total."""
        for older, paid in [
            ({"paid": "50", "paid_currency": "USD", "rate": "89,500"}, 5000),
            ({"pay": "all", "paid": "4,475,000", "paid_currency": "LBP"}, 18000),
        ]:
            with self.subTest(older):
                self.assertEqual(self.sell("180", **older).status_code, 302)
                entry = Entry.objects.last()
                self.assertEqual((entry.paid, entry.currency), (paid, "USD"))

    def test_a_correction_to_another_currency_asks_what_the_part_paid_is_now(self):
        pounds = {"amount": "89,500,000", "currency": "LBP"}
        for paid, question, reply, written in [
            (
                20000,
                "The part paid was $200. Is it now LBP\u00a0200?",
                {"paid": "17,900,000"},
                17900000,
            ),
            (
                100000,  # in full
                "The part paid was $1,000. Is it now LBP\u00a01,000?",
                {},  # "Yes, save": the digits were right, and only the tick was wrong
                1000,
            ),
        ]:
            with self.subTest(paid=paid):
                sale = Entry.objects.create(
                    kind="sale",
                    customer=self.karim,
                    amount=100000,
                    paid=paid,
                    day="2026-01-01",
                )
                page = self.client.get(reverse("correct", args=[sale.id]))
                first = self.answer(page, amount="89,500,000")  # $ is still ticked
                self.assertEqual(
                    first.context["form"].errors,
                    {
                        "amount": [
                            "$89,500,000 is a lot of money. Is it LBP\u00a089,500,000?"
                        ]
                    },
                )
                for asked in (self.answer(page, **pounds), self.answer(first)):
                    self.assertEqual(asked.context["form"].errors, {"paid": [question]})
                self.assertEqual(Entry.objects.last(), sale)
                self.assertEqual(self.answer(asked, **reply).status_code, 302)
                new = Entry.objects.last()
                self.assertEqual(
                    (new.amount, new.currency, new.paid),
                    (89500000, "LBP", written),
                )

    def test_a_question_comes_right_after_the_field_that_it_asks_about(self):
        """On each page that can ask. A question about a field that is not on its page would be seen nowhere."""
        Customer.objects.create(name="Nadia", phone="9613999999")
        sale = Entry.objects.create(
            kind="sale", customer=self.karim, amount=18000, paid=18000, day="2026-01-01"
        )
        Entry.objects.create(
            kind="old", customer=self.karim, amount=10000, day="2026-01-01"
        )
        late = str(timezone.localdate() - timedelta(days=40))
        refund = reverse("write", args=[self.karim.pk, "refund"])
        correct = self.client.get(reverse("correct", args=[sale.id]))
        Entry.objects.create(
            kind="return",
            customer=self.karim,
            amount=3000,
            sale=sale.id,
            day="2026-01-01",
        )
        in_pounds = self.answer(correct, amount="16,110,000", currency="LBP")
        edit = self.client.get(reverse("edit", args=[self.karim.pk]))
        for page, words, control in [
            (self.sell("180", currency="LBP"), "Is it $180?", "currency"),
            (self.sell("180", paid="200"), "more than the sale", "paid"),
            (self.sell("180", day=late), "The date is", "day"),
            (self.pay(amount="40", day=late), "The date is", "day"),
            (
                self.client.post(refund, {"amount": "50", "currency": "USD"}),
                "Money given back",
                "currency",
            ),
            (self.answer(correct, amount="170"), "really paid?", "paid"),
            (in_pounds, "Is it now LBP\u00a0180?", "paid"),
            (in_pounds, "Goods of this sale came back for $30.", "currency"),
            (self.answer(edit, phone="03 999 999"), "Is it right for both?", "phone"),
        ]:
            with self.subTest(words):
                html = page.content.decode()
                shown = re.search(f"<p>[^<]*{re.escape(words)}", html).start()
                before = re.findall(
                    r'<(?:input|select)[^>]* name="(\w+)"', html[:shown]
                )
                self.assertEqual(before[-1], control)

    def test_yes_answers_the_questions_of_its_page_and_no_other(self):
        page = self.pay(amount="895", currency="LBP")
        self.assertContains(page, "Is it $895?", status_code=422)
        page = self.answer(
            page, amount="8,950", currency="LBP"
        )  # the yes was for the first sum
        self.assertContains(page, "Is it $8,950?", status_code=422)
        self.assertFalse(Entry.objects.exists())
        self.assertEqual(self.answer(page).status_code, 302)
        self.assertEqual(Entry.objects.get().amount, 895000)  # "Yes": $8,950

    def test_a_page_with_a_new_question_keeps_the_earlier_answers(self):
        """Else the earlier question comes back after the new one, and the two take turns for ever."""
        first = "LBP\u00a0895 is worth almost nothing. Is it $895?"
        second = "LBP\u00a08,950 is worth almost nothing. Is it $8,950?"
        page = self.pay(amount="895", currency="LBP")
        self.assertEqual(PageForm(page).fields.getlist("sure"), [first])
        page = self.answer(page, amount="8,950", currency="LBP")
        self.assertEqual(PageForm(page).fields.getlist("sure"), [first, second])
        page = self.answer(page, amount="895", currency="LBP")  # the first sum again
        self.assertEqual(page.status_code, 302)  # not asked again
        self.assertEqual(Entry.objects.last().amount, 895)

    def test_an_answer_is_kept_when_the_page_comes_back_with_a_refusal_only(self):
        """Typing a slip after the yes must not lose it: each page that holds a form for questions."""
        Customer.objects.create(name="Nadia", phone="9613999999")
        pages = {
            "payment": self.pay(amount="895", currency="LBP"),
            "sale": self.sell("180", currency="LBP"),
            "customer": self.client.post(
                reverse("edit", args=[self.karim.pk]),
                {"name": "Karim", "phone": "+961 3 999 999"},
            ),
        }
        fields = {
            "payment": {"amount": "6oo"},
            "sale": {"amount": "6oo"},
            "customer": {"name": ""},
        }
        for name, page in pages.items():
            with self.subTest(name):
                asked = PageForm(page).fields.getlist("sure")
                self.assertEqual(len(asked), 1)
                refused = self.answer(page, **fields[name])
                self.assertEqual(refused.status_code, 422)
                self.assertEqual(refused.context["form"].questions, [])
                self.assertEqual(PageForm(refused).fields.getlist("sure"), asked)

    def test_a_correction_asks_only_about_what_changes(self):
        sale = Entry.objects.create(
            kind="sale",
            customer=self.karim,
            amount=20000000,
            paid=15000000,
            day="2026-01-01",
        )
        page = self.client.get(reverse("correct", args=[sale.id]))
        self.answer(page, model="2041")
        new = Entry.objects.last()
        self.assertEqual(
            (new.model, new.amount, new.currency, new.paid),
            ("2041", 20000000, "USD", 15000000),
        )
        page = self.client.get(reverse("correct", args=[new.id]))
        page = self.answer(page, amount="300,000", paid="200")
        self.assertContains(page, "Is it LBP\u00a0300,000?", status_code=422)
        small = Entry.objects.create(
            kind="payment",
            customer=self.karim,
            amount=50000,
            currency="LBP",
            day="2026-01-01",
        )
        page = self.client.get(reverse("correct", args=[small.id]))
        self.assertEqual(self.answer(page, amount="50,000").status_code, 302)
        dollars = Entry.objects.create(
            kind="old", customer=self.karim, amount=50000, day="2026-01-01"
        )  # $500: the same number as LBP 50,000
        page = self.client.get(reverse("correct", args=[dollars.id]))
        self.assertContains(
            self.answer(page, amount="50,000", currency="LBP"),
            "is worth almost nothing",
            status_code=422,
        )

    def take_and_advance(self, currency, amount):
        """Karim took `amount` in one sale, and has `amount` in advance: much goods to bring back, much to give back."""
        for kind, paid in [(Entry.Kind.SALE, 0), (Entry.Kind.PAYMENT, 2 * amount)]:
            Entry.objects.create(
                kind=kind,
                customer=self.karim,
                amount=paid or amount,
                currency=currency,
                day="2026-01-01",
            )

    def test_every_sum_of_every_form_is_read_in_its_own_currency(self):
        """Cents for dollars, whole pounds for pounds: a sum read in the other one is a hundred times wrong."""

        def write(kind):
            return lambda **data: self.client.post(
                reverse("write", args=[self.karim.pk, kind]), data
            )

        def old(**data):
            return self.client.post(
                reverse("old"), data | {"customer": self.karim.pk, "day": "2026-01-01"}
            )

        sums = {"USD": ("1,600.50", 160050), "LBP": ("16,000,000", 16000000)}
        parts = {"USD": ("500.50", 50050), "LBP": ("5,000,000", 5000000)}
        for currency, (typed, amount) in sums.items():
            part, paid = parts[currency]
            for form in (
                self.sell,
                self.pay,
                old,
                write("return"),
                write("discount"),
                write("refund"),
            ):
                Entry.objects.all().delete()
                self.take_and_advance(
                    currency, 10 * amount
                )  # a return and a refund need them
                form(amount=typed, currency=currency)
                entry = Entry.objects.last()
                self.assertEqual(
                    (entry.amount, entry.currency), (amount, currency), entry.kind
                )
                page = self.client.get(reverse("correct", args=[entry.id]))
                self.assertEqual(
                    PageForm(page).fields["amount"], typed
                )  # and shown in it
            Entry.objects.all().delete()
            self.sell("", currency=currency, packs="2", pack_price=typed)
            self.assertEqual(
                (Entry.objects.get().amount, Entry.objects.get().pack_price),
                (2 * amount, amount),
            )
            self.sell(typed, currency=currency, pay="all")
            self.assertEqual(
                (Entry.objects.last().paid, Entry.objects.last().currency),
                (amount, currency),
            )
            Entry.objects.all().delete()
            self.sell(typed, currency=currency, paid=part)
            entry = Entry.objects.get()
            self.assertEqual(
                (entry.amount, entry.currency, entry.paid),
                (amount, currency, paid),
            )
            fields = PageForm(
                self.client.get(reverse("correct", args=[entry.id]))
            ).fields
            self.assertEqual((fields["amount"], fields["paid"]), (typed, part))

    def test_a_question_that_waited_in_a_phone_keeps_the_day_and_everything_typed(self):
        """Typed without network, it comes back with a question hours later. The answer is for this entry only."""
        late = str(timezone.localdate() - timedelta(days=40))
        typed = {
            "id": uuid4(),
            "answer": "message",
            "amount": "895,000",
            "currency": "LBP",
            "day": late,
        }
        page = self.pay(**typed)
        self.assertContains(page, "<p>The date is", status_code=422)
        self.pay(
            id=uuid4(), answer="message", amount="20"
        )  # another one, sent after it
        fields = PageForm(page).fields
        self.assertEqual((fields["amount"], fields["currency"]), ("895,000", "LBP"))
        self.answer(page)
        written = Entry.objects.last()
        self.assertEqual(
            (written.amount, written.currency, str(written.day)),
            (895000, "LBP", late),
        )
        again = self.pay(**typed | {"id": uuid4()})  # the same day, another entry
        self.assertContains(again, "<p>The date is", status_code=422)

    def owe(self, usd=0, lbp=0, customer=None):
        for currency, amount in [("USD", usd), ("LBP", lbp)]:
            if amount:
                Entry.objects.create(
                    kind="old",
                    customer=customer or self.karim,
                    amount=amount,
                    currency=currency,
                    day="2030-06-01",
                )

    def test_a_payment_beside_a_debt_in_the_other_currency_is_saved_after_a_yes(self):
        pounds = "LBP\u00a04,475,000 is more than \u2068Karim\u2069 owes in LBP, and something is still owed in USD. Keep the rest as an advance in LBP?"
        dollars = "$100 is more than \u2068Karim\u2069 owes in USD, and something is still owed in LBP. Keep the rest as an advance in USD?"
        in_pounds = {"amount": "4,475,000", "currency": "LBP"}
        for name, debts, typed, question, owed, owes, advance in [
            (
                "nothing owed in its currency",
                {"usd": 10000},
                in_pounds,
                pounds,
                "$100",
                {"USD": 10000, "LBP": 0},
                {"USD": 0, "LBP": 4475000},
            ),
            (
                "with the rate of an older page",
                {"usd": 10000},
                in_pounds | {"rate": "89,500"},
                pounds,
                "$100",
                {"USD": 10000, "LBP": 0},
                {"USD": 0, "LBP": 4475000},
            ),
            (
                "more than what is owed in its currency",
                {"usd": 5000, "lbp": 4475000},
                {"amount": "100"},
                dollars,
                "$50 and LBP\u00a04,475,000",
                {"USD": 0, "LBP": 4475000},
                {"USD": 5000, "LBP": 0},
            ),
        ]:
            with self.subTest(name):
                Entry.objects.all().delete()
                self.owe(**debts)
                page = self.pay(**typed)
                self.assertEqual(self.asked(page), [question])
                self.assertContains(
                    page,
                    f"Without this payment, \u2068Karim\u2069 owes {owed}.",
                    status_code=422,
                )
                self.assertFalse(Entry.objects.filter(kind="payment").exists())
                self.assertEqual(self.answer(page).status_code, 302)
                self.assertEqual(self.account().owes, owes)
                self.assertEqual(self.account().advance, advance)

    def test_the_sum_that_the_notes_pay_is_saved_in_place_of_an_advance(self):
        self.owe(usd=10000)
        page = self.pay(amount="4,475,000", currency="LBP")
        page = self.answer(page, amount="50", currency="USD")
        self.assertEqual(page.status_code, 302)
        self.assertEqual(self.account().owes, {"USD": 5000, "LBP": 0})
        self.assertEqual(self.account().advance, {"USD": 0, "LBP": 0})

    def test_the_question_on_the_currency_comes_before_the_one_on_the_advance(self):
        self.owe(usd=10000)
        page = self.pay(amount="50", currency="LBP")
        self.assertEqual(
            self.asked(page), ["LBP\u00a050 is worth almost nothing. Is it $50?"]
        )
        page = self.answer(page, currency="LBP")  # ticked again by hand
        self.assertEqual(
            self.asked(page),
            [
                "LBP\u00a050 is more than \u2068Karim\u2069 owes in LBP, and something is still owed in USD. Keep the rest as an advance in LBP?"
            ],
        )

    def test_an_advance_that_was_turned_down_is_asked_about_when_its_sum_is_proposed(
        self,
    ):
        self.owe(usd=10000)
        advance = "LBP\u00a04,475,000 is more than \u2068Karim\u2069 owes in LBP, and something is still owed in USD. Keep the rest as an advance in LBP?"
        page = self.pay(amount="4,475,000", currency="LBP")
        self.assertEqual(self.asked(page), [advance])
        page = self.answer(page, currency="USD")  # and the digits are forgotten
        self.assertEqual(
            self.asked(page),
            ["$4,475,000 is a lot of money. Is it LBP\u00a04,475,000?"],
        )
        page = self.answer(page)
        self.assertEqual(self.asked(page), [advance])
        self.assertFalse(Entry.objects.filter(kind="payment").exists())
        self.assertEqual(self.answer(page).status_code, 302)
        self.assertEqual(self.account().advance, {"USD": 0, "LBP": 4475000})

    def test_a_yes_to_an_advance_holds_when_another_phone_changes_what_is_owed(self):
        self.owe(usd=10000)
        page = self.pay(amount="4,475,000", currency="LBP")
        self.sell("20")
        self.sell("1,000,000", currency="LBP")
        self.assertEqual(self.answer(page).status_code, 302)
        self.assertEqual(self.account().owes, {"USD": 12000, "LBP": 0})
        self.assertEqual(self.account().advance, {"USD": 0, "LBP": 3475000})

    def test_a_corrected_payment_is_asked_about_when_its_change_makes_an_advance(self):
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        self.owe(usd=10000, lbp=4475000)
        self.owe(usd=5000, customer=nadia)
        paid = Entry.objects.create(
            kind="payment",
            customer=self.karim,
            amount=4000000,
            currency="LBP",
            day="2030-06-12",
        )
        page = self.client.get(reverse("correct", args=[paid.id]))
        for change, typed, name, owed in [
            (
                {"amount": "5,000,000"},
                "LBP\u00a05,000,000",
                "Karim",
                "$100 and LBP\u00a04,475,000",
            ),
            (
                {"amount": "500", "currency": "USD"},
                "$500",
                "Karim",
                "$100 and LBP\u00a04,475,000",
            ),
            ({"customer": nadia.pk}, "LBP\u00a04,000,000", "Nadia", "$50"),
        ]:
            with self.subTest(change):
                back = self.answer(page, **change)
                self.assertEqual(len(self.asked(back)), 1)
                self.assertIn(
                    f"{typed} is more than \u2068{name}\u2069 owes in",
                    self.asked(back)[0],
                )
                self.assertContains(
                    back,
                    f"Without this payment, \u2068{name}\u2069 owes {owed}.",
                    status_code=422,
                )
        # All that he owes in LBP: the old version does not count against the new one.
        self.assertEqual(self.answer(page, amount="4,475,000").status_code, 302)

    def test_a_correction_of_the_day_alone_asks_nothing_about_an_advance(self):
        self.owe(usd=10000)
        paid = Entry.objects.create(
            kind="payment",
            customer=self.karim,
            amount=4475000,
            currency="LBP",
            day="2030-06-12",
        )
        page = self.client.get(reverse("correct", args=[paid.id]))
        self.assertEqual(self.answer(page, day="2030-06-10").status_code, 302)
        self.assertEqual(str(Entry.objects.last().day), "2030-06-10")

    def test_every_kind_of_line_can_be_corrected_with_what_its_page_holds(self):
        first = Entry.objects.create(
            kind="sale", customer=self.karim, amount=90000, day="2026-01-01"
        )
        self.take_and_advance("USD", 10000000)
        for line in [
            {"kind": "sale"},
            {
                "kind": "sale",
                "paid": 5000,
                "model": "2041",
                "packs": 3,
                "pack_price": 6000,
            },
            {"kind": "old"},
            {"kind": "payment"},
            {"kind": "return"},
            {"kind": "return", "sale": first.id},
            {"kind": "discount"},
            {"kind": "refund"},
        ]:
            with self.subTest(line):
                entry = Entry.objects.create(
                    customer=self.karim, amount=18000, day="2026-01-02", **line
                )
                entry.refresh_from_db()
                self.answer(
                    self.client.get(reverse("correct", args=[entry.id])), amount="170"
                )
                changed = {
                    "amount": 17000,
                    "id": (new := Entry.objects.last()).id,
                    "replaces": entry.id,
                    "author": new.author_id,
                }
                self.assertEqual(
                    model_to_dict(new, exclude=["number"]),
                    model_to_dict(entry, exclude=["number"]) | changed,
                )

    def test_a_credit_sale_can_move_to_another_customer_or_to_pounds(self):
        self.sell()
        other = Customer.objects.create(name="Karim Haddad")
        self.answer(
            self.client.get(reverse("correct", args=[Entry.objects.last().id])),
            customer=other.pk,
        )
        self.assertEqual(self.account(other).owes["USD"], 18000)
        page = self.client.get(reverse("correct", args=[Entry.objects.last().id]))
        self.answer(page, amount="16,110,000", currency="LBP")
        self.assertEqual(self.account(other).owes, {"USD": 0, "LBP": 16110000})

    def test_a_paid_sale_corrected_asks_what_was_really_paid(self):
        self.sell(pay="all")
        page = self.answer(
            self.client.get(reverse("correct", args=[Entry.objects.get().id])),
            amount="170",
        )
        self.assertContains(page, "Was $180 really paid?", status_code=422)
        self.answer(page)
        self.assertEqual(self.account().advance["USD"], 1000)

    def test_undoing_a_correction_and_undoing_that_brings_the_correction_back(self):
        self.sell("180")
        for amount in ["170", "160"]:
            self.answer(
                self.client.get(reverse("correct", args=[Entry.objects.last().id])),
                amount=amount,
            )
        self.client.post(reverse("cancel", args=[Entry.objects.last().id]))
        self.assertEqual(self.account().owes["USD"], 17000)
        self.client.post(reverse("restore", args=[Entry.objects.last().id]))
        self.assertEqual(
            self.account().owes["USD"], 16000
        )  # what counted just before "Undo", and not the first version

    def test_only_a_cancellation_can_be_written_again(self):
        self.sell("180")
        page = self.client.get(reverse("correct", args=[Entry.objects.get().id]))
        self.answer(page, amount="170")
        answer = self.client.post(reverse("restore", args=[Entry.objects.last().id]))
        self.assertEqual(answer.status_code, 404)
        self.assertEqual(self.account().owes["USD"], 17000)

    def test_a_tap_repeated_after_a_lost_answer_counts_once_and_says_the_same_thing(
        self,
    ):
        """Not "Somebody changed this before you": it was the same person, the first time."""
        self.sell()
        for name, more, said, owed in [
            ("correct", {"amount": "170", "currency": "USD"}, "Corrected: ", 17000),
            ("cancel", {}, "Cancelled: ", 18000),
            ("restore", {}, "Written again: ", 17000),
        ]:
            last, same = Entry.objects.last().id, uuid4()
            if name == "correct":
                more = (
                    PageForm(self.client.get(reverse(name, args=[last]))).fields | more
                )
            for _ in range(2):
                page = self.client.post(
                    reverse(name, args=[last]), more | {"id": same, "answer": "message"}
                )
                self.assertContains(page, said, count=1)
                self.assertContains(page, f'data-done="{same}"')
            self.assertEqual(self.account().owes["USD"], owed)
        self.assertEqual(Entry.objects.count(), 4)

    def test_two_taps_without_the_script_count_once_and_lead_to_the_same_page(self):
        old = {"customer": self.karim.pk, "amount": "420", "currency": "USD"}
        self.client.post("/old/", old | {"day": "2029-12-20"})
        said = self.client.get("/old/?done")
        self.sell()
        self.sell()
        root, sale, other = [e.id for e in Entry.objects.order_by("number")]
        opened = self.client.get(reverse("correct", args=[sale]))
        change = PageForm(self.client.get(reverse("correct", args=[other]))).fields
        for name, entry, fields, title in [
            ("cancel", root, PageForm(said, after='id="said"').fields, "Cancelled"),
            ("cancel", sale, PageForm(opened, after="</form>").fields, "Cancelled"),
            ("correct", other, change | {"amount": "170"}, "Corrected"),
        ]:
            with self.subTest(name, entry=entry):
                url = reverse(name, args=[entry])
                first, second = (self.client.post(url, fields) for _ in range(2))
                self.assertRedirects(second, first.url)
                self.assertContains(self.client.get(second.url), f"<h1>{title}</h1>")
                self.assertEqual(Entry.objects.filter(replaces=entry).count(), 1)

    def test_a_second_tap_without_the_script_while_the_first_is_read_counts_once(self):
        self.sell()
        url, taps = reverse("correct", args=[Entry.objects.get().id]), []
        change = PageForm(self.client.get(url)).fields | {"amount": "170"}

        def slow_book():
            if not taps:
                taps.append("on its way")
                taps[0] = self.client.post(url, change)
            return load_book()

        with mock.patch("book.views.load_book", slow_book):
            answer = self.client.post(url, change)
        self.assertRedirects(answer, taps[0].url)
        self.assertEqual(self.account().owes["USD"], 17000)

    def test_another_sum_on_the_page_of_a_saved_correction_is_refused_in_words(self):
        """Without the script: not saved, and not taken for a second tap either."""
        self.sell()
        url = reverse("correct", args=[Entry.objects.get().id])
        fields = PageForm(self.client.get(url)).fields
        self.client.post(url, fields | {"amount": "170"})
        page = self.client.post(url, fields | {"amount": "160"})
        self.assertContains(page, "Nothing was saved", status_code=409)
        self.assertEqual(self.account().owes["USD"], 17000)

    def test_what_is_said_waits_for_the_next_page_when_the_phone_goes_there(self):
        self.assertNotContains(self.sell(id=uuid4(), answer="done"), "Sale written")
        self.assertContains(self.client.get("/"), "Sale written", count=1)

    def test_a_page_for_no_network_does_not_take_what_waits_to_be_said(self):
        """The phone keeps it after somebody has signed out."""
        self.sell(id=uuid4(), answer="done")
        kept = self.client.get(reverse("offline"))
        self.assertNotContains(kept, "Karim")
        self.assertNotContains(kept, "$180")
        self.assertContains(self.client.get("/"), "Sale written", count=1)

    def test_the_script_of_an_earlier_version_finds_its_places_in_each_page_it_keeps(
        self,
    ):
        """It stops when one is missing, and the phone stays for ever on the version before."""
        for address in ["/", "/sell/", "/old/", self.karim.get_absolute_url()]:
            with self.subTest(address):
                page = self.client.get(address).content.decode()
                line = page.split('id="offline"')[1].split("</p>")[0]
                self.assertIn("<time", line)
        row = self.client.get("/sell/").content.decode().split("data-name=")[1]
        self.assertGreaterEqual(row.split("</a>")[0].count("data-live"), 2)

    def test_several_entries_sent_together_are_counted_in_one_sentence(self):
        for nth in range(1, 4):
            page = self.sell(id=uuid4(), answer="message", nth=nth)
        self.assertContains(page, "3 written")
        self.assertNotContains(page, "Sale written")

    def test_two_people_correct_the_same_line_and_the_second_is_told(self):
        self.sell()
        url = reverse("correct", args=[Entry.objects.get().id])
        early, late = (PageForm(self.client.get(url)).fields for _ in range(2))
        self.client.post(url, early | {"amount": "170"})
        last = Entry.objects.last().id
        for name in ["correct", "cancel"]:
            url = reverse(name, args=[Entry.objects.first().id])
            page = self.client.post(url, late | {"amount": "160"})
            self.assertContains(page, "Nothing was saved", status_code=409)
            self.assertContains(page, f'href="/saved/{last}/"', status_code=409)
            page = self.client.post(url, late | {"answer": "page"})
            self.assertContains(page, f'data-address="/saved/{last}/"', status_code=409)
            page = self.client.post(url, late | {"answer": "message"})
            self.assertContains(page, "Somebody changed this before you", count=1)
        self.assertEqual(self.account().owes["USD"], 17000)

    def reminder(self):
        page = self.client.get(self.karim.get_absolute_url())
        return without_marks(
            unquote(page.context["links"][-1]["url"])
        )  # the English one

    def test_the_reminder_carries_the_unpaid_lines_and_the_total(self):
        self.sell("100")
        self.sell("8,900,000", currency="LBP")
        self.assertIn("https://wa.me/9613123456?text=Hello Karim", self.reminder())
        self.assertIn("Total: $100\nTotal: LBP\u00a08,900,000\n", self.reminder())

    def test_the_reminder_says_what_is_left_and_what_was_paid_in_advance(self):
        self.sell("100")
        self.pay(amount="40")
        self.assertIn(": $60 (of $100)\nTotal: $60\n\nThank you.", self.reminder())
        Entry.objects.create(
            kind="payment",
            customer=self.karim,
            amount=895000,
            currency="LBP",
            day=timezone.localdate(),
        )
        self.assertIn("In your favour: LBP\u00a0895,000", self.reminder())

    # The statement, offered in the line at the bottom or on the page of the entry. Its text is in test_statement.py.

    def offered(self, page):
        """Who gets a statement, and what the English one says."""
        said = page.content.decode()
        names = re.findall(r"WhatsApp to <bdi>(.*?)</bdi>:", said)
        texts = [
            without_marks(unquote(unescape(url)))
            for url in re.findall(r'lang="en" href="(.*?)"', said)
        ]
        return names, texts

    def test_a_payment_offers_the_statement_with_the_sums_after_it(self):
        self.sell("510")
        for amount, left in [("110", "Still to pay:"), ("400", "Nothing left to pay.")]:
            for answer in ("message", ""):  # to queue.js, and without JavaScript
                page = self.pay(amount=amount, answer=answer)
                names, [text] = self.offered(
                    page if answer else self.client.get(page.url)
                )
                self.assertEqual(names, ["Karim"])
                self.assertIn(f"Received today: ${amount}\n", text)
                self.assertIn(left, text)
                Entry.objects.last().delete()
            self.pay(amount=amount)
            self.client.get("/")
        self.assertContains(
            self.client.get("/"), "wa.me", count=0
        )  # said once, and no link in the list itself

    def test_undoing_correcting_or_moving_a_payment_offers_the_statement_again(self):
        self.sell("510")
        page = self.pay(amount="110", answer="message")
        for name, more, said in [
            ("cancel", {}, "6/1: $510\n"),
            ("restore", {}, "6/1: $400 (of $510)\n"),
            ("correct", {"amount": "100"}, "6/1: $410 (of $510)\n"),
        ]:
            Entry.objects.filter(kind="sale").update(day="2026-01-06")
            url = reverse(name, args=[Entry.objects.last().id])
            fields = PageForm(self.client.get(url)).fields if name == "correct" else {}
            page = self.client.post(url, fields | more | {"answer": "message"})
            names, [text] = self.offered(page)
            self.assertEqual(names, ["Karim"], name)
            self.assertIn(said, text.replace("/2026", ""))
        other = Customer.objects.create(name="Karim Haddad")
        url = reverse("correct", args=[Entry.objects.last().id])
        page = self.client.post(
            url,
            PageForm(self.client.get(url)).fields
            | {"customer": other.pk, "answer": "message"},
        )
        names, [text] = self.offered(
            page
        )  # the first one has a wrong statement, and the other one has no number
        self.assertEqual(names, ["Karim Haddad", "Karim"])
        self.assertNotIn("Received", text)
        self.assertContains(page, f'href="/customer/{other.pk}/edit/"')

    def test_nothing_but_a_payment_offers_a_statement(self):
        """A sale does not: nobody asked for it, and the row of the customer gives it in two taps."""
        self.assertEqual(self.offered(self.sell("510", answer="message"))[0], [])
        self.assertEqual(
            self.offered(self.sell("510", paid="110", answer="message"))[0], []
        )
        self.assertEqual(
            self.offered(
                self.client.post(
                    reverse("cancel", args=[Entry.objects.last().id]),
                    {"answer": "message"},
                )
            )[0],
            [],
        )
        page = self.client.post(
            reverse("write", args=[self.karim.pk, "discount"]),
            {"amount": "510", "currency": "USD", "answer": "message"},
        )
        self.assertEqual(self.offered(page)[0], [])
        page = self.pay(
            amount="10", answer="message", nth=2
        )  # several customers at once: "2 written"
        self.assertEqual(self.offered(page)[0], [])

    def test_a_customer_without_a_number_leads_to_the_place_to_type_it_and_back(self):
        Customer.objects.update(phone="")
        self.sell("510")
        page = self.pay(amount="110", answer="message")
        self.assertEqual(self.offered(page), (["Karim"], []))
        edit = reverse("edit", args=[self.karim.pk])
        self.assertRegex(
            page.content.decode(), f'<a [^>]*href="{edit}">Add WhatsApp number</a>'
        )
        back = self.answer(self.client.get(edit), phone="03 123 456")
        self.assertContains(
            self.client.get(back.url), "https://wa.me/9613123456?text=", count=3
        )

    def test_the_statement_of_one_customer_is_a_page_of_its_own_also_when_nothing_is_owed(
        self,
    ):
        for sell, text in [(False, "Nothing left to pay."), (True, "6/1/2025: $510\n")]:
            if sell:
                Entry.objects.create(
                    kind="sale",
                    customer=self.karim,
                    amount=51000,
                    day="2025-01-06",
                )  # years old: a sale typed on that day is questioned
            page = self.client.get(reverse("statement", args=[self.karim.pk]))
            self.assertEqual(
                [link["button"] for link in page.context["links"]],
                ["عربي", "3arabi", "English"],
            )
            self.assertIn(
                text, without_marks(unquote(page.context["links"][-1]["url"]))
            )
        self.client.logout()
        self.assertRedirects(
            self.client.get(page.request["PATH_INFO"]),
            f"/login/?next={page.request['PATH_INFO']}",
        )

    def test_a_cancelled_sale_says_that_its_return_goes_with_it(self):
        self.sell()
        sale = Entry.objects.get().id
        self.client.post(
            reverse("write", args=[self.karim.pk, "return"]),
            {"amount": "60", "currency": "USD", "sale": sale},
        )
        page = self.client.post(
            reverse("cancel", args=[sale]), {"answer": "message"}
        )  # to queue.js: the page of the cancellation is in test_saved.py
        self.assertContains(page, "The return of $60 no longer counts.", count=1)

    def test_each_page_for_no_network_says_only_what_is_true(self):
        for case, text in {
            "?undo": "still in the book",
            "?out": "You are still signed in",
            "?in": "Try again when it is back",
            "?sent": "This is probably not saved",
            "": "This page cannot be shown now",
        }.items():
            page = self.client.get(reverse("offline") + case)
            self.assertContains(page, text)
            self.assertEqual(
                "not saved" in page.content.decode().split("<footer")[0],
                case == "?sent",
            )
            self.assertNotContains(page, "data-signed-in")

    def test_the_invented_customers_have_no_number(self):
        """It would be the number of a stranger, and somebody who tries the notebook would write to him."""
        Entry.objects.all().delete()
        Customer.objects.all().delete()
        call_command("demo", stdout=io.StringIO())
        self.assertEqual({customer.phone for customer in Customer.objects.all()}, {""})
        self.assertNotContains(self.client.get("/"), "wa.me")

    def test_nobody_sees_or_writes_anything_without_signing_in(self):
        self.sell()
        line = Entry.objects.get().id
        self.client.logout()
        for url in [
            "/",
            "/sell/",
            "/old/",
            f"/customer/{self.karim.pk}/",
            f"/customer/{self.karim.pk}/edit/",
            f"/customer/{self.karim.pk}/return/",
            "/pay/",
            f"/line/{line}/",
            f"/line/{line}/cancel/",
            f"/line/{line}/restore/",
            f"/saved/{line}/",
            "/saved/",
            "/export/",
        ]:
            for answer in (
                self.client.get(url),
                self.client.post(url, {"amount": "1", "currency": "USD"}),
            ):
                self.assertRedirects(
                    answer, f"/login/?next={url}", fetch_redirect_response=False
                )
        self.assertEqual(Entry.objects.count(), 1)

    def test_the_browser_keeps_no_answer_in_its_own_cache(self):
        page = self.karim.get_absolute_url()
        answers = {
            "the list of debts": self.client.get("/"),
            "a customer": self.client.get(page),
            "the export": self.client.get("/export/"),
            "made before the views": self.client.get(page.rstrip("/")),
            "a wrong host": self.client.get("/", headers={"host": "example.com"}),
        }
        for name, answer in answers.items():
            with self.subTest(name):
                self.assertEqual(answer.headers["Cache-Control"], "private, no-store")

    def test_a_lost_phone_is_signed_out_and_what_it_sends_is_not_written(self):
        call_command("close_sessions", "rana", stdout=io.StringIO())
        self.assertFalse(Session.objects.exists())
        self.assertRedirects(self.sell(), "/login/?next=/sell/")
        self.assertFalse(Entry.objects.exists())

    def test_wrong_passwords_make_the_name_wait(self):
        cache.clear()
        self.client.logout()
        for _ in range(10):
            self.client.post("/login/", {"username": "rana", "password": "no"})
        page = self.client.post(
            "/login/", {"username": "RANA", "password": "cotton-and-linen"}
        )
        self.assertContains(page, "Too many wrong passwords")
        for n in range(400):  # tries on other names do not push the count out
            SignInForm(
                RequestFactory().post("/login/", REMOTE_ADDR=f"2001:db8:0:{n}::1"),
                {"username": f"nobody {n}", "password": "no"},
            ).is_valid()
        self.assertContains(
            self.client.post("/login/", {"username": "rana", "password": "no"}),
            "Too many wrong passwords",
        )
        cache.clear()
        self.assertRedirects(
            self.client.post(
                "/login/", {"username": "RANA", "password": "cotton-and-linen"}
            ),
            "/",
        )

    def test_the_admin_is_for_the_owner_and_sends_the_others_to_sign_in(self):
        self.assertContains(self.client.get("/admin/", follow=True), "Password")
        self.client.force_login(
            User.objects.create_superuser("Owner", password="silk-and-wool")
        )
        self.assertContains(self.client.get("/admin/book/entry/"), "entries")
        self.assertEqual(
            self.client.get("/admin/book/entry/add/").status_code, 403
        )  # to read only

    def export(self, sheet):
        """The rows of a sheet: for each one, the name of the column and the cell."""
        book = load_workbook(io.BytesIO(self.client.get("/export/").getvalue()))
        header, *rows = book[sheet].iter_rows()
        return [
            {title.value: cell for title, cell in zip(header, row, strict=True)}
            for row in rows
        ]

    def test_the_export_holds_real_numbers_and_real_dates(self):
        """A text that looks like a number is left out of a total, and nothing says so."""
        for amount, currency, day in [
            (150050, "USD", "2026-01-05"),
            (8950000, "LBP", "2026-01-06"),
        ]:  # years old: a sale typed on such a day is questioned
            Entry.objects.create(
                kind="sale",
                customer=self.karim,
                amount=amount,
                currency=currency,
                day=day,
            )
        [karim] = self.export("Customers")
        self.assertEqual(
            (karim["owes USD"].value, karim["owes LBP"].value), (1500.5, 8950000)
        )
        self.assertEqual(
            (karim["owes USD"].number_format, karim["owes LBP"].number_format),
            ("#,##0.00", "#,##0"),
        )
        self.assertEqual(
            (karim["since"].is_date, str(karim["since"].value.date())),
            (True, "2026-01-05"),
        )
        self.assertEqual(
            (karim["phone"].data_type, karim["phone"].value), ("s", "+9613123456")
        )
        self.assertEqual(
            [
                (row["sum"].value, str(row["day"].value.date()))
                for row in self.export("Entries")
            ],
            [(1500.5, "2026-01-05"), (8950000, "2026-01-06")],
        )

    def test_a_name_in_the_export_is_a_text_whatever_it_looks_like(self):
        for name in ["=1+1", "+961", "-5", "@home", "#N/A", "2041", "كريم"]:
            with self.subTest(name):
                Customer.objects.update(name=name)
                self.sell(model=name)
                for cell in (
                    self.export("Customers")[0]["name"],
                    self.export("Entries")[-1]["model"],
                ):
                    self.assertEqual((cell.data_type, cell.value), ("s", name))
        for letter in (
            "\x02\x0b\ufffe\uffff"
        ):  # pasted: Excel refuses such a letter, and the whole file with it
            Customer.objects.update(name=f"Kar{letter}im")
            self.assertEqual(self.export("Customers")[0]["name"].value, "Karim")

    def test_one_export_at_a_time(self):
        """Four impatient taps would take the four threads of the server, and everybody else would wait."""
        with EXPORTING:
            page = self.client.get("/export/")
            self.assertContains(
                page, "Another Excel file is being written", status_code=429
            )
            self.assertContains(self.client.get("/"), "Owed to you")
        with (
            self.assertRaises(OSError),
            self.assertLogs("django.request"),
            mock.patch("book.views.write_xlsx", side_effect=OSError),
        ):
            self.client.get("/export/")
        self.assertEqual(
            self.client.get("/export/").status_code, 200
        )  # a failure does not keep the door closed

    def test_after_midnight_it_is_today_for_the_seller_and_the_moments_stay_in_utc(
        self,
    ):
        """And the year has just changed: a day of last year is written with its year, one of this year without."""
        self.set_clock(
            datetime(2030, 12, 31, 22, 30, tzinfo=UTC)
        )  # 00:30 in Beirut, on 1 January
        self.client.force_login(
            User.objects.get()
        )  # more than 90 days have gone by: the session is over
        self.sell("180", day="2030-12-20")
        self.sell("20", day="")  # without a day of its own: the one of the shop
        self.assertIn(
            "Your account with saysold, 1/1\n\nStill to pay:\n20/12/2030: $180\n1/1: $20\n",
            self.reminder(),
        )
        page = self.client.get(self.karim.get_absolute_url())
        self.assertContains(page, "Owes you since 20 December 2030")
        self.assertContains(page, ">1 January<")
        self.assertContains(page, 'data-written="2031-01-01T00:30:00+02:00"')
        self.assertIn(
            "saysold-2031-01-01.xlsx",
            self.client.get("/export/")["Content-Disposition"],
        )
        self.assertEqual(
            [
                (row["day"].value, row["written at (UTC)"].value)
                for row in self.export("Entries")
            ],
            [
                (datetime(2030, 12, 20), datetime(2030, 12, 31, 22, 30)),
                (datetime(2031, 1, 1), datetime(2030, 12, 31, 22, 30)),
            ],
        )
        self.assertContains(self.client.get("/old/"), 'max="2031-01-01"')
        old = Entry.objects.create(
            kind="old", customer=self.karim, amount=5000, day="2028-02-29"
        )
        self.assertContains(
            self.client.get(reverse("correct", args=[old.id])),
            'value="2028-02-29" max="2031-01-01"',
        )
        for day, status in [
            ("2031-01-02", 302),
            ("2031-01-03", 422),
        ]:  # a phone may be one day ahead, and no more
            self.assertEqual(self.sell("20", day=day).status_code, status)

    def test_the_time_zone_is_the_one_of_the_business(self):
        for given, used in [
            ({}, "Asia/Beirut"),
            ({"SAYSOLD_TIME_ZONE": "Europe/Istanbul"}, "Europe/Istanbul"),
        ]:
            others = {
                name: value
                for name, value in os.environ.items()
                if name not in ("SAYSOLD_TIME_ZONE", "TZ")
            }
            read = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from config import settings; print(settings.TIME_ZONE)",
                ],
                cwd=settings.BASE_DIR,
                env=others
                | {"SAYSOLD_DEBUG": "1", "PYTHONDONTWRITEBYTECODE": "1"}
                | given,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(read.stdout.strip(), used)

    @override_settings(SAYSOLD_NAME="Été & Co / Shop")
    def test_the_name_of_the_file_is_plain(self):
        file = self.client.get("/export/")
        self.assertEqual(
            file["Content-Disposition"],
            f'attachment; filename="ete-co-shop-{timezone.localdate()}.xlsx"',
        )
        with self.settings(SAYSOLD_NAME="محل كريم"):
            self.assertIn(
                f'"saysold-{timezone.localdate()}.xlsx"',
                self.client.get("/export/")["Content-Disposition"],
            )

    def test_the_two_sheets_of_the_export_agree(self):
        sale = Entry.objects.create(
            kind="sale", customer=self.karim, amount=18000, day="2026-01-01"
        )
        Entry.objects.create(
            kind="return",
            customer=self.karim,
            amount=6000,
            day="2026-01-02",
            sale=sale.id,
        )
        other = Customer.objects.create(name="Other Karim")
        self.answer(
            self.client.get(reverse("correct", args=[sale.id])), customer=other.pk
        )
        self.assertEqual(
            [row["owes USD"].value for row in self.export("Customers")], [0, 120]
        )
        self.assertEqual(
            [
                (row["counts"].value, row["customer"].value)
                for row in self.export("Entries")
            ],
            [("no", "Karim"), ("yes", "Other Karim"), ("yes", "Other Karim")],
        )
        self.client.post(
            reverse("cancel", args=[Entry.objects.last().id])
        )  # back to the first Karim
        self.client.post(
            reverse("cancel", args=[Entry.objects.last().id])
        )  # and out of the notebook
        self.assertEqual(
            {row["counts"].value for row in self.export("Entries")}, {"no"}
        )

    def sell_with_a_return(self):
        self.sell()
        sale = Entry.objects.get()
        self.client.post(
            reverse("write", args=[self.karim.pk, "return"]),
            {"amount": "60", "currency": "USD", "sale": sale.id},
        )
        return sale, Entry.objects.last()

    def named_until_undone_twice(self, page):
        """The customers on the page of a return corrected to $50, then after "Undo", then after another "Undo"."""
        said = self.client.get(self.answer(page, amount="50").url)
        names = []
        for _ in range(3):
            self.assertContains(said, "$50</bdi>")
            names += re.findall(r"<h2><bdi>(.*?)</bdi>", said.content.decode())
            said = self.client.post(said.context["undo"], follow=True)
        return names

    def test_a_return_moved_with_its_sale_is_named_with_the_new_customer(self):
        sale, back = self.sell_with_a_return()
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        self.answer(
            self.client.get(reverse("correct", args=[sale.id])), customer=nadia.pk
        )
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(page.context["customer"], nadia)
        self.assertContains(page, reverse("customer", args=[nadia.pk]))
        self.assertNotContains(page, reverse("customer", args=[self.karim.pk]))
        self.assertEqual(self.named_until_undone_twice(page), ["Nadia"] * 3)

    def test_a_return_is_named_with_the_first_customer_again_when_the_move_is_cancelled(
        self,
    ):
        sale, back = self.sell_with_a_return()
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        self.answer(
            self.client.get(reverse("correct", args=[sale.id])), customer=nadia.pk
        )
        self.client.post(reverse("cancel", args=[Entry.objects.last().id]))
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(page.context["customer"], self.karim)

    def test_a_return_whose_sale_is_cancelled_still_opens_and_names_its_customer(self):
        sale, back = self.sell_with_a_return()
        self.client.post(reverse("cancel", args=[sale.id]))
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(page.context["customer"], self.karim)
        self.assertEqual(self.named_until_undone_twice(page), ["Karim"] * 3)

    def proposed(self):
        return self.client.get(reverse("sell")).context["form"]["currency"].value()

    def test_a_cancelled_sale_does_not_decide_the_proposed_currency(self):
        self.sell()
        self.sell("900,000", currency="LBP")
        self.assertEqual(self.proposed(), "LBP")
        self.client.post(reverse("cancel", args=[Entry.objects.last().id]))
        self.assertEqual(self.proposed(), "USD")

    def test_a_sale_corrected_to_another_currency_gives_the_new_one(self):
        self.sell("900,000", currency="LBP")
        page = self.client.get(reverse("correct", args=[Entry.objects.get().id]))
        saved = self.answer(page, amount="180", currency="USD")
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(self.proposed(), "USD")

    def test_a_sale_corrected_by_a_colleague_stays_with_its_first_author(self):
        self.sell("900,000", currency="LBP")
        lbp_sale = Entry.objects.get()
        self.client.force_login(User.objects.create_user("Omar", password="x"))
        self.sell("180")
        page = self.client.get(reverse("correct", args=[lbp_sale.id]))
        self.answer(page, amount="100000")
        self.assertEqual(Entry.objects.last().author.username, "Omar")
        self.assertEqual(self.proposed(), "USD")

    def give(self, kind, customer=None, **data):
        """The form of a return, a discount or money given back, as the page of a customer sends it."""
        return self.client.post(
            reverse("write", args=[(customer or self.karim).pk, kind]),
            {"currency": "USD"} | data,
        )

    def take(self, amount=50000, customer=None):
        """A paid sale, written straight in the book: its goods may still come back."""
        return Entry.objects.create(
            kind=Entry.Kind.SALE,
            customer=customer or self.karim,
            amount=amount,
            paid=amount,
            day="2025-01-01",
        )

    def asked(self, page):
        return page.context["form"].questions

    def test_a_return_that_names_its_sale_is_questioned_above_the_sale_less_its_other_returns(
        self,
    ):
        sale, other_sale = self.take(), self.take()
        self.assertEqual(
            self.give("return", amount="500", sale=other_sale.id).status_code, 302
        )
        page = self.give("return", amount="50,000", sale=sale.id)
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $50,000 is more than can still come back from the sale of 1 Jan 2025 ($500). Right?"
            ],
        )
        self.assertEqual(
            self.give("return", amount="300", sale=sale.id).status_code, 302
        )
        page = self.give("return", amount="300", sale=sale.id)
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $300 is more than can still come back from the sale of 1 Jan 2025 ($200). Right?"
            ],
        )
        self.assertEqual(self.answer(page).status_code, 302)
        self.assertEqual(Entry.objects.last().amount, 30000)

    def test_a_return_that_names_no_sale_is_questioned_above_all_that_the_customer_took(
        self,
    ):
        self.take()
        page = self.give("return", amount="50,000")
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $50,000 is more than \u2068Karim\u2069 took in USD ($500). Right?"
            ],
        )
        self.assertEqual(self.give("return", amount="300").status_code, 302)
        page = self.give("return", amount="300")
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $300 is more than \u2068Karim\u2069 took in USD ($200). Right?"
            ],
        )
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        self.take(customer=nadia)
        self.assertEqual(
            self.give("return", customer=nadia, amount="500").status_code, 302
        )

    def test_a_return_in_pounds_that_is_too_small_and_a_refund_above_the_advance_are_questioned(
        self,
    ):
        self.take()
        page = self.give("return", amount="50", currency="LBP")
        self.assertEqual(
            self.asked(page), ["LBP\u00a050 is worth almost nothing. Is it $50?"]
        )
        self.assertEqual(self.answer(page).status_code, 302)
        saved = Entry.objects.last()
        self.assertEqual(
            (saved.kind, saved.amount, saved.currency), ("return", 5000, "USD")
        )

        Entry.objects.create(
            kind=Entry.Kind.PAYMENT, customer=self.karim, amount=10000, day="2026-01-02"
        )
        page = self.give("refund", amount="500")
        self.assertEqual(
            self.asked(page),
            [
                "Money given back: $500 is more than the advance of \u2068Karim\u2069 in USD ($150). Right?"
            ],
        )
        self.assertEqual(self.answer(page).status_code, 302)
        saved = Entry.objects.last()
        self.assertEqual(
            (saved.kind, saved.amount, saved.currency), ("refund", 50000, "USD")
        )

    def test_a_return_and_a_refund_of_a_customer_with_an_empty_book_are_questioned(
        self,
    ):
        self.assertEqual(
            self.asked(self.give("return", amount="50")),
            [
                "Goods brought back: $50 is more than \u2068Karim\u2069 took in USD ($0). Right?"
            ],
        )
        self.assertEqual(
            self.asked(self.give("refund", amount="50")),
            [
                "Money given back: $50 is more than the advance of \u2068Karim\u2069 in USD ($0). Right?"
            ],
        )

    def take_pounds(self):
        """A credit sale in LBP."""
        return Entry.objects.create(
            kind="sale",
            customer=self.karim,
            amount=17900000,
            currency="LBP",
            day="2026-01-01",
        )

    def test_a_return_in_another_currency_than_its_sale_is_refused_and_nothing_is_saved(
        self,
    ):
        for sale, typed, words in [
            (
                self.take(),
                {"amount": "4,475,000", "currency": "LBP", "rate": "89,500"},
                "Write the goods brought back in USD, the currency of their sale.",
            ),
            (
                self.take_pounds(),
                {"amount": "50", "currency": "USD"},
                "Write the goods brought back in LBP, the currency of their sale.",
            ),
        ]:
            with self.subTest(typed["currency"]):
                page = self.give("return", sale=sale.id, **typed)
                self.assertEqual(
                    [*page.context["form"].errors.values()], [[words]]
                )  # and no question
                fields = PageForm(page).fields
                self.assertEqual(
                    (fields["amount"], fields["currency"], fields["sale"]),
                    (typed["amount"], typed["currency"], str(sale.id)),
                )
                self.assertFalse(Entry.objects.filter(kind="return").exists())

    def test_goods_of_a_sale_in_pounds_worth_almost_nothing_are_questioned_with_no_other_sum(
        self,
    ):
        page = self.give("return", amount="50", sale=self.take_pounds().id)
        page = self.answer(page, currency="LBP")  # refused in $: the same digits again
        self.assertEqual(
            self.asked(page),
            ["Goods brought back: LBP\u00a050 is worth almost nothing. Right?"],
        )
        self.assertFalse(Entry.objects.filter(kind="return").exists())
        self.assertEqual(self.answer(page).status_code, 302)
        saved = Entry.objects.last()
        self.assertEqual(
            (saved.kind, saved.amount, saved.currency), ("return", 50, "LBP")
        )

    def test_a_sale_corrected_to_another_currency_names_the_goods_that_came_back(self):
        """The returns stay as they are written, and the ones of other sales are not named."""
        self.sell("180")
        sale, other = Entry.objects.last(), self.take(10000)
        for amount, whose in [(1000, sale), (2000, sale), (5000, other)]:
            Entry.objects.create(
                kind="return",
                customer=self.karim,
                amount=amount,
                sale=whose.id,
                day="2026-01-02",
            )
        last = Entry.objects.last()
        page = self.client.get(reverse("correct", args=[sale.id]))
        page = self.answer(page, amount="16,110,000")  # $ is still ticked
        self.assertContains(page, "Is it LBP\u00a016,110,000?", status_code=422)
        self.assertNotContains(page, "came back", status_code=422)
        page = self.answer(page)
        self.assertEqual(
            page.context["form"].errors,
            {
                "amount": [
                    "Goods of this sale came back for $30. They stay in USD until you correct them too. Right?"
                ]
            },
        )
        self.assertEqual(Entry.objects.last(), last)
        self.assertEqual(self.answer(page).status_code, 302)
        self.assertEqual(Entry.objects.last().currency, "LBP")

    def test_a_return_whose_sale_has_another_currency_now_is_corrected_in_that_one_only(
        self,
    ):
        back = Entry.objects.create(
            kind="return",
            customer=self.karim,
            amount=3000,
            sale=self.take_pounds().id,
            day="2026-01-02",
        )
        page = self.client.get(reverse("correct", args=[back.id]))
        refused = self.answer(page, day="2026-01-03")
        self.assertContains(
            refused, "Write the goods brought back in LBP", status_code=422
        )
        self.assertEqual(Entry.objects.last(), back)
        saved = self.answer(refused, amount="2,685,000", currency="LBP")
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(self.account().owes, {"USD": 0, "LBP": 15215000})

    def test_a_return_in_pounds_is_not_compared_with_what_was_taken_in_dollars(self):
        self.take()
        page = self.give("return", amount="4,475,000", currency="LBP")
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: LBP\u00a04,475,000 is more than \u2068Karim\u2069 took in LBP (LBP\u00a00). Right?"
            ],
        )

    def test_goods_that_were_turned_down_are_asked_about_when_their_sum_is_proposed(
        self,
    ):
        self.take()
        goods = "Goods brought back: LBP\u00a04,475,000 is more than \u2068Karim\u2069 took in LBP (LBP\u00a00). Right?"
        page = self.give("return", amount="4,475,000", currency="LBP")
        self.assertEqual(self.asked(page), [goods])
        page = self.answer(page, currency="USD")  # and the digits are forgotten
        self.assertEqual(
            self.asked(page),
            ["$4,475,000 is a lot of money. Is it LBP\u00a04,475,000?", goods],
        )
        self.assertEqual(self.answer(page).status_code, 302)
        saved = Entry.objects.get(kind="return")
        self.assertEqual((saved.amount, saved.currency), (4475000, "LBP"))

    def test_a_return_or_a_refund_in_an_unknown_currency_is_refused_and_not_compared(
        self,
    ):
        self.take()
        for kind in ("return", "refund"):
            with self.subTest(kind):
                page = self.give(kind, amount="60,000", currency="EUR")
                self.assertEqual(page.status_code, 422)
                self.assertEqual(list(page.context["form"].errors), ["currency"])

    def test_the_buttons_that_forget_the_rest_and_give_the_advance_back_save_with_one_tap(
        self,
    ):
        """They send a small sum that the app calculated: a question on it would be a question about itself."""
        Entry.objects.create(
            kind=Entry.Kind.SALE,
            customer=self.karim,
            amount=50000,
            currency="LBP",
            day="2026-01-01",
        )
        self.assertEqual(
            self.give("discount", amount="50,000", currency="LBP").status_code, 302
        )
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        Entry.objects.create(
            kind=Entry.Kind.PAYMENT,
            customer=nadia,
            amount=50000,
            currency="LBP",
            day="2026-01-02",
        )
        self.assertEqual(
            self.give(
                "refund", customer=nadia, amount="50,000", currency="LBP"
            ).status_code,
            302,
        )
        self.assertEqual(
            list(
                Entry.objects.filter(kind__in=["discount", "refund"]).values_list(
                    "kind", "amount", "currency"
                )
            ),
            [("discount", 50000, "LBP"), ("refund", 50000, "LBP")],
        )

    def test_a_yes_for_a_return_of_600_does_not_cover_50000(self):
        sale = self.take()
        page = self.give("return", amount="600", sale=sale.id)
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $600 is more than can still come back from the sale of 1 Jan 2025 ($500). Right?"
            ],
        )
        page = self.answer(page, amount="50,000")
        self.assertEqual(page.status_code, 422)
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $50,000 is more than can still come back from the sale of 1 Jan 2025 ($500). Right?"
            ],
        )

    def test_a_return_that_names_its_sale_is_corrected_without_counting_itself(self):
        sale = self.take()
        back = Entry.objects.create(
            kind=Entry.Kind.RETURN,
            customer=self.karim,
            amount=40000,
            sale=sale.id,
            day="2026-01-02",
        )
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(
            self.answer(page, amount="450").status_code, 302
        )  # 450 of 500: its own 400 is not counted against it
        page = self.client.get(reverse("correct", args=[Entry.objects.last().id]))
        page = self.answer(page, amount="50,000")
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $50,000 is more than can still come back from the sale of 1 Jan 2025 ($500). Right?"
            ],
        )

    def test_a_return_that_was_written_with_no_question_is_not_asked_again_unchanged(
        self,
    ):
        self.take()
        loose = Entry.objects.create(
            kind=Entry.Kind.RETURN,
            customer=self.karim,
            amount=5000000,
            day="2026-01-02",
        )  # written when nothing asked: it stays, and is not asked again
        page = self.client.get(reverse("correct", args=[loose.id]))
        self.assertEqual(self.answer(page).status_code, 302)
        page = self.client.get(reverse("correct", args=[Entry.objects.last().id]))
        self.assertEqual(len(self.asked(self.answer(page, amount="60,000"))), 1)

    def test_a_refund_is_corrected_without_counting_itself(self):
        Entry.objects.create(
            kind=Entry.Kind.PAYMENT, customer=self.karim, amount=10000, day="2026-01-01"
        )
        refund = Entry.objects.create(
            kind=Entry.Kind.REFUND, customer=self.karim, amount=4000, day="2026-01-02"
        )
        page = self.client.get(reverse("correct", args=[refund.id]))
        self.assertEqual(
            self.answer(page, amount="100").status_code, 302
        )  # the whole advance
        page = self.client.get(reverse("correct", args=[Entry.objects.last().id]))
        self.assertEqual(
            self.asked(self.answer(page, amount="900")),
            [
                "Money given back: $900 is more than the advance of \u2068Karim\u2069 in USD ($100). Right?"
            ],
        )

    def test_a_return_with_no_sale_moved_to_a_customer_who_took_less_is_questioned(
        self,
    ):
        self.take()
        back = Entry.objects.create(
            kind=Entry.Kind.RETURN, customer=self.karim, amount=40000, day="2026-01-02"
        )
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        self.take(10000, customer=nadia)
        page = self.client.get(reverse("correct", args=[back.id]))
        page = self.answer(page, customer=nadia.pk)
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $400 is more than \u2068Nadia\u2069 took in USD ($100). Right?"
            ],
        )
        omar = Customer.objects.create(name="Omar", phone="9613888888")
        self.take(10000, customer=omar)
        page = self.answer(page, customer=omar.pk)  # a yes for Nadia is no yes for Omar
        self.assertEqual(page.status_code, 422)
        self.assertEqual(
            self.asked(page),
            [
                "Goods brought back: $400 is more than \u2068Omar\u2069 took in USD ($100). Right?"
            ],
        )
        Entry.objects.filter(customer=nadia).delete()
        self.take(customer=nadia)
        self.assertEqual(self.answer(page, customer=nadia.pk).status_code, 302)

    def test_a_return_whose_sale_is_cancelled_is_corrected_with_no_question_on_its_value(
        self,
    ):
        sale, back = self.sell_with_a_return()
        self.client.post(reverse("cancel", args=[sale.id]))
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(self.answer(page, amount="50,000").status_code, 302)

    def test_packs_times_price_above_the_largest_sum_is_refused_and_yes_does_not_pass_it(
        self,
    ):
        sale = self.take()
        data = {"packs": "2000000000", "pack_price": "4,000,000"}
        for currency in ["USD", "LBP", "", "EUR"]:
            with self.subTest(currency=currency):
                page = self.sell("", currency=currency, **data)
                self.assertEqual(page.status_code, 422)
                words = page.context["form"].errors["amount"][0]
                self.assertEqual(
                    words,
                    "The packs and their price give too large a sum. Check them.",
                )
                page = self.sell("", currency=currency, sure=words, **data)
                self.assertEqual(page.status_code, 422)
                self.assertEqual(page.context["form"].errors["amount"], [words])
                fields = PageForm(
                    self.client.get(reverse("correct", args=[sale.id]))
                ).fields
                page = self.client.post(
                    reverse("correct", args=[sale.id]),
                    fields | {"amount": "", "currency": currency, "sure": words} | data,
                )
                self.assertEqual(page.status_code, 422)
                self.assertEqual(page.context["form"].errors["amount"], [words])
        self.assertEqual(Entry.objects.count(), 1)
