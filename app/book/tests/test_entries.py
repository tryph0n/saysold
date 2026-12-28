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
from uuid import UUID, uuid4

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
from book.views import EXPORTING

from .names import DIFFERENT, SAME

User = get_user_model()

# Every test here lives on this day. It is not the one of the real clock, so a page that reads the real clock fails at once,
# and not one night, when a server runs these tests before an update.
NOW = datetime(2030, 6, 15, 9, 0, tzinfo=UTC)


class PageForm(HTMLParser):
    """What a browser would send with the first form of a page, as it stands."""

    def __init__(self, page):
        super().__init__()
        self.fields, self.select = MultiValueDict(), ""
        html = page.content.decode()
        self.feed(html[html.index("<form") : html.index("</form>")])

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
        return make_book(list(Entry.objects.all()))[0].get((customer or self.karim).pk)

    def test_a_sale_raises_the_debt_and_says_so_with_undo(self):
        page = self.client.get(self.sell().url)
        self.assertContains(page, "Sale written: \u2068Karim\u2069, $180, on credit")
        self.assertContains(page, reverse("cancel", args=[Entry.objects.get().id]))
        self.client.post(reverse("cancel", args=[Entry.objects.get().id]))
        self.assertIsNone(self.account())

    def test_undoing_a_cancellation_puts_the_line_back(self):
        self.sell()
        self.client.post(reverse("cancel", args=[Entry.objects.get().id]))
        self.client.post(reverse("restore", args=[Entry.objects.last().id]))
        self.assertEqual(self.account().owes["USD"], 18000)

    def test_the_same_id_sent_twice_counts_once(self):
        same = uuid4()
        for _ in range(
            2
        ):  # both answers name it as done: this is what lets the phone forget it
            self.assertContains(
                self.sell(id=same, answer="message"), f'data-done="{same}"'
            )
        self.assertEqual(Entry.objects.count(), 1)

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

    def test_a_late_payment_answers_the_day_the_rate_and_the_rate_far_from_the_last_once(
        self,
    ):
        self.sell("100")
        Entry.objects.create(
            kind="payment",
            customer=self.karim,
            amount=89500,
            currency="LBP",
            rate=89500,
            day=timezone.localdate(),
        )  # the last rate
        late = str(timezone.localdate() - timedelta(days=40))
        page = self.pay(amount="895,000", currency="LBP", day=late)
        self.assertContains(page, "How many LBP", status_code=422)
        self.assertContains(page, "<p>The date is", status_code=422)
        page = self.answer(page, rate="8,950")
        self.assertContains(page, "The last time it was", status_code=422)
        self.assertNotContains(
            page, "<p>The date is", status_code=422
        )  # the yes to the day came along
        page = self.answer(page)
        self.assertEqual(
            (page.status_code, Entry.objects.last().day, Entry.objects.last().rate),
            (302, timezone.localdate() - timedelta(days=40), 8950),
        )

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
            self.pay(amount="10", answer="message")
            for name in ["cancel", "restore", "correct"]:
                url = reverse(name, args=[Entry.objects.last().id])
                fields = (
                    PageForm(self.client.get(url)).fields if name == "correct" else {}
                )
                self.client.post(url, fields | {"answer": "message"})
        self.assertGreater(len(calculated), 8)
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
        self.client.post(reverse("pay"), PageForm(page).fields | {"amount": "40"})
        self.assertEqual(self.account().owes["USD"], 6000)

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
        return (entry.amount, entry.currency), (entry.paid, entry.paid_currency)

    def test_a_part_paid_now_may_be_more_than_the_sale(self):
        for amount, currency, paid, question, written in [
            (
                "180",
                "USD",
                "200",
                "Paid now: $200 is more than the sale. Right?",
                ((18000, "USD"), (20000, "USD")),
            ),
            (
                "8,950,000",
                "LBP",
                "50",
                "Paid now: LBP\u00a050 is worth almost nothing. Right?",
                ((8950000, "LBP"), (50, "LBP")),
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
        self.assertEqual(self.paid_now(page), ((895000, "USD"), (5000, "USD")))
        page = self.sell("500,000", paid="200,000")  # both were pounds
        self.assertEqual(
            page.context["form"].errors,
            {"amount": ["$500,000 is a lot of money. Is it LBP\u00a0500,000?"]},
        )
        self.assertEqual(self.paid_now(page), ((500000, "LBP"), (200000, "LBP")))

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
        self.assertEqual(
            (entry.paid, entry.paid_currency, entry.rate), (5000, "USD", None)
        )

    def test_a_sale_of_an_older_page_with_nothing_to_agree_on_is_saved(self):
        """Its part paid is in the currency of the sale, or the button "Paid" says that it is the total."""
        for older, paid in [
            ({"paid": "50", "paid_currency": "USD", "rate": "89,500"}, 5000),
            ({"pay": "all", "paid": "4,475,000", "paid_currency": "LBP"}, 18000),
        ]:
            with self.subTest(older):
                self.assertEqual(self.sell("180", **older).status_code, 302)
                entry = Entry.objects.last()
                self.assertEqual(
                    (entry.paid, entry.paid_currency, entry.rate), (paid, "USD", None)
                )

    def test_a_correction_to_another_currency_asks_what_the_part_paid_is_now(self):
        self.somebody_else_brings_a_rate(89500)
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
                    (new.amount, new.currency, new.paid, new.paid_currency),
                    (89500000, "LBP", written, "LBP"),
                )

    def test_a_part_paid_in_the_other_currency_before_is_confirmed_by_a_correction(
        self,
    ):
        """An older version wrote such sales. Their digits must not become the currency of the sale in silence."""
        sale = Entry.objects.create(
            kind="sale",
            customer=self.karim,
            amount=18000,
            paid=895000,
            paid_currency="LBP",
            rate=89500,
            day="2026-01-01",
        )
        page = self.client.get(reverse("correct", args=[sale.id]))
        self.assertEqual(PageForm(page).fields["paid"], "895,000")
        page = self.answer(page, model="2041")
        self.assertEqual(
            page.context["form"].errors,
            {"paid": ["The part paid was LBP\u00a0895,000. Is it now $895,000?"]},
        )
        self.assertEqual(self.answer(page, paid="10").status_code, 302)
        new = Entry.objects.last()
        self.assertEqual((new.paid, new.paid_currency), (1000, "USD"))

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
        in_pounds = self.answer(
            correct, amount="16,110,000", currency="LBP", rate="89,500"
        )
        edit = self.client.get(reverse("edit", args=[self.karim.pk]))
        for page, words, control in [
            (self.sell("180", currency="LBP"), "Is it $180?", "currency"),
            (self.sell("180", paid="200"), "more than the sale", "paid"),
            (self.sell("180", day=late), "The date is", "day"),
            (
                self.pay(amount="895,000", currency="LBP", rate="89,500"),
                "is worth $10. Right?",
                "rate",
            ),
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
        self.sell("2,000")
        page = self.pay(amount="895", currency="LBP", rate="8950")
        self.assertContains(page, "Is it $895?", status_code=422)
        page = self.answer(
            page, amount="895,000", currency="LBP"
        )  # another sum: now the rate counts, and it is wrong
        self.assertContains(
            page, "LBP\u00a0895,000 at 8,950 is worth $100. Right?", status_code=422
        )
        self.assertEqual(self.account().owes["USD"], 200000)
        page = self.answer(page, rate="89,500")
        self.assertContains(page, "is worth $10. Right?", status_code=422)
        self.answer(page)
        self.assertEqual(self.account().owes["USD"], 199000)
        page = self.pay(amount="895,000", currency="LBP", rate="8950")
        page = self.answer(page, rate="8,590")  # corrected with a slip
        self.assertContains(
            page,
            "$1 = LBP\u00a08,590? The last time it was LBP\u00a089,500.",
            status_code=422,
        )
        for typed in [
            "1,500",
            "2,500",
        ]:  # the answer for one sum is not the answer for the next one
            page = self.answer(
                self.sell("180", currency="LBP"), amount=typed, currency="LBP"
            )
            self.assertContains(page, f"Is it ${typed}?", status_code=422)

    def test_a_page_with_a_new_question_keeps_the_earlier_answers(self):
        """Else the earlier question comes back after the new one, and the two take turns for ever."""
        self.sell("2,000")
        first = "LBP\u00a0895 is worth almost nothing. Is it $895?"
        second = "LBP\u00a0895,000 at 8,950 is worth $100. Right?"
        page = self.pay(amount="895", currency="LBP", rate="8950")
        self.assertEqual(PageForm(page).fields.getlist("sure"), [first])
        page = self.answer(page, amount="895,000", currency="LBP")
        self.assertEqual(PageForm(page).fields.getlist("sure"), [first, second])
        page = self.answer(page, amount="895", rate="89,500")  # the first sum again
        self.assertEqual(
            page.context["form"].questions,
            ["LBP\u00a0895 at 89,500 is worth $0.01. Right?"],
        )  # the first question is not asked again
        self.assertEqual(self.answer(page).status_code, 302)
        self.assertEqual(Entry.objects.last().amount, 895)

    def test_an_answer_is_kept_when_the_page_comes_back_with_a_refusal_only(self):
        """Typing a slip after the yes must not lose it: each page that holds a form for questions."""
        Customer.objects.create(name="Nadia", phone="9613999999")
        pages = {
            "payment": self.pay(amount="895", currency="LBP", rate="8950"),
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
        self.assertContains(
            self.answer(page, currency="USD"),
            "The last time it was" if new.rate else "How many LBP",
            status_code=422,
        )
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
                (Entry.objects.last().paid, Entry.objects.last().paid_currency),
                (amount, currency),
            )
            Entry.objects.all().delete()
            self.sell(typed, currency=currency, paid=part)
            entry = Entry.objects.get()
            self.assertEqual(
                (entry.amount, entry.currency, entry.paid, entry.paid_currency),
                (amount, currency, paid, currency),
            )
            fields = PageForm(
                self.client.get(reverse("correct", args=[entry.id]))
            ).fields
            self.assertEqual((fields["amount"], fields["paid"]), (typed, part))

    def test_a_question_that_waited_in_a_phone_keeps_the_day_and_everything_typed(self):
        """Typed without network, it comes back with a question hours later. The answer is for this entry only."""
        self.sell("100")
        yesterday = str(timezone.localdate() - timedelta(days=1))
        typed = {
            "id": uuid4(),
            "answer": "message",
            "amount": "895,000",
            "currency": "LBP",
            "rate": "89,500",
            "day": yesterday,
        }
        page = self.pay(**typed)
        self.assertContains(page, "is worth $10. Right?", status_code=422)
        self.pay(
            id=uuid4(), answer="message", amount="20", day=yesterday
        )  # another one, sent after it
        fields = PageForm(page).fields
        self.assertEqual(
            (fields["amount"], fields["currency"], fields["rate"]),
            ("895,000", "LBP", "89,500"),
        )
        self.answer(page)
        written = Entry.objects.last()
        self.assertEqual(
            (written.amount, written.currency, written.rate, str(written.day)),
            (895000, "LBP", 89500, yesterday),
        )
        again = self.pay(
            **typed | {"id": uuid4(), "rate": "8,950"}
        )  # the same sum, another entry: asked again
        self.assertContains(again, "The last time it was", status_code=422)

    def test_the_rate_is_asked_when_it_is_needed_and_questioned_when_it_is_far(self):
        self.sell("100")
        self.assertContains(
            self.pay(amount="895,000", currency="LBP"),
            "How many LBP for $1 today?",
            status_code=422,
        )
        first = self.pay(
            amount="895,000", currency="LBP", rate="8950"
        )  # the first one: nothing to compare it with
        self.assertContains(
            first, "LBP\u00a0895,000 at 8,950 is worth $100. Right?", status_code=422
        )
        first = self.answer(first, rate="89,500")  # another rate, so another question
        self.assertContains(
            first, "LBP\u00a0895,000 at 89,500 is worth $10. Right?", status_code=422
        )
        self.answer(first)
        far = self.pay(amount="895,000", currency="LBP", rate="8950")
        self.assertContains(far, "The last time it was", status_code=422)
        self.assertEqual(self.account().owes["USD"], 9000)
        self.answer(far)
        self.assertEqual(self.account().owes["USD"], 0)

    def test_an_old_rate_kept_in_a_phone_is_not_recorded_when_it_is_not_needed(self):
        self.sell("100")
        self.pay(amount="50", rate="1500")
        self.assertIsNone(Entry.objects.last().rate)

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
            {"kind": "payment", "rate": 89500},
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
        page = self.answer(page, amount="16,110,000", currency="LBP", rate="89,500")
        self.answer(page)  # "LBP 16,110,000 at 89,500 is worth $180. Right?"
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

    def test_several_entries_sent_together_are_counted_in_one_sentence(self):
        for nth in range(1, 4):
            page = self.sell(id=uuid4(), answer="message", nth=nth)
        self.assertContains(page, "3 written")
        self.assertNotContains(page, "Sale written")

    def test_two_people_correct_the_same_line_and_the_second_is_told(self):
        self.sell()
        url = reverse("correct", args=[Entry.objects.get().id])
        seen_by_both = PageForm(self.client.get(url)).fields
        self.client.post(url, seen_by_both | {"amount": "170"})
        page = self.client.post(url, seen_by_both | {"amount": "160"}, follow=True)
        self.assertContains(page, "Somebody changed this before you")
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
        self.assertIn(
            "In your favour: LBP\u00a0895,000", self.reminder()
        )  # no rate was ever typed

    # The statement, offered in the yellow line. Its text is in test_statement.py.

    def offered(self, page):
        """Who gets a statement in the yellow line, and what the English one says."""
        said = page.content.decode().partition('id="said"')[2].partition("</footer>")[0]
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
                names, [text] = self.offered(page if answer else self.client.get("/"))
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
        self.assertContains(
            page, f'<a class="other alone" href="{edit}">Add WhatsApp number</a>'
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
        page = self.client.post(reverse("cancel", args=[sale]), follow=True)
        self.assertContains(page, "The return of $60 no longer counts.")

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
        self.assertContains(page, "Owes you since 20 Dec 2030")
        self.assertContains(page, "<small>1 Jan</small>")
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

        said = self.client.get(self.answer(page, amount="50").url)
        self.assertContains(said, "return of goods for $50, \u2068Nadia\u2069")
        cancelled = self.client.post(
            reverse("cancel", args=[Entry.objects.last().id]), follow=True
        )
        self.assertContains(cancelled, "return of goods for $50, \u2068Nadia\u2069")
        restored = self.client.post(
            reverse("restore", args=[Entry.objects.last().id]), follow=True
        )
        self.assertContains(restored, "return of goods for $50, \u2068Nadia\u2069")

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

        said = self.client.get(self.answer(page, amount="50").url)
        self.assertContains(said, "return of goods for $50, \u2068Karim\u2069")
        cancelled = self.client.post(
            reverse("cancel", args=[Entry.objects.last().id]), follow=True
        )
        self.assertContains(cancelled, "return of goods for $50, \u2068Karim\u2069")
        restored = self.client.post(
            reverse("restore", args=[Entry.objects.last().id]), follow=True
        )
        self.assertContains(restored, "return of goods for $50, \u2068Karim\u2069")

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
        question = self.answer(page, amount="180", currency="USD", rate="90,000")
        self.assertEqual(self.answer(question).status_code, 302)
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

    def bring_pounds(self, amount="4,475,000", **data):
        return self.give("return", amount=amount, currency="LBP", **data)

    def somebody_else_brings_a_rate(self, rate):
        nadia = Customer.objects.create(name="Nadia", phone="9613999999")
        Entry.objects.create(
            kind="payment", customer=nadia, amount=1, rate=rate, day="2026-01-01"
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
        self.somebody_else_brings_a_rate(89500)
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

    def owe_pounds(self):
        Entry.objects.create(
            kind="old",
            customer=self.karim,
            amount=8950000,
            currency="LBP",
            day="2026-01-01",
        )

    def test_a_return_worth_more_than_what_is_left_on_its_sale_asks_for_the_rate_of_the_rest(
        self,
    ):
        self.owe_pounds()
        self.somebody_else_brings_a_rate(89500)
        sale = self.take(20000)
        page = self.client.get(reverse("write", args=[self.karim.pk, "return"]))
        self.assertEqual(page.context["form"].same, ["LBP"])  # in USD, the rate shows
        page = self.give("return", amount="50", sale=sale.id)
        self.assertEqual(list(page.context["form"].errors), ["rate"])
        self.assertEqual(self.answer(page, rate="89,500").status_code, 302)
        self.assertEqual(self.account().owes, {"USD": 0, "LBP": 4475000})

        Entry.objects.filter(customer__name="Nadia").update(rate=44750)
        self.assertEqual(self.account().owes, {"USD": 0, "LBP": 4475000})

    def test_a_rate_that_shows_but_that_a_return_does_not_need_is_not_saved(self):
        self.owe_pounds()
        self.sell("200")
        sale = Entry.objects.last()
        for rate in ("", "89,500"):
            with self.subTest(rate=rate):
                page = self.give("return", amount="50", sale=sale.id, rate=rate)
                self.assertEqual(page.status_code, 302)
                self.assertIsNone(Entry.objects.last().rate)

    def test_the_correction_of_a_return_keeps_its_place_in_the_day_for_its_rate(self):
        """Written before the payment of the same day, it met the debt that this payment closed later."""
        day = timezone.localdate()
        for number, kind, amount, currency in [
            (1, "return", 895000, "LBP"),
            (2, "payment", 5000, "USD"),
            (3, "old", 5000, "USD"),
        ]:
            Entry.objects.create(
                id=UUID(int=number),
                kind=kind,
                customer=self.karim,
                amount=amount,
                currency=currency,
                day=day,
            )
        page = self.client.get(reverse("correct", args=[UUID(int=1)]))
        self.assertEqual(
            list(self.answer(page, rate="").context["form"].errors), ["rate"]
        )

    def test_the_correction_of_a_return_shows_the_rate_that_only_its_own_place_needs(
        self,
    ):
        """First of its day, it would take the debt that the payment covers, and the refund would not meet it."""
        for number, kind, amount, currency, day, more in [
            (1, "sale", 2000, "USD", "2026-01-01", {"paid": 2000}),
            (2, "old", 1000, "USD", "2026-01-01", {}),
            (3, "payment", 895000, "LBP", "2026-01-02", {"rate": 89500}),
            (4, "return", 200, "USD", "2026-01-02", {"sale": UUID(int=1)}),
            (5, "refund", 90000, "LBP", "2026-01-03", {}),
        ]:
            Entry.objects.create(
                id=UUID(int=number),
                kind=kind,
                customer=self.karim,
                amount=amount,
                currency=currency,
                day=day,
                **more,
            )
        page = self.client.get(reverse("correct", args=[UUID(int=4)]))
        self.assertEqual(page.context["form"].same, [])

    def test_a_late_return_shows_the_rate_that_only_one_place_in_its_day_needs(self):
        """Its id, drawn at the save, gives its place among the payments of its day: the page tries each one."""
        old, day, later = "2025-12-01", "2025-12-20", "2025-12-22"
        for place, lines in {
            "after the payment": [
                ("old", 1000, "USD", old, None),
                ("payment", 895000, "LBP", day, 89500),
                ("refund", 90000, "LBP", "2025-12-21", None),
                ("payment", 90000, "LBP", later, None),
            ],
            "between the two payments": [
                ("old", 895000, "LBP", old, None),
                ("payment", 500, "USD", day, 89500),
                ("payment", 895000, "LBP", day, 89500),
                ("refund", 500, "USD", later, None),
            ],
        }.items():
            customer = Customer.objects.create(name=place)
            first = Entry.objects.count() + 1
            for number, (kind, amount, currency, on, rate) in enumerate(lines, first):
                Entry.objects.create(
                    id=UUID(int=10 * number),
                    kind=kind,
                    customer=customer,
                    amount=amount,
                    currency=currency,
                    day=on,
                    rate=rate,
                )
            with self.subTest(place=place):
                page = self.give("return", customer, amount="", day=day)
                self.assertEqual(page.context["form"].same, [])

    def test_a_return_with_no_sale_is_compared_with_all_that_was_taken_at_its_rate(
        self,
    ):
        self.sell("200")
        self.somebody_else_brings_a_rate(89500)
        page = self.bring_pounds()
        self.assertEqual(list(page.context["form"].errors), ["rate"])
        self.assertEqual(self.asked(page), [])  # its worth is not known yet
        self.assertEqual(self.answer(page, rate="89,500").status_code, 302)
        self.assertEqual(self.account().owes, {"USD": 15000, "LBP": 0})
        self.assertEqual(
            self.asked(self.bring_pounds("17,900,000", rate="89,500")),
            [
                "Goods brought back: LBP\u00a017,900,000 is more than \u2068Karim\u2069 took in all (LBP\u00a013,425,000 at 89,500). Right?"
            ],
        )

    def test_the_correction_of_a_return_shows_its_rate_and_keeps_it(self):
        self.take(20000)
        back = Entry.objects.create(
            kind="return",
            customer=self.karim,
            amount=4475000,
            currency="LBP",
            rate=89500,
            day="2026-01-02",
        )
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(PageForm(page).fields["rate"], "89500")
        self.assertEqual(page.context["form"].same, [])  # style.css hides nothing
        self.assertEqual(self.answer(page, rate="").status_code, 422)
        self.assertEqual(self.answer(page, amount="3,580,000").status_code, 302)
        saved = Entry.objects.last()
        self.assertEqual((saved.amount, saved.rate), (3580000, 89500))

    def test_the_correction_of_a_return_with_no_rate_asks_for_it_when_the_debt_that_it_closed_needs_one(
        self,
    ):
        self.sell("200")
        back = Entry.objects.create(
            kind="return",
            customer=self.karim,
            amount=17900000,
            currency="LBP",
            day=timezone.localdate(),
        )
        self.somebody_else_brings_a_rate(89500)
        self.assertEqual(self.account().owes, {"USD": 0, "LBP": 0})
        page = self.client.get(reverse("correct", args=[back.id]))
        self.assertEqual(page.context["form"].same, ["USD"])
        self.assertEqual(self.answer(page, rate="").status_code, 422)
        self.assertEqual(self.answer(page).status_code, 302)  # the last rate, as shown
        self.assertEqual(Entry.objects.last().rate, 89500)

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

    def test_a_return_with_no_sale_moved_to_a_customer_who_owes_the_other_currency_asks_for_its_rate(
        self,
    ):
        self.somebody_else_brings_a_rate(89500)
        back = Entry.objects.create(
            kind="return",
            customer=self.karim,
            amount=895000,
            currency="LBP",
            day="2026-01-02",
        )
        samir = Customer.objects.create(name="Samir", phone="9613888888")
        in_pounds = {"currency": "LBP", "paid_currency": "LBP", "paid": 895000}
        for goods in ({"amount": 895000} | in_pounds, {"amount": 10000}):
            Entry.objects.create(kind="sale", customer=samir, day="2026-01-01", **goods)
        page = self.client.get(reverse("correct", args=[back.id]))
        page = self.answer(page, customer=samir.pk, rate="")
        self.assertEqual(list(page.context["form"].errors), ["rate"])
        self.assertEqual(self.answer(page, rate="89,500").status_code, 302)
        self.assertEqual(Entry.objects.last().rate, 89500)
        self.assertEqual(self.account(samir).owes, {"USD": 9000, "LBP": 0})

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
