"""The phone without network, in a real browser. See the README."""

import os
import re
import time
from datetime import datetime, timedelta
from unittest import SkipTest, mock
from urllib.parse import quote, unquote

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.signals import request_finished, request_started
from django.test import override_settings, tag
from django.utils import timezone

from book.amounts import read_amount, show_amount, without_marks
from book.ledger import make_book
from book.models import Customer, Entry

from .names import DIFFERENT, SAME

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

# A green run on a CI server must prove the offline queue: no skip there.
ON_CI = bool(os.environ.get("CI"))


User = get_user_model()


@tag("browser")
@override_settings(
    SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False
)  # the test server has no HTTPS
@override_settings(
    SAYSOLD_NAME="saysold", SAYSOLD_COUNTRY_CODE="961", TIME_ZONE="Asia/Beirut"
)  # whatever this computer is set for
class Phone(StaticLiveServerTestCase):
    """A phone with a browser, where Rana has signed in."""

    @classmethod
    def setUpClass(cls):
        if not sync_playwright:
            message = (
                "Playwright is not installed: uv sync, "
                "then uv run playwright install chromium"
            )
            if ON_CI:
                raise ImportError(message)
            raise SkipTest(message)
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = (
            "true"  # Playwright runs an event loop, and Django is prudent
        )
        super().setUpClass()
        cls.under_way = []  # one item for each answer that the server is making
        request_started.connect(cls.answer_begins)
        cls.addClassCleanup(request_started.disconnect, cls.answer_begins)
        request_finished.connect(cls.answer_ends)
        cls.addClassCleanup(request_finished.disconnect, cls.answer_ends)
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        try:
            cls.browser = playwright.chromium.launch()
        except PlaywrightError as error:
            if ON_CI:
                raise
            raise SkipTest(
                "The browser is not installed: uv run playwright install chromium"
            ) from error
        cls.addClassCleanup(cls.browser.close)
        # The queue gives a request up after 20 seconds, and the next entries wait behind it. Now and then the browser
        # leaves a request with no answer when the network comes back while it is sent.
        expect.set_options(timeout=30_000)

    def setUp(self):
        User.objects.create_user("Rana", password="cotton-and-linen")
        self.karim = Customer.objects.create(name="Karim", phone="9613123456")
        self.phone = self.browser.new_context(
            viewport={"width": 375, "height": 667}, has_touch=True
        )
        # Our security policy forbids a style written in the HTML, and what comes from outside: a page that has one is
        # drawn without it, and only this tells.
        self.refused = []
        self.phone.on("console", self.note_what_is_refused)
        self.addCleanup(lambda: self.assertEqual(self.refused, []))
        self.addCleanup(self.let_the_server_finish)
        self.addCleanup(self.phone.close)
        self.page = self.phone.new_page()
        self.accept = lambda dialog: dialog.accept()
        self.page.on("dialog", self.accept)
        self.page.goto(self.live_server_url)
        # Sign in only now: when the service worker becomes active while a page is on its way, clients.claim() passes over
        # this page, and it stays without a controller. For a person this changes nothing: the next page has one.
        self.until(
            "async () => (await navigator.serviceWorker.getRegistration())?.active?.state === 'activated'"
        )
        self.page.get_by_label("Your name").fill("Rana")
        self.page.get_by_label("Password").fill("cotton-and-linen")
        self.page.get_by_role("button", name="Sign in").click()
        expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
        self.until("Boolean(navigator.serviceWorker.controller)")
        self.until(
            "async () => (await (await caches.open('pages')).keys()).length === 3"
        )
        self.waiting = self.page.locator("#waiting li")
        self.said = self.page.locator("#said .said")
        self.title = self.page.locator("main h1")

    def note_what_is_refused(self, message):
        if "Content Security Policy" in message.text:
            self.refused.append(message.text)

    @classmethod
    def answer_begins(cls, **_):
        cls.under_way.append(None)

    @classmethod
    def answer_ends(cls, **_):
        cls.under_way.pop()

    def let_the_server_finish(self):
        """The database is emptied after each test: a page still being made would find entries without their customer."""
        give_up = time.monotonic() + 30
        while self.under_way:
            self.assertLess(time.monotonic(), give_up, "The server still answers")
            time.sleep(0.01)

    def wait_for(self, done, what):
        """Wait until done() is true, and fail after 30 seconds instead of hanging."""
        give_up = time.monotonic() + 30
        while not done():
            self.assertLess(
                time.monotonic(), give_up, f"Still not true after 30 seconds: {what}"
            )
            self.page.wait_for_timeout(50)

    def until(self, javascript):
        """Our security policy forbids Playwright's own wait_for_function: it finds every promise true at once."""
        self.wait_for(lambda: self.page.evaluate(javascript), javascript)

    def sell(self, amount, before_saving=lambda: None):
        self.page.get_by_role("link", name="New sale").tap()
        self.page.get_by_role("button", name="Karim").tap()
        self.page.get_by_label("Total").fill(amount)
        before_saving()
        self.page.get_by_role("button", name="On credit", exact=True).tap()

    def done(self):
        """Leave the page after saving. With a key: a tap at once could be taken for the second one of "Save"."""
        self.page.get_by_role("link", name="Done").press("Enter")

    def correct_it(self):
        """On the page after saving, or in the row of the first screen. With a key, as in done()."""
        self.page.get_by_role("button", name="Correct it").press("Enter")

    def expect_saved(self, words):
        """The page after saving, as the server writes it, says this. The phone writes "data-phone" on its own."""
        expect(
            self.page.locator("main:not([data-phone]) .receipt").first
        ).to_contain_text(words, use_inner_text=True)

    def from_the_list(self, save):
        """Save without network and leave the page: the answer comes to the first screen, in the bar at the bottom."""
        self.cut_the_network()
        save()
        self.done()
        expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
        self.bring_the_network_back()

    def cut_the_network(self):
        # Chrome's own switch lets a request through now and then: what the page sends is stopped as well.
        self.page.route(
            "**/*",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else route.abort()
            ),
        )
        self.phone.set_offline(True)

    def bring_the_network_back(self):
        self.page.unroute("**/*")
        self.phone.set_offline(False)

    def owes(self):
        account = make_book(list(Entry.objects.all())).get(self.karim.pk)
        return account.owes["USD"] if account else 0

    def find(self, name, on=None):
        """Give ".customers" after a tap on "New sale": the page before has a search too, and may still be there."""
        (on or self.page).locator("input[data-search]").fill(name)

    def text_at(self, size):
        self.page.evaluate(f"document.documentElement.style.fontSize = '{size}%'")

    def out_of_reach(self, panel, pieces):
        """Bring each piece into sight, as a person does, and give those that a finger cannot hit or that are cut."""
        return panel.evaluate(
            """(panel, pieces) => [...panel.querySelectorAll(pieces)].filter((it) => {
            if (!it.getClientRects().length) return false;
            it.scrollIntoView({ block: 'end' });
            const range = document.createRange();
            range.selectNodeContents(it);
            const box = it.getBoundingClientRect(), words = it.matches('input, select') ? box : range.getBoundingClientRect();
            const hit = document.elementFromPoint(words.left + words.width / 2, box.top + Math.min(box.height, 20) / 2);
            return !it.contains(hit) && !hit?.contains(it) || words.left < 0 || words.right > innerWidth || it.scrollWidth > it.clientWidth + 1 && it.matches('[inputmode]')
                || it.matches('.sum') && words.height > 1.9 * parseFloat(getComputedStyle(it).fontSize);
        }).map((it) => it.outerHTML)""",
            pieces,
        )

    def pay(self, amount):
        form = self.page.locator("[name=account][open]")
        form.get_by_label("Payment").fill(amount)
        form.get_by_role("button", name="Save payment").tap()

    def debt(self, name, amount=5000, currency="USD", day="2026-01-01"):
        """Written on another phone."""
        customer, _ = Customer.objects.get_or_create(
            name=name, defaults={"phone": "9613000002"}
        )
        return Entry.objects.create(
            kind="old", customer=customer, amount=amount, currency=currency, day=day
        )

    def summary(self, name):
        return self.page.locator("[data-name] summary", has_text=name)

    def open(self, name):
        """His row on the first screen, or "Payment" on his own page."""
        self.summary(name).tap()

    def close_customer(self):
        self.page.locator("[name=account][open] .back").tap()

    def unfold(self, inside="[name=account][open]"):
        """The statement is folded, in an open customer and on his page."""
        share = self.page.locator(f"{inside} .share")
        if share.get_attribute("open") is None:
            share.locator("summary").tap()

    def expect_statement(self, inside, *sentences):
        """The three buttons are there, and their text says this. A finger can hit each of them."""
        if inside not in ("#said", ".receipt"):
            self.unfold(inside)
        for button in ["عربي", "3arabi", "English"]:
            expect(
                self.page.locator(inside).get_by_role("link", name=button)
            ).to_be_visible()
            size = (
                self.page.locator(inside)
                .get_by_role("link", name=button)
                .bounding_box()
            )
            self.assertGreaterEqual(min(size["width"], size["height"]), 44)
        for sentence in sentences:
            self.assertIn(sentence, self.statement(inside))

    def expect_no_statement(self, inside):
        if inside not in ("#said", ".receipt"):
            self.unfold(inside)
        expect(
            self.page.locator(inside).get_by_text("The sums are not sure yet.")
        ).to_be_visible()
        expect(self.page.locator(f"{inside} .send a:visible")).to_have_count(0)

    def look_again(self):
        """The phone was in the pocket, and comes out."""
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

    def open_a_new_copy(self):
        """Open the first screen as the server has it now: the first time renews the copy, the second time shows it."""
        written = 'caches.match(\'/sell/\').then((copy) => copy?.text()).then((page) => page?.match(/data-written="[^"]+"/)[0])'
        before = self.page.evaluate(written)
        self.page.goto(self.live_server_url)
        # The copy and not only the answer: to leave the page in between loses it.
        self.wait_for(
            lambda: self.page.evaluate(written) != before, "the copies are renewed"
        )
        self.page.goto(self.live_server_url)
        self.until("Boolean(timer)")  # its sums are corrected

    def places(self):
        """Where each row is, once drawn: before, a row that the browser has not looked at has a guessed height."""
        return self.page.evaluate("""async () => {
            await new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn)));
            return Object.fromEntries([...document.querySelectorAll('[data-name]:not([hidden])')].map((row) =>
                [row.dataset.name, row.getBoundingClientRect().top]));
        }""")

    def lose_the_answers(self, url):
        """The server gets the form and writes it, and the phone never knows."""
        self.page.route(
            url,
            lambda route: (
                (route.fetch(max_redirects=0), route.abort())
                if route.request.method == "POST"
                else route.fallback()
            ),
        )

    def statement(self, inside="main", button="English"):
        """The text of a WhatsApp link, as the customer reads it. The link itself is never opened."""
        href = (
            self.page.locator(inside)
            .get_by_role("link", name=button)
            .get_attribute("href")
        )
        return without_marks(unquote(href.partition("?text=")[2]))

    def seen(self):
        """The names in the list. A name out of sight is not drawn, so this asks the page and not the screen."""
        return self.page.evaluate(
            "[...document.querySelectorAll('[data-name]')].filter((row) => !row.hidden).map((row) => row.dataset.name)"
        )


class OfflineTest(Phone):
    def test_a_sale_without_network_arrives_once_when_the_network_is_back(self):
        self.cut_the_network()
        self.sell("180")
        self.done()
        expect(self.waiting).to_contain_text("Karim")
        expect(self.page.get_by_text("No network")).to_be_visible()
        self.page.reload()  # the phone is closed and opened again
        expect(self.waiting).to_have_count(1)
        self.assertEqual(self.owes(), 0)
        self.bring_the_network_back()
        expect(self.said).to_contain_text("$180, on credit")
        expect(self.waiting).to_have_count(0)
        expect(self.page.locator("summary", has_text="Karim")).to_contain_text("$180")
        self.assertEqual(self.owes(), 18000)

    def test_an_entry_stays_in_the_phone_until_the_server_names_it_as_done(self):
        hotel = {
            "status": 200,
            "content_type": "text/html",
            "body": "<main>Welcome! Accept to go on</main>",
        }
        not_sent = "Not sent yet. It leaves by itself, and then counts in the sums."
        for name, answer, words in [
            ("not found", {"status": 404, "body": "Not found"}, not_sent),
            ("forbidden", {"status": 403, "body": "Forbidden"}, not_sent),
            ("the page of a hotel Wi-Fi", hotel, not_sent),
            # It may have failed after it wrote.
            (
                "broken",
                {"status": 500, "body": "Error"},
                "No answer yet. It will try again.",
            ),
        ]:
            with self.subTest(name):
                self.page.route(
                    "**/sell/",
                    lambda route: (
                        route.fulfill(**answer)  # noqa: B023 - runs inside this turn
                        if route.request.method == "POST"
                        else route.fallback()
                    ),
                )
                self.sell("180")
                expect(self.title).to_have_text("Sale kept in this phone")
                self.until("Boolean(timer)")  # the answer has come
                expect(self.page.locator(".waits")).to_have_text(words)
                self.assertEqual(self.owes(), 0)
                self.page.unroute("**/sell/")
                self.page.reload()
                self.expect_saved("$180")
                self.assertEqual(self.owes(), 18000)
                self.done()
                expect(self.summary("Karim")).to_contain_text("$180")
                expect(self.waiting).to_have_count(0)
                Entry.objects.all().delete()

    def test_an_entry_that_waits_is_sent_again_without_a_touch(self):
        self.page.clock.install()
        self.page.route(
            "**/sell/",
            lambda route: (
                route.abort() if route.request.method == "POST" else route.fallback()
            ),
        )
        self.sell("180")
        expect(self.page.locator(".waits")).to_have_text(
            "No answer yet. It will try again."
        )
        self.page.unroute("**/sell/")  # the phone is not told that the network is back
        self.page.clock.fast_forward(31_000)
        self.expect_saved("$180")
        expect(self.page.locator(".waits")).to_be_hidden()

    def test_the_waiting_rows_are_the_same_ones_after_each_try(self):
        """Every four seconds: a finger may be on "Remove", and a button that is replaced loses the tap."""
        self.cut_the_network()
        self.sell("180")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.until("Boolean(timer)")
        self.page.evaluate(
            "window.first = [timer, document.querySelector('#waiting li')]"
        )
        self.until("timer !== first[0]")  # tried again
        self.page.wait_for_timeout(300)
        self.assertTrue(self.page.evaluate("first[1].isConnected"))

    def test_an_answer_that_gets_lost_does_not_make_two_sales(self):
        self.page.route(
            "**/sell/",
            lambda route: (
                (route.fetch(max_redirects=0), route.abort())
                if route.request.method == "POST"
                else route.fallback()
            ),
        )
        self.sell("180")
        expect(self.page.locator(".waits")).to_have_text(
            "No answer yet. It will try again."
        )  # and not "Not sent yet"
        self.assertEqual(self.owes(), 18000)  # it arrived, but the phone cannot know
        self.page.unroute("**/sell/")
        self.page.reload()
        self.expect_saved("$180")
        self.assertEqual(self.owes(), 18000)

    def test_an_entry_removed_while_it_is_on_its_way_is_cancelled_on_the_server(self):
        def slowly(route):
            if route.request.method != "POST":
                return route.fallback()
            answer = route.fetch(
                max_redirects=0
            )  # the server has it, the phone does not know yet
            self.page.get_by_role("button", name="Remove").tap()
            expect(self.page.locator("#waiting .removed")).to_have_count(1)
            route.fulfill(
                status=200, content_type="text/html", body=f"<p>{answer.status}</p>"
            )

        self.cut_the_network()
        self.sell("180")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.route("**/sell/", slowly)
        self.bring_the_network_back()
        expect(self.said).to_contain_text("Cancelled: sale of $180")
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 0)

    def test_an_entry_removed_while_its_answer_is_coming_is_cancelled_too(self):
        def slowly(route):
            if route.request.method != "POST":
                return route.fallback()
            answer = route.fetch(max_redirects=0)
            self.page.get_by_role("button", name="Remove").tap()
            expect(self.page.locator("#waiting .removed")).to_have_count(1)
            route.fulfill(
                response=answer
            )  # "Sale written", and the phone could believe that all is done

        self.cut_the_network()
        self.sell("180")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.route("**/sell/", slowly)
        self.bring_the_network_back()
        expect(self.said).to_contain_text("Cancelled: sale of $180")
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 0)

    def test_undo_without_network_says_that_nothing_was_undone_and_stays(self):
        self.sell("1,800")
        self.expect_saved("$1,800")
        self.cut_the_network()
        self.page.get_by_role("button", name="Undo").tap()
        expect(
            self.page.get_by_text(
                "No network. Nothing was undone: it is still in the book."
            )
        ).to_be_visible()
        self.expect_saved("$1,800")
        self.assertEqual(self.owes(), 180000)
        self.bring_the_network_back()
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("Cancelled: sale of $1,800")
        expect(self.said).not_to_contain_text("No network")
        self.assertEqual(self.owes(), 0)
        self.cut_the_network()
        self.said.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text(
            "No network. Nothing was undone: it is still cancelled."
        )

    def test_undo_whose_answer_was_lost_says_that_nobody_knows_and_counts_once(self):
        self.from_the_list(lambda: self.sell("180"))
        expect(self.said).to_contain_text("$180, on credit")
        self.lose_the_answers("**/cancel/")
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("No answer. We do not know if this was done.")
        self.page.unroute("**/cancel/")
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text(
            "Cancelled: sale of $180"
        )  # and not "Somebody changed this before you"
        self.assertEqual((self.owes(), Entry.objects.count()), (0, 2))

    def test_a_correction_without_network_stays_on_its_page_with_what_was_typed(self):
        sale = self.debt("Karim", 18000)
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        self.page.get_by_label("Sum").fill("170")
        self.cut_the_network()
        self.page.get_by_role("button", name="Save").tap()
        expect(
            self.page.get_by_text(
                "No network. This was not saved: the book has not changed."
            )
        ).to_be_visible()
        expect(self.page.get_by_label("Sum")).to_have_value("170")
        self.page.get_by_role("button", name="Cancel this old debt").tap()
        expect(
            self.page.get_by_text(
                "No network. Nothing was undone: it is still in the book."
            )
        ).to_be_visible()
        self.bring_the_network_back()
        self.page.get_by_role("button", name="Save").tap()
        expect(self.said).to_contain_text("Corrected: old debt of $170")
        self.assertEqual(self.owes(), 17000)
        # Without "?done": "Back" and a reload have the copy, and do not wait for a slow network.
        self.assertEqual(self.page.url, f"{self.live_server_url}/")

    def test_what_failed_is_in_sight_under_a_long_form_too(self):
        sale = Entry.objects.create(
            kind="sale", customer=self.karim, amount=18000, paid=5000, day="2026-01-01"
        )
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.cut_the_network()
        self.page.get_by_role("button", name="Save").tap()
        expect(
            self.page.get_by_text("This was not saved: the book has not changed.")
        ).to_be_in_viewport(ratio=1)

    def test_the_other_things_to_do_on_the_page_of_a_customer_are_easy_to_tap(self):
        self.debt("Karim")
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        heights = self.page.evaluate(
            "[...document.querySelectorAll('.links a, .links button')].map((one) => one.offsetHeight)"
        )
        self.assertEqual(len(heights), 3)
        self.assertGreaterEqual(min(heights), 44)

    def test_another_sum_after_a_lost_answer_is_not_taken_for_the_first_one(self):
        sale = self.debt("Karim", 18000)
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        self.lose_the_answers("**/line/**")
        self.page.get_by_label("Sum").fill("170")
        self.page.get_by_role("button", name="Save").tap()
        expect(
            self.page.get_by_text("We do not know if this was done.")
        ).to_be_visible()
        self.page.unroute("**/line/**")
        self.page.get_by_label("Sum").fill("160")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.said.last).to_contain_text(
            "Nothing was saved. Look at it again."
        )  # and not "Corrected", which would be about $170
        expect(self.summary("Karim")).to_contain_text("$170")

    def test_an_ended_session_leads_to_the_sign_in_page_and_back(self):
        sale = self.debt("Karim", 18000)
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        self.page.get_by_label("Sum").fill("170")
        Session.objects.all().delete()
        self.page.get_by_role("button", name="Save").tap()
        self.page.get_by_label("Your name").fill("Rana")
        self.page.get_by_label("Password").fill("cotton-and-linen")
        self.page.get_by_role("button", name="Sign in").tap()
        expect(self.page.get_by_label("Sum")).to_have_value(
            "180"
        )  # the line as it is: nothing was saved, and it shows
        self.assertEqual(self.owes(), 18000)

    def test_an_entry_corrected_later_keeps_the_day_when_it_was_written(self):
        written = timezone.localdate() - timedelta(days=6)
        self.page.clock.install(
            time=datetime.combine(written, datetime.min.time()).replace(hour=12)
        )
        self.cut_the_network()
        self.sell("1.5000")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.clock.set_system_time(datetime.now())
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.waiting).to_contain_text("is not clear")
        self.correct_it()
        self.page.get_by_label("Total").fill("1,500")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.expect_saved("$1,500")
        self.assertEqual(Entry.objects.get().day, written)

    def test_an_entry_from_a_phone_ahead_of_the_server_is_corrected_in_a_date_field(
        self,
    ):
        today = timezone.localdate()
        self.page.clock.install(
            time=datetime.combine(
                today + timedelta(days=5), datetime.min.time()
            ).replace(hour=12)
        )
        self.cut_the_network()
        self.sell("150")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.clock.set_system_time(datetime.now())
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.waiting).to_contain_text("Check the date")
        self.correct_it()
        expect(self.page.get_by_label("Date", exact=True)).to_have_value(
            str(today + timedelta(days=5))
        )
        date = self.page.get_by_label("Date", exact=True)
        date.fill("")  # queue.js would put the first day back: the page must not let it
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        expect(date).to_be_visible()
        self.assertTrue(
            self.page.evaluate("document.forms[0].day.validity.valueMissing")
        )
        self.assertFalse(Entry.objects.exists())
        date.fill(str(today))
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.expect_saved("$150")
        self.assertEqual(Entry.objects.get().day, today)

    def test_a_question_hours_later_keeps_everything_and_is_answered_for_one_entry_only(
        self,
    ):
        self.debt("Karim", 10000)
        self.open_a_new_copy()
        written = timezone.localdate() - timedelta(days=1)
        self.page.clock.install(
            time=datetime.combine(written, datetime.min.time()).replace(hour=12)
        )
        self.cut_the_network()
        for amount in ["4,475,000", "2,000,000"]:
            self.open("Karim")
            form = self.page.locator("[name=account][open]")
            form.locator("fieldset label", has_text="LBP").tap()
            self.pay(amount)
            self.done()
            expect(self.waiting.filter(has_text=amount)).to_have_count(1)
        self.sell("180")
        self.done()
        expect(self.waiting).to_have_count(3)
        self.page.clock.set_system_time(datetime.now())
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.page.locator("#waiting .asked")).to_have_count(2)
        expect(self.waiting).to_have_count(2)  # the sale has left
        question = self.page.locator(
            "#waiting .asked",
            has_text="LBP\u00a04,475,000 is more than \u2068Karim\u2069 owes in LBP",
        )
        # With two questions the bottom bar is full: they move up when "No network" goes away, and a tap can miss.
        expect(self.page.locator("#offline")).to_be_hidden()
        question.get_by_role("button", name="Correct it").tap()
        expect(self.page.get_by_label("Sum")).to_have_value("4,475,000")
        expect(self.page.locator("[name=currency][value=LBP]")).to_be_checked()
        self.page.get_by_role("button", name="Yes, save").tap()
        self.expect_saved("LBP\u00a04,475,000")
        self.done()
        expect(self.page.locator("#waiting .asked")).to_have_count(
            1
        )  # the other one still asks
        self.assertEqual(
            list(
                Entry.objects.exclude(kind="old").values_list(
                    "kind", "amount", "currency", "day"
                )
            ),
            [("sale", 18000, "USD", written), ("payment", 4475000, "LBP", written)],
        )

    def test_the_part_paid_now_shows_the_currency_of_the_sale_on_each_page(self):
        def follows_the_sale():
            label = self.page.locator("label", has=self.page.locator("#paid"))
            for currency in ["LBP", "$"]:
                self.page.locator(".sum fieldset label", has_text=currency).tap()
                expect(label).to_have_text(
                    f"Paid now, in {currency}", use_inner_text=True
                )

        self.page.get_by_role("link", name="New sale").tap()
        self.page.get_by_role("button", name="Karim").tap()
        follows_the_sale()
        self.page.get_by_label("Total").fill("180")
        self.page.get_by_label("Paid now").fill("200")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        expect(self.page.locator(".receipt .problem")).to_have_text(
            "Paid now: $200 is more than the sale. Right?"
        )
        self.correct_it()
        expect(self.page.get_by_label("Paid now")).to_have_value("200")
        follows_the_sale()
        self.page.get_by_role("button", name="Yes, save").tap()
        self.expect_saved("$200 paid now")
        sale = Entry.objects.get()
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        expect(self.page.get_by_label("Paid now")).to_have_value("200")
        follows_the_sale()

    def test_a_part_paid_in_another_currency_that_waited_in_a_phone_is_corrected_and_saved_once(
        self,
    ):
        def as_an_older_page():
            self.page.get_by_label("Paid now").fill("4,475,000")
            self.page.locator("form.sell").evaluate(
                """(form) => form.insertAdjacentHTML(
                    "beforeend", '<input type="hidden" name="paid_currency" value="LBP">')"""
            )

        self.sell("180", before_saving=as_an_older_page)
        expect(self.page.locator(".receipt .problem")).to_have_text(
            "The part paid now was typed as LBP\u00a04,475,000. Write it in USD, the currency of this sale."
        )
        self.assertFalse(Entry.objects.exists())
        self.correct_it()
        expect(self.page.get_by_label("Paid now")).to_have_value("4,475,000")
        self.page.get_by_label("Paid now").fill("50")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.expect_saved("$50 paid now")
        self.done()
        expect(self.waiting).to_have_count(0)
        sale = Entry.objects.get()
        self.assertEqual((sale.amount, sale.currency, sale.paid), (18000, "USD", 5000))

    def test_two_things_to_say_about_one_entry_are_two_sentences(self):
        self.sell(
            "1.5000",
            before_saving=lambda: self.page.get_by_label("Paid now").fill("500,000"),
        )
        problem = self.page.locator(".receipt .problem")
        expect(problem).to_have_text(
            "“1.5000” is not clear. Write it like 1500 or 1,500.50. "
            "Paid now: $500,000 is a lot of money. Right?"
        )
        self.assertTrue(self.looks_wrong(problem))  # one of them is a refusal

    def looks_wrong(self, place):
        """It has the colour of an error, on its edge or in its words."""
        return place.evaluate("""(place) => {
            const probe = document.body.appendChild(document.createElement("i"));
            probe.style.color = "var(--alert)";
            const alert = getComputedStyle(probe).color;
            probe.remove();
            return [place, ...place.querySelectorAll("p")].some((one) => {
                const { color, borderInlineStartColor } = getComputedStyle(one);
                return [color, borderInlineStartColor].includes(alert);
            });
        }""")

    def test_a_question_does_not_look_like_an_error_and_a_refusal_does(self):
        for amount, words, wrong in [
            ("200,000", "Is it LBP\u00a0200,000?", False),
            ("1.5000", "is not clear", True),
        ]:
            with self.subTest(amount):
                self.sell(amount)
                for place in [".receipt .problem", ".sell .problem", "#waiting li"]:
                    message = self.page.locator(place)
                    expect(message).to_contain_text(words)
                    self.assertEqual(self.looks_wrong(message), wrong, place)
                    if place == ".receipt .problem":
                        self.correct_it()
                    elif place == ".sell .problem":
                        self.page.goto(self.live_server_url)
                self.page.get_by_role("button", name="Remove").tap()
                expect(self.waiting).to_have_count(0)

    def test_a_question_far_down_a_form_comes_into_sight(self):
        sale = Entry.objects.create(
            kind="sale", customer=self.karim, amount=18000, paid=18000, day="2026-01-01"
        )
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        self.page.evaluate("document.documentElement.style.fontSize = '200%'")
        self.page.get_by_label("Sum").fill("170")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.page.get_by_text("Was $180 really paid?")).to_be_in_viewport(
            ratio=1
        )

    def test_several_entries_that_leave_together_are_counted(self):
        self.cut_the_network()
        for amount in ["10", "20", "30"]:
            self.sell(amount)
            self.done()
            expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
        self.page.locator("#waiting summary").tap()
        self.waiting.filter(has_text="20").get_by_role("button", name="Remove").tap()
        expect(self.page.locator("#waiting .removed")).to_have_count(1)
        self.sell("40")
        self.done()
        expect(self.waiting).to_have_count(4)
        self.bring_the_network_back()
        expect(self.waiting).to_have_count(0)
        expect(self.said).to_have_text("3 written")  # and not the one that was removed
        self.assertEqual(self.owes(), 8000)

    def test_a_refused_entry_says_why_and_opens_again_as_it_was_typed(self):
        self.sell("1.5000")
        expect(self.page.locator(".receipt .problem")).to_contain_text("is not clear")
        self.correct_it()
        expect(self.page.get_by_label("Total")).to_have_value("1.5000")
        self.page.get_by_label("Total").fill("1,500")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.expect_saved("$1,500")
        self.done()
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 150000)

    def test_each_old_debt_of_a_series_is_visibly_written_or_visibly_refused(self):
        self.page.goto(f"{self.live_server_url}/old/")
        for typed, seen in [("300", self.said), ("1.5000", self.waiting)]:
            self.page.get_by_role("button", name="Karim").tap()
            self.page.get_by_label("Still owed").fill(typed)
            self.page.get_by_label("Since").fill("2026-01-05")
            self.page.get_by_role("button", name="Save old debt").tap()
            expect(seen).to_contain_text(
                typed
            )  # on this same page, ready for the next debt
        self.assertEqual(self.owes(), 30000)

    def test_undo_in_the_bar_keeps_an_old_debt_that_is_half_typed(self):
        """The bar is out of the way while a customer is chosen, and comes back with the list."""
        self.lose_the_answers("**/sell/")
        self.sell("180")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.goto(f"{self.live_server_url}/old/")
        self.page.get_by_role("button", name="Karim").tap()
        typed = self.page.get_by_label("Still owed")
        typed.fill("300")
        self.page.unroute("**/sell/")
        self.page.evaluate("exchange()")
        expect(self.said).to_contain_text("Sale written")
        self.page.get_by_role("button", name="Other customer").tap()
        self.said.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("Cancelled")
        self.page.get_by_role("button", name="Karim").tap()
        expect(typed).to_have_value("300")
        self.page.get_by_label("Since").fill("2026-01-05")
        self.page.get_by_role("button", name="Save old debt").tap()
        expect(self.said).to_contain_text("$300")
        self.assertEqual(self.owes(), 30000)

    def test_a_sale_is_shown_and_sent_before_the_page_has_finished_loading(self):
        """An iPhone waits for every file of the page before it says "pageshow", and one of them may never come."""
        held = []
        self.page.route("**/never", lambda route: held.append(route))
        never = "addEventListener('DOMContentLoaded', () => document.body.append(Object.assign(new Image(), {src: '/never'})))"
        self.sell("180", before_saving=lambda: self.page.add_init_script(never))
        self.expect_saved("$180")
        self.assertEqual(self.page.evaluate("document.readyState"), "interactive")
        self.assertEqual(self.owes(), 18000)
        held[0].abort()

    def test_a_day_without_network_with_somebody_new_makes_one_customer(self):
        self.cut_the_network()
        for amount in ["200", "50"]:
            self.page.get_by_role("link", name="New sale").tap()
            self.find("Nadia", on=self.page.locator(".customers"))
            self.page.locator("input[data-search]").press(
                "Enter"
            )  # nobody matches: the same as the button
            self.page.get_by_label("Total").fill(amount)
            self.page.get_by_role("button", name="On credit", exact=True).tap()
            self.done()
        self.find("Nadia")
        self.page.get_by_text("Payment from a new customer: Nadia").tap()
        self.pay("80")
        self.done()
        expect(self.waiting).to_have_count(3)
        self.find(
            "Karim"
        )  # he owed nothing at the last connection, and has just bought: his payment waits too
        self.page.locator("[data-name] summary", has_text="Karim").tap()
        self.pay("30")
        self.done()
        expect(self.waiting).to_have_count(4)
        self.bring_the_network_back()
        expect(self.waiting).to_have_count(0)
        nadia = Customer.objects.get(name="Nadia")
        accounts = make_book(list(Entry.objects.all()))
        self.assertEqual(
            (accounts[nadia.pk].owes["USD"], accounts[self.karim.pk].advance["USD"]),
            (17000, 3000),
        )

    def test_a_sum_typed_for_somebody_does_not_stay_for_the_next_one(self):
        for name in ["Nadim", "Rami", "Samir", "Walid", "Ziad"]:
            Customer.objects.create(name=name, phone="9613000002")
        self.page.reload()
        self.until("document.querySelectorAll('[data-name]').length === 6")
        self.find("i")
        for name in ["Karim", "Samir"]:
            if name == "Samir":
                self.close_customer()
            expect(self.page.get_by_role("link", name="New sale")).to_be_in_viewport(
                ratio=1
            )
            self.page.locator("[data-name] summary", has_text=name).tap()
            form = self.page.locator("[name=account][open]")
            expect(form.get_by_role("button", name="Save payment")).to_be_in_viewport(
                ratio=1
            )
            expect(form.get_by_label("Payment")).to_have_value("")
            form.get_by_label("Payment").fill("77")
        self.page.locator("[name=account][open]").get_by_role(
            "button", name="Save payment"
        ).tap()
        self.expect_saved("Samir")
        self.assertEqual(Entry.objects.get().customer.name, "Samir")

    # One payment form serves everybody: it must never pay for the customer who was opened before.

    def two_customers(self):
        Customer.objects.create(name="Samir", phone="9613000002")
        self.page.reload()
        self.until("document.querySelectorAll('[data-name]').length === 2")
        self.find("m")  # shows both, though they owe nothing

    def paid(self):
        return list(
            Entry.objects.filter(kind="payment").values_list("customer__name", "amount")
        )

    def test_a_payment_is_for_the_last_customer_opened(self):
        self.two_customers()
        self.open("Karim")
        self.close_customer()
        self.open("Samir")
        self.pay("50")
        self.expect_saved("Samir")
        self.assertEqual(self.paid(), [("Samir", 5000)])

    def test_a_payment_is_for_the_last_customer_opened_without_network_too(self):
        self.two_customers()
        self.cut_the_network()
        self.open("Karim")
        self.close_customer()
        self.open("Samir")
        self.pay("50")
        self.done()
        expect(self.waiting).to_contain_text("Samir")
        self.bring_the_network_back()
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.paid(), [("Samir", 5000)])

    def test_a_payment_of_somebody_new_is_not_for_the_customer_opened_before(self):
        self.two_customers()
        self.open("Karim")
        self.close_customer()
        self.find("Nadia")
        self.page.get_by_text("Payment from a new customer: Nadia").tap()
        self.pay("50")
        self.expect_saved("Nadia")
        self.assertEqual(self.paid(), [("Nadia", 5000)])

    def test_the_payment_form_takes_the_currency_of_each_customer(self):
        self.two_customers()
        for customer, currency in zip(
            Customer.objects.all(), ["LBP", "USD"], strict=True
        ):  # Karim, then Samir
            Entry.objects.create(
                kind="old",
                customer=customer,
                amount=8950000,
                currency=currency,
                day="2026-01-01",
            )
        self.page.goto(self.live_server_url)
        self.until(
            "document.querySelectorAll('[data-name]:not([hidden])').length === 2"
        )
        for name, currency in [("Karim", "LBP"), ("Samir", "USD"), ("Karim", "LBP")]:
            self.open(name)
            expect(
                self.page.locator(
                    f"[name=account][open] [name=currency][value={currency}]"
                )
            ).to_be_checked()
            self.close_customer()

    def tick(self, currency):
        self.page.locator(".sum fieldset label:visible", has_text=currency).tap()

    def test_the_sentence_on_other_notes_follows_the_ticked_currency_and_the_customer(
        self,
    ):
        self.debt("Karim", 4475000, "LBP")
        self.debt("Samir", 10000)
        sentence = self.page.get_by_text("Paid with other notes?")

        def follows_the_tick_on_his_page():
            self.page.goto(self.live_server_url + self.karim.get_absolute_url())
            self.open("Karim")
            expect(sentence).to_be_hidden()
            self.tick("$")
            expect(sentence).to_be_visible()
            self.tick("LBP")
            expect(sentence).to_be_hidden()
            self.close_customer()  # or the same address would show him open again

        self.open_a_new_copy()
        follows_the_tick_on_his_page()
        self.cut_the_network()
        follows_the_tick_on_his_page()
        self.page.goto(self.live_server_url)
        for name, owed, other in [
            ("Karim", "LBP", "$"),
            ("Samir", "$", "LBP"),
            ("Karim", "LBP", "$"),
        ]:
            self.open(name)
            expect(sentence).to_be_hidden()
            self.tick(other)
            expect(sentence).to_be_visible()
            self.tick(owed)
            expect(sentence).to_be_hidden()
            self.tick(other)
            self.close_customer()

        self.debt("Karim", 5000)  # now he owes in both
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.summary("Karim")).to_contain_text("$50")
        self.open("Karim")
        self.tick("$")
        expect(sentence).to_be_hidden()

    def test_a_return_takes_the_currency_of_its_sale_and_is_refused_in_another_one(
        self,
    ):
        sale = Entry.objects.create(
            kind="sale",
            customer=self.karim,
            amount=17900000,
            currency="LBP",
            day="2026-01-01",
        )
        self.page.goto(f"{self.live_server_url}/customer/{self.karim.pk}/return/")
        dollars, pounds = (
            self.page.locator(f"[name=currency][value={one}]") for one in ("USD", "LBP")
        )
        expect(dollars).to_be_checked()
        self.page.get_by_label("From which sale?").select_option(str(sale.id))
        expect(pounds).to_be_checked()

        self.page.locator(".sum fieldset label", has_text="$").tap()
        self.page.get_by_label("Sum").fill("50")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.page.locator(".receipt .sum")).to_have_text("$50")
        expect(self.page.locator(".receipt .problem")).to_have_text(
            "Write the goods brought back in LBP, the currency of their sale."
        )
        self.correct_it()
        expect(dollars).to_be_checked()  # as it was typed
        self.page.locator(".sum fieldset label", has_text="LBP").tap()
        self.page.get_by_label("Sum").fill("4,475,000")
        self.page.get_by_role("button", name="Save").tap()
        self.expect_saved("LBP\u00a04,475,000")
        self.done()
        expect(self.waiting).to_have_count(0)
        back = Entry.objects.get(kind="return")
        self.assertEqual(
            (back.amount, back.currency, back.sale), (4475000, "LBP", sale.id)
        )

    # What the phone shows, compared with what the server knows.

    def test_old_sums_say_their_age_until_the_new_ones_are_here(self):
        self.debt("Karim", 51000)
        early = timezone.now().replace(hour=5, minute=5) - timedelta(days=3)
        with mock.patch("django.utils.timezone.now", return_value=early):
            self.open_a_new_copy()
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=40000, day="2026-01-02"
        )  # on another phone
        held = []
        self.page.route(
            "**/*",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                or "/static/" in route.request.url
                else held.append(route)
            ),
        )
        self.page.goto(self.live_server_url)
        written = self.page.locator("header .written")
        beside = self.page.locator(".debt .written")  # the bottom bar is away
        expect(written).to_have_text(re.compile(rf"^{early:%b} {early.day}, \d:05$"))
        self.open("Karim")  # somebody is quicker than the network
        self.page.get_by_label("Payment").fill("1")
        expect(self.summary("Karim")).to_contain_text("$510")
        expect(beside).to_be_visible()
        expect(beside).to_have_text(
            re.compile(rf"^Sums from {early:%b} {early.day}, \d:05$")
        )
        expect(self.page.locator("#offline")).to_have_text(
            "No network. What you write is kept here."
        )
        for route in held:
            route.abort()
        self.page.unroute("**/*")
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.summary("Karim")).to_contain_text(
            "$110"
        )  # in place: the customer is still open, and the sum typed is there
        expect(self.page.locator(".owing")).to_contain_text("$110")
        self.expect_statement("[name=account][open]", "Total: $110\n")
        expect(self.page.locator(".totals")).to_contain_text("$110")
        expect(self.page.get_by_label("Payment")).to_have_value("1")
        expect(written).to_contain_text("at ")  # today
        expect(beside).to_have_text(re.compile(r"^Sums from \d+:\d\d$"))
        self.close_customer()
        expect(self.page.locator("#offline")).to_be_hidden()

    def test_the_page_of_a_customer_corrects_its_sums_in_place(self):
        """While somebody types a payment there: what he owes changes in both places, and the sum typed stays."""
        self.debt("Karim", 11000)
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        self.open("Karim")
        self.page.get_by_label("Payment").fill("7")
        self.until("Boolean(timer)")  # all is renewed
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=5000, day="2026-01-02"
        )
        self.look_again()
        expect(self.page.locator(".totals")).to_have_text("$60")
        expect(self.page.locator(".owing")).to_contain_text("$60")
        expect(self.page.get_by_label("Payment")).to_have_value("7")
        self.close_customer()
        expect(self.page.locator(".left")).to_have_text("Left to pay $60")
        self.expect_statement("main", "Total: $60\n")

    def test_a_payment_in_two_debts_is_corrected_then_cancelled_in_both(self):
        """One line of the book, in two cards of his page. A finger may be on them: nothing goes away."""
        self.debt("Karim", 10000)
        self.debt("Karim", 20000, day="2026-01-02")
        paid = Entry.objects.create(
            kind="payment", customer=self.karim, amount=15000, day="2026-01-03"
        )
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        self.until("Boolean(timer)")  # all is renewed
        steps, lefts = self.page.locator(".step"), self.page.locator(".left")

        def expect_cards(paid, left):
            expect(steps).to_have_count(len(paid))
            expect(steps).to_contain_text(paid)
            expect(lefts).to_have_text(left)

        expect_cards(
            ["part of $150 \u2212$50", "part of $150 \u2212$100"],
            ["Left to pay $150", "All paid"],
        )
        user = User.objects.get()
        less = paid.next_version(user, replaces=paid.id, amount=13000)
        less.save()  # another phone
        self.debt("Karim", 3000, day="2026-01-04")
        self.look_again()
        corrected = (
            ["part of $130 \u2212$30", "part of $130 \u2212$100"],
            ["Left to pay $170", "All paid", "Nothing paid yet $30"],
        )
        expect_cards(*corrected)
        for step in steps.all():
            expect(step).to_have_attribute("href", re.compile(f"/line/{less.id}/$"))
        gone = less
        for _ in range(2):  # the correction, then the payment
            gone = gone.next_version(user, replaces=gone.id, kind="cancel")
            gone.save()
        self.look_again()
        expect_cards(
            [
                "part of $130 \u2212$30 Removed",
                "part of $130 \u2212$100 Removed",
            ],
            ["Nothing paid yet $200", "Nothing paid yet $100", "Nothing paid yet $30"],
        )
        less.next_version(user, replaces=gone.id).save()  # "Undo"
        self.look_again()
        expect_cards(*corrected)
        expect(self.page.get_by_text("Removed", exact=True)).to_have_count(0)

    def test_a_debt_that_leaves_his_page_stays_readable_and_may_come_back(self):
        """Another phone cancels one sale and gives the other to Nadia, then undoes both."""
        nadia = Customer.objects.create(name="Nadia")
        sales = [
            Entry.objects.create(
                kind="sale",
                customer=self.karim,
                amount=1250000000,
                currency="LBP",
                packs=3,
                model="Cotton shirt",
                day=day,
            )
            for day in ["2026-01-01", "2026-01-02"]
        ]
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        self.until("Boolean(timer)")  # all is renewed
        tops = self.page.locator("a.top")
        look = """(tops) => tops.map((top) => [top.className, top.innerText, top.offsetHeight,
            ...[...top.querySelectorAll('h2, .sum, .note')].map((it) => getComputedStyle(it).fontSize)])"""
        before = tops.evaluate_all(look)
        user = User.objects.get()
        gone = [
            sales[0].next_version(user, replaces=sales[0].id, kind="cancel"),
            sales[1].next_version(user, replaces=sales[1].id, customer_id=nadia.id),
        ]
        for version in gone:
            version.save()
        self.look_again()
        expect(self.page.locator(".totals")).to_have_count(0)
        self.debt("Karim", 3000, day="2026-01-04")  # and the page is refreshed again
        self.look_again()
        expect(self.page.locator(".totals")).to_have_text("$30")
        words = "LBP\u00a01,250,000,000Cotton shirt"
        expect(tops).to_contain_text([f"{words} Removed", f"{words} Removed", "$30"])
        misplaced = tops.evaluate_all("""(tops) => tops.flatMap((top) => {
            const leaf = top.querySelector('.leaf').getBoundingClientRect(), card = top.closest('.card').getBoundingClientRect();
            return [...top.querySelectorAll('h2 > :not(.unseen), .sum, .note')].filter((it) => {
                const range = new Range();
                range.selectNodeContents(it);
                const { left, right, top, bottom } = range.getBoundingClientRect();
                return left < leaf.right || right > card.right || top < card.top || bottom > card.bottom;
            }).map((it) => it.outerHTML);
        })""")
        self.assertEqual(misplaced, [])
        back = [
            sale.next_version(user, replaces=version.id)
            for sale, version in zip(sales, gone, strict=True)
        ]
        for version in back:
            version.save()
        self.look_again()
        expect(self.page.get_by_text("Removed", exact=True)).to_have_count(0)
        self.assertEqual(tops.evaluate_all(look)[:2], before)
        for n, version in enumerate(back):
            expect(tops.nth(n)).to_have_attribute(
                "href", re.compile(f"/line/{version.id}/$")
            )

    def test_a_rest_is_forgotten_and_an_advance_given_back_only_after_a_yes(self):
        """The question has the sums of now, also when another phone has just changed them, and in the copy."""
        questions = []
        self.page.remove_listener("dialog", self.accept)
        self.page.on(
            "dialog",
            lambda dialog: (
                questions.append(dialog.message),
                dialog.accept() if len(questions) > 2 else dialog.dismiss(),
            ),
        )
        Customer.objects.filter(pk=self.karim.pk).update(name='Karim & "Sons"')
        self.karim.refresh_from_db()

        def another_phone_writes(kind, amount, currency):
            Entry.objects.create(
                kind=kind,
                customer=self.karim,
                amount=amount,
                currency=currency,
                day="2026-01-01",
            )

        another_phone_writes("old", 10000, "USD")
        another_phone_writes("payment", 5000000, "LBP")
        address = self.live_server_url + self.karim.get_absolute_url()
        self.page.goto(address)
        self.until("Boolean(timer)")  # all is renewed
        another_phone_writes("payment", 1000, "USD")
        another_phone_writes("payment", 1000000, "LBP")
        self.look_again()
        forget = self.page.get_by_role("button", name="Forget the rest: $90")
        give_back = self.page.get_by_role(
            "button", name="Give the advance back: LBP\u00a06,000,000"
        )
        for button in [forget, give_back]:
            button.tap()
        self.until(
            "async () => (await (await caches.match(location.pathname)).text()).includes('6,000,000')"
        )
        self.cut_the_network()
        for button, kept in [
            (forget, "Rest forgotten, kept in this phone"),
            (give_back, "Money given back, kept in this phone"),
        ]:
            button.tap()
            expect(self.title).to_have_text(kept)
            self.page.goto(address)
        # The page shows what the phone keeps: before, the network could come back and find nothing to send.
        expect(self.page.locator("#waiting b")).to_have_text("2")
        self.assertEqual(
            questions,
            [
                'Forget the rest of \u2068$90\u2069 for \u2068Karim & "Sons"\u2069? It will not be paid.',
                'Give the advance of \u2068LBP\u00a06,000,000\u2069 back to \u2068Karim & "Sons"\u2069?',
            ]
            * 2,
        )
        self.bring_the_network_back()
        expect(self.page.locator("#waiting")).to_be_hidden()
        self.assertEqual(
            list(
                Entry.objects.filter(kind__in=["discount", "refund"])
                .order_by("kind")
                .values_list("kind", "amount", "currency")
            ),
            [("discount", 9000, "USD"), ("refund", 6000000, "LBP")],
        )

    def test_the_sums_of_a_card_end_its_lines_in_both_directions(self):
        self.debt("Karim", 10000)
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=1000, day="2026-01-02"
        )
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        for direction, side in [("ltr", "right"), ("rtl", "left")]:
            with self.subTest(direction):
                gaps = self.page.evaluate(
                    """([direction, side]) => {
                        document.documentElement.dir = direction;
                        return [...document.querySelectorAll('.steps > * .sum')].map((sum) => {
                            const line = sum.closest('.steps > *'), edge = (it) => it.getBoundingClientRect()[side];
                            return Math.round(Math.abs(edge(line) - edge(sum)) - parseFloat(getComputedStyle(line).paddingInlineEnd));
                        });
                    }""",
                    [direction, side],
                )
                self.assertEqual(gaps, [0, 0, 0])  # the debt, the payment, the rest

    def test_a_page_that_stays_open_shows_what_another_phone_writes(self):
        self.page.clock.install()
        self.debt("Karim", 5000)
        self.open_a_new_copy()
        self.until("Boolean(timer)")  # all is renewed, and the next time is planned
        self.debt("Karim", 2000)
        self.page.clock.fast_forward(61_000)
        expect(self.summary("Karim")).to_contain_text("$70")

    def test_nobody_moves_when_somebody_has_paid_everything_or_owes_now(self):
        for name in ["Hadi", "Rana", "Samir"]:
            self.debt(name, 51000)
        self.open_a_new_copy()
        before = self.places()
        self.assertEqual(list(before), ["Hadi", "Rana", "Samir"])
        self.open("Hadi")
        self.from_the_list(lambda: self.pay("510"))
        expect(self.said).to_contain_text("Payment written")
        expect(self.summary("Hadi")).to_contain_text("Owes nothing")
        self.assertEqual(self.places(), before)
        self.debt(
            "Karim", 1000, day="2025-01-01"
        )  # he owes for longer than all of them: at the next opening, he comes first
        self.look_again()
        expect(self.summary("Karim")).to_contain_text("$10")
        self.assertEqual(
            {name: top for name, top in self.places().items() if name != "Karim"},
            before,
        )
        self.find("sam")
        Customer.objects.filter(name="Samir").update(name="Zamir")
        self.look_again()
        expect(
            self.summary("Zamir")
        ).to_be_visible()  # he does not match any more, but a finger may be on its way
        self.find("")
        self.page.goto(self.live_server_url)
        self.assertEqual(list(self.places()), ["Karim", "Rana", "Zamir"])

    def test_a_waiting_sum_is_the_one_that_the_server_will_write(self):
        def shown(typed, currency):
            return self.page.evaluate("(sum) => sumOf(...sum)", [typed, currency])

        for typed, currency in [
            ("1250000", "LBP"),
            ("1500.00", "LBP"),
            ("0510", "USD"),
            ("0.50", "USD"),
            ("1250.5", "USD"),
            ("1,250.05", "USD"),
            ("1.500", "USD"),  # not one dollar and a half
            ("1 500 000,50", "USD"),
        ]:
            with self.subTest(typed, currency=currency):
                self.assertEqual(
                    shown(typed, currency),
                    show_amount(read_amount(typed, currency), currency),
                )
        for typed, currency, as_typed in [
            ("1.5000", "USD", "$1.5000"),
            ("0.500", "USD", "$0.500"),
            ("1,500,50", "USD", "$1,500,50"),
            ("1.5", "LBP", "LBP\u00a01.5"),
        ]:
            with self.subTest(typed, currency=currency):
                self.assertEqual(shown(typed, currency), as_typed)
                with self.assertRaises(ValueError):
                    read_amount(typed, currency)

    def test_the_row_of_a_customer_says_what_waits_for_him(self):
        self.debt("Karim", 51000)
        self.debt("Samir", 7000)
        self.open_a_new_copy()
        before = self.places()
        self.cut_the_network()
        self.open("Karim")
        self.pay("510")
        self.done()
        self.sell("1250000", before_saving=lambda: self.tick("LBP"))
        self.done()
        words = "Not sent yet: Payment, $510; On credit, LBP\u00a01,250,000"
        expect(self.page.locator(".tag")).to_have_text("Not sent yet")
        self.assertEqual(self.places(), before)
        expect(self.summary("Karim")).to_contain_text("Not sent yet")
        self.open("Karim")
        expect(self.page.locator(".waits")).to_be_visible()
        expect(self.page.locator(".waits")).to_have_text(words)
        self.close_customer()
        expect(self.page.locator("#waiting summary")).to_be_visible()
        expect(self.page.locator("#waiting summary")).to_contain_text("Not sent yet: 2")
        expect(self.page.locator("#waiting .last")).to_have_text(
            "Karim, LBP\u00a01,250,000, On credit"
        )
        self.page.get_by_role("link", name="New sale").tap()
        names = self.page.locator(".customers .rows")
        expect(names).to_contain_text("Karim")
        expect(names).not_to_contain_text(re.compile(r"\$|LBP"))  # others may read it
        self.page.goto(self.live_server_url)
        expect(self.summary("Karim")).to_contain_text("Not sent yet")
        self.assertEqual(self.places(), before)
        self.bring_the_network_back()
        expect(self.page.locator(".tag")).to_have_count(0)
        expect(self.summary("Karim")).to_contain_text("LBP\u00a01,250,000")
        self.assertEqual(self.places(), before)

    # The statement that the customer receives. It asks for money: it never leaves with sums that are not sure.

    def watch(self):
        """From now on, note at each frame the statements that a finger could send: their total, and the sum of the row."""
        self.page.evaluate(r"""() => {
            window.sendable = [];
            const look = () => {
                for (const link of document.querySelectorAll('.send[data-customer] [lang=en]')) {
                    if (!link.getClientRects().length) continue;
                    const { customer } = link.closest('.send').dataset;
                    const total = decodeURIComponent(link.href).match(/Total: .(\$[\d,.]+)/)?.[1] ?? '';
                    const pair = total + ' ' + document.querySelector(`[data-key="${customer}"] .owes`).textContent.trim();
                    if (sendable.at(-1) !== pair) sendable.push(pair);
                }
                requestAnimationFrame(look);
            };
            look();
            addEventListener('submit', () => { sendable.length = 0; }); // after the one of queue.js: "Undo" has just been tapped
        }""")

    def could_be_sent(self):
        return self.page.evaluate("sendable")

    def test_undo_without_an_answer_takes_the_statement_away_until_the_server_has_spoken(
        self,
    ):
        """The server has undone the payment, and the phone does not know: the old statement would say that it was received."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("110"))
        self.expect_statement("#said", "Total: $400")
        expect(self.summary("Karim")).to_contain_text("$400")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $400")
        self.close_customer()
        self.watch()
        self.lose_the_answers("**/cancel/")
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("We do not know if this was done.")
        expect(self.summary("Karim")).to_contain_text(
            "$510"
        )  # it was, and the sums say so by themselves
        self.expect_statement("#said", "Total: $510")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $510")
        self.assertEqual(self.could_be_sent(), ["$510 $510"])

    def test_undo_on_a_slow_network_takes_the_statement_away_at_once(self):
        """And no answer that the server gave before it brings the old one back."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("110"))
        expect(self.said).to_contain_text("Payment written")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $400")
        self.close_customer()
        self.until("Boolean(timer) && !sending")
        held = []
        self.page.route("**/cancel/", lambda route: held.append(route))
        self.watch()
        self.page.get_by_role("button", name="Undo").tap()
        with self.page.expect_response("**/statement/"):
            self.page.evaluate("dispatchEvent(new Event('online'))")
        self.page.wait_for_timeout(500)
        self.expect_no_statement("#said")
        self.open("Karim")
        self.expect_no_statement("[name=account][open]")
        held[0].continue_()
        self.expect_statement("[name=account][open]", "Total: $510")
        self.close_customer()
        self.expect_statement("#said", "Total: $510")
        self.assertNotIn("$400 $400", self.could_be_sent())

    def test_a_statement_asked_before_undo_and_received_after_it_failed_is_too_old(
        self,
    ):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("110"))
        expect(self.said).to_contain_text("Payment written")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $400")
        self.close_customer()
        self.until("Boolean(timer) && !sending")
        cancels, late, done = [], [], []
        self.page.route("**/cancel/", lambda route: cancels.append(route))
        self.page.route(
            "**/statement/",
            lambda route: (
                route.fallback() if done else late.append((route, route.fetch()))
            ),
        )
        self.watch()
        self.page.get_by_role("button", name="Undo").tap()
        self.page.evaluate(
            "dispatchEvent(new Event('online'))"
        )  # asked while "Undo" is on its way
        self.wait_for(
            lambda: cancels and late, "the cancel and the statement are asked"
        )
        self.assertIn(quote("$400"), late[0][1].text())
        cancels[0].fetch(max_redirects=0)
        cancels[0].abort()  # done, and the phone does not know
        expect(self.said).to_contain_text("We do not know if this was done.")
        done.append(True)
        for route, answer in late:
            route.fulfill(response=answer)
        self.expect_statement("#said", "Total: $510")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $510")
        self.assertEqual(self.could_be_sent(), ["$510 $510"])

    def test_a_refused_statement_does_not_refuse_the_next_one_on_its_way(self):
        """A row opened while the first screen is still renewing its sums: two answers are coming, the second one is good."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        pages, statements = [], []
        self.page.route(
            self.live_server_url + "/",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else pages.append(route)
            ),
        )
        self.page.route("**/statement/", lambda route: statements.append(route))
        self.page.goto(self.live_server_url)
        self.open("Karim")
        self.wait_for(
            lambda: pages and statements, "the page and the statement are asked"
        )
        pages[0].continue_()  # the sums are renewed, and the statement is asked again
        self.wait_for(lambda: len(statements) >= 2, "the statement is asked again")
        statements[0].continue_()
        self.page.wait_for_timeout(200)
        statements[1].continue_()
        self.expect_statement(
            "[name=account][open]", "Total: $510"
        )  # no third question: it would never be answered here

    def test_the_statement_is_always_the_one_of_the_sums_on_the_screen(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.until("Boolean(timer)")
        self.watch()
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $510")
        held = []
        self.page.route("**/statement/", lambda route: held.append(route))
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=40000, day=timezone.localdate()
        )  # on another phone
        self.page.evaluate("dispatchEvent(new Event('online'))")  # the sums come first
        expect(self.summary("Karim")).to_contain_text("$110")
        self.expect_no_statement("[name=account][open]")
        self.page.unroute("**/statement/")
        self.expect_statement("[name=account][open]", "Total: $110")
        self.open("Karim")
        self.until("Boolean(timer)")
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=1000, day=timezone.localdate()
        )
        self.open(
            "Karim"
        )  # this time the statement comes first: newer than the row, it waits for it
        self.expect_statement("[name=account][open]", "Total: $100")
        expect(self.summary("Karim")).to_contain_text("$100")
        self.assertEqual(
            self.could_be_sent(), ["$510 $510", "$110 $110", "$100 $100"]
        )  # never two different sums

    def test_not_sure_does_not_last_when_the_network_answers_again(self):
        """Nobody tells the phone that the network is back, and the person looks at the row."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.until("Boolean(timer)")
        failures = []
        self.page.route(
            "**/statement/",
            lambda route: (
                route.fallback() if failures else (failures.append(1), route.abort())
            ),
        )
        self.open("Karim")  # one answer is lost, on a good network
        self.expect_statement("[name=account][open]", "Total: $510")
        self.open("Karim")
        self.page.route("**/*", lambda route: route.abort())
        self.open("Karim")
        self.expect_no_statement("[name=account][open]")
        self.close_customer()
        expect(self.page.locator("#offline")).to_be_visible()  # and why
        self.open("Karim")
        self.page.wait_for_timeout(5000)  # tried again meanwhile, and it says the same
        self.expect_no_statement("[name=account][open]")
        self.page.unroute("**/*")
        back = time.monotonic()
        self.expect_statement("[name=account][open]", "Total: $510")
        self.assertLess(time.monotonic() - back, 8)
        self.close_customer()
        expect(self.page.locator("#offline")).to_be_hidden()

    def test_the_open_row_of_somebody_who_is_not_in_the_book_any_more(self):
        """The only line of Samir was cancelled on another phone. This row must not stop the work of the page."""
        errors = []
        self.page.on("pageerror", lambda error: errors.append(str(error)))
        samir = Customer.objects.create(name="Samir")
        sale = Entry.objects.create(
            kind="sale", customer=samir, amount=7000, day="2026-01-01"
        )
        self.open_a_new_copy()
        self.open("Samir")
        self.page.get_by_label("Payment").fill("5")
        Entry.objects.create(
            kind="cancel", customer=samir, replaces=sale.id, day="2026-01-02"
        )
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.summary("Samir")).not_to_contain_text("$70")
        expect(self.page.locator(".owing")).not_to_contain_text("$70")
        self.cut_the_network()
        self.look_again()
        self.close_customer()
        expect(self.page.locator("#offline")).to_be_visible()
        self.assertEqual(errors, [])

    def test_a_payment_that_is_being_removed_is_in_no_statement(self):
        """The server has it, the phone does not know, and the removal does not pass."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.lose_the_answers("**/pay/")
        self.pay("110")
        expect(self.page.locator(".waits")).to_contain_text("No answer yet.")
        self.done()
        expect(self.waiting).to_contain_text("No answer yet.")
        self.until("Boolean(timer)")  # sent again from here
        self.page.unroute("**/pay/")
        for url in ["**/pay/", "**/cancel/"]:
            self.page.route(url, lambda route: route.fulfill(status=500, body="Error"))
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.summary("Karim")).to_contain_text("$400")  # what the server counts
        self.open("Karim")
        self.expect_no_statement("[name=account][open]")
        self.until(
            "!('old' in document.querySelector('main .send').dataset)"
        )  # it is there, behind "Not sent yet"
        self.close_customer()
        self.watch()
        self.page.get_by_role("button", name="Remove").tap()
        expect(self.page.locator("#waiting .removed")).to_have_count(1)
        self.open("Karim")
        self.expect_no_statement("[name=account][open]")
        self.page.unroute("**/cancel/")
        self.expect_statement("[name=account][open]", "Total: $510")
        # The answer to the removal brings the new statement, one answer before the sums. The page says from when they are.
        self.assertEqual(self.could_be_sent(), ["$510 $400", "$510 $510"])

    def test_the_first_tap_on_save_payment_counts_in_large_text_too(self):
        """Leaving the field must not push the button away from under the finger."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        for n, (size, height) in enumerate(
            [("100%", 0.1), ("115%", 0.1), ("175%", 0.5), ("200%", 0.1)], start=1
        ):
            with self.subTest(size):
                self.page.goto(self.live_server_url)
                self.page.evaluate(
                    f"document.documentElement.style.fontSize = '{size}'"
                )
                self.open("Karim")
                self.page.get_by_label("Payment").tap()
                self.page.keyboard.type(str(n))
                box = (
                    self.page.locator("[name=account][open]")
                    .get_by_role("button", name="Save payment")
                    .bounding_box()
                )
                self.page.touchscreen.tap(
                    box["x"] + box["width"] / 2, box["y"] + box["height"] * height
                )
                self.expect_saved(f"Karim ${n}")

    def test_a_number_that_somebody_has_already_is_a_question_on_the_same_page(self):
        rana = Customer.objects.create(name="Rana", phone="9613000001")
        self.page.goto(f"{self.live_server_url}{rana.get_absolute_url()}edit/")
        self.page.get_by_label("WhatsApp number").fill("03 123 456")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.page.get_by_role("alert")).to_contain_text(
            "Karim\u2069 already has this number. Is it right for both?"
        )
        self.page.get_by_role("button", name="Yes, save").tap()
        expect(self.page.locator("main[data-name=Rana]")).to_be_visible()
        self.assertEqual(Customer.objects.get(name="Rana").phone, "9613123456")

    def test_after_a_payment_one_tap_sends_the_statement(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        for amount, sentences in [
            ("110", ["Received today: $110", ": $400 (of $510)"]),
            ("400", ["Received today: $400", "Nothing left to pay."]),
        ]:
            self.open("Karim")
            self.pay(amount)
            self.expect_saved(f"Karim ${amount}")
            self.expect_statement(".receipt", *sentences)
            expect(self.page.get_by_role("button", name="Undo")).to_be_visible()
            said = [self.statement(".receipt", one) for one in ("عربي", "3arabi")]
            self.done()
        self.assertIn("لا يوجد أي مبلغ متبقٍ عليك.", said[0])
        self.assertIn("Ma be2e 3lek shi.", said[1])

    def test_undo_and_a_correction_offer_the_statement_again(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("110"))
        self.expect_statement("#said", "Total: $400")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $400")
        self.close_customer()
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("Cancelled: payment of $110")
        self.expect_statement("#said", "Total: $510")
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $510")
        self.close_customer()
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("Written again")
        self.expect_statement("#said", "Total: $400")
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.page.add_init_script(
            "addEventListener('DOMContentLoaded', () => document.documentElement.style.fontSize = '200%')"
        )
        self.page.goto(f"{self.live_server_url}/line/{Entry.objects.last().id}/")
        self.page.get_by_label("Sum").fill("100")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.said).to_contain_text("Corrected: payment of $100")
        self.expect_statement("#said", "Received today: $100", "Total: $410")
        expect(self.said.get_by_role("link", name="English")).to_be_in_viewport(
            ratio=0.9
        )  # little room, and in sight at once

    def test_a_customer_without_a_number_gets_one_and_the_statement_is_there(self):
        Customer.objects.update(phone="")
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.unfold()
        expect(
            self.page.locator("[name=account][open]").get_by_role(
                "link", name="Add WhatsApp number"
            )
        ).to_be_visible()
        self.pay("110")
        self.page.locator(".receipt").get_by_role(
            "link", name="Add WhatsApp number"
        ).tap()
        self.page.get_by_label("WhatsApp number").fill("03 123 456")
        self.page.get_by_role("button", name="Save").tap()
        self.expect_statement("main", "Total: $400")

    def test_a_payment_without_network_offers_the_statement_when_the_server_has_it(
        self,
    ):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $510")
        self.cut_the_network()
        self.pay("110")
        expect(self.title).to_have_text("Payment kept in this phone")
        expect(self.page.locator(".send")).to_have_count(0)
        self.bring_the_network_back()
        self.expect_statement(".receipt", "Received today: $110", "Total: $400")
        self.done()
        self.open("Karim")
        self.expect_statement("[name=account][open]", "Total: $400")
        self.cut_the_network()
        self.pay("400")
        self.done()
        expect(self.waiting).to_have_count(1)
        expect(self.said).to_have_count(0)
        self.open("Karim")  # he has just paid: nothing may ask him for money
        self.expect_no_statement("[name=account][open]")
        self.bring_the_network_back()
        self.expect_statement("[name=account][open]", "Nothing left to pay.")
        self.close_customer()
        self.expect_statement("#said", "Received today: $400", "Nothing left to pay.")

    def test_nothing_leaves_while_an_entry_of_this_customer_waits(self):
        """With a network too: the server has refused this payment, and does not count it."""
        self.debt("Karim", 51000)
        self.debt("Samir", 7000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("1.5000"))
        expect(self.waiting).to_contain_text("is not clear")
        self.open("Karim")
        self.expect_no_statement("[name=account][open]")
        waits = "Not sent yet: Payment, $1.5000"
        expect(self.page.locator(".debt .waits")).to_have_text(waits)
        self.close_customer()
        self.open("Samir")
        self.expect_statement("[name=account][open]", "Total: $70")
        self.pay("20")
        self.expect_statement(".receipt", "Total: $50")  # he has nothing waiting
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        self.expect_no_statement("main")
        expect(self.page.locator(".person .waits")).to_have_text(waits)
        self.open("Karim")
        expect(self.page.locator(".debt .waits")).to_have_text(waits)
        self.pay("30")
        self.expect_saved("Karim $30")
        self.expect_no_statement(".receipt")
        expect(self.page.locator(".receipt .waits")).to_have_text(waits)
        self.done()
        self.open("Karim")
        self.page.route(
            self.live_server_url + "/",
            lambda route: (
                route.fallback() if route.request.is_navigation_request() else None
            ),
        )  # the new sums are slow
        self.from_the_list(lambda: self.pay("20"))
        expect(self.said).to_contain_text("Karim")
        self.expect_no_statement("#said")  # the other payment is not in it
        self.page.unroute(self.live_server_url + "/")
        self.page.get_by_role("button", name="Remove").tap()
        self.expect_statement("#said", "Total: $460")

    def test_the_page_of_a_customer_sends_nothing_when_it_is_only_a_copy(self):
        self.debt("Karim", 51000)
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        self.expect_statement("main", "Total: $510")
        self.until("async () => Boolean(await caches.match(location.pathname))")
        copy = "new DOMParser().parseFromString(await (await caches.match(location.pathname)).text(), 'text/html')"
        self.assertTrue(
            self.page.evaluate(
                f"async () => 'old' in {copy}.querySelector('.send').dataset"
            )
        )  # before anything runs
        self.cut_the_network()
        self.page.reload()
        expect(self.page.locator("#offline")).to_be_visible()
        self.expect_no_statement("main")
        self.bring_the_network_back()
        self.expect_statement("main", "Total: $510")

    def test_back_from_the_pocket_the_statement_waits_for_the_new_sums(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("110"))
        self.expect_statement("#said", "Total: $400")
        self.until("Boolean(timer)")
        late, released = [], []

        def hold(route):  # the server answers now, and the phone gets it later
            return route.fallback() if released else late.append((route, route.fetch()))

        self.page.route("**/statement/", hold)
        self.open("Karim")
        self.expect_no_statement("[name=account][open]")
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=40000, day=timezone.localdate()
        )  # another phone
        self.look_again()
        self.close_customer()
        self.expect_no_statement("#said")
        self.open("Karim")
        [(route, answer)] = late[:1]
        self.assertIn(quote("$400"), answer.text())
        route.fulfill(
            response=answer
        )  # asked before the pocket: it is not a proof any more
        self.page.wait_for_timeout(300)
        self.expect_no_statement("[name=account][open]")
        released.append(True)
        for route, answer in late[1:]:
            route.fulfill(response=answer)
        self.expect_statement("[name=account][open]", "Nothing left to pay.")
        self.close_customer()
        self.expect_statement("#said", "Nothing left to pay.")

    def test_a_statement_that_comes_late_is_for_the_customer_who_is_open(self):
        for name, amount in [("Karim", 51000), ("Samir", 7000)]:
            self.debt(name, amount)
        self.open_a_new_copy()
        self.until("Boolean(timer)")
        held = []
        self.page.route(
            f"**/customer/{self.karim.pk}/statement/", lambda route: held.append(route)
        )
        self.open("Karim")
        self.close_customer()
        self.open("Samir")
        self.expect_statement("[name=account][open]", "Hello Samir,", "Total: $70")
        held[0].continue_()
        self.page.wait_for_timeout(300)
        self.expect_statement("[name=account][open]", "Hello Samir,", "Total: $70")

    def test_nothing_moves_when_the_statement_arrives(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.until("Boolean(timer)")
        for phone, link in [("9613123456", "English"), ("", "Add WhatsApp number")]:
            Customer.objects.update(phone=phone)
            held = []
            self.page.route("**/statement/", lambda route: held.append(route))  # noqa: B023 - used in this turn only
            self.page.set_viewport_size({"width": 320, "height": 568})
            for size in ["100%", "200%"]:
                with self.subTest(link, size=size):
                    self.page.evaluate(
                        f"document.documentElement.style.fontSize = '{size}'"
                    )
                    self.open("Karim")
                    self.unfold()
                    place = "document.querySelector('[name=account][open] nav > a').getBoundingClientRect().top + scrollY"
                    before = self.page.evaluate(place)
                    expect(
                        self.page.locator("[name=account][open] .unsure")
                    ).to_be_visible()
                    held.pop().continue_()
                    expect(
                        self.page.locator("[name=account][open]").get_by_role(
                            "link", name=link
                        )
                    ).to_be_visible()
                    self.assertAlmostEqual(self.page.evaluate(place), before, delta=1)
                    self.assertTrue(
                        self.page.evaluate(
                            "document.documentElement.scrollWidth <= innerWidth"
                        )
                    )
                    self.open("Karim")
            self.page.unroute("**/statement/")

    def test_the_yellow_line_with_the_statement_leaves_room_and_moves_nothing(self):
        """With a refused entry above it, on the smallest phone, in large text too."""
        self.debt("Karim", 51000)
        self.debt("Samir", 700000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("1.5000"))
        expect(self.waiting).to_contain_text("is not clear")
        new_sale = self.page.get_by_role("link", name="New sale")
        self.page.set_viewport_size({"width": 320, "height": 568})
        for size in ["100%", "200%"]:
            with self.subTest(size):
                self.page.add_init_script(
                    f"addEventListener('DOMContentLoaded', () => document.documentElement.style.fontSize = '{size}')"
                )
                self.page.reload()
                self.page.evaluate("document.querySelector('#said').replaceChildren()")
                self.until("Boolean(timer)")
                before, place = self.places(), new_sale.bounding_box()
                samir = Customer.objects.get(name="Samir")
                entry = Entry.objects.create(
                    kind="payment",
                    customer=samir,
                    amount=8950000,
                    currency="LBP",
                    day=timezone.localdate(),
                )
                self.page.evaluate(
                    """async (id) => {
                    const body = new URLSearchParams({ csrfmiddlewaretoken: token(), id, answer: "message" });
                    say(parse(await (await fetch("/pay/", { method: "POST", body })).text()), true);
                }""",
                    str(entry.id),
                )  # the answer to this payment, as exchange() gets it
                self.expect_statement("#said", "Hello Samir,")
                self.assertEqual(
                    (self.places(), new_sale.bounding_box()), (before, place)
                )
                expect(new_sale).to_be_in_viewport(ratio=1)
                for button in [
                    self.said.get_by_role("link", name="English"),
                    self.said.get_by_role("button", name="Undo"),
                ]:
                    self.assertTrue(
                        button.evaluate("""(one) => {
                        const { x, y, width, height } = one.getBoundingClientRect();
                        return one.contains(document.elementFromPoint(x + width / 2, y + height / 2));
                    }"""),
                        "in sight at once, without scrolling",
                    )
                self.assertEqual(
                    self.page.evaluate("""() => {
                    const text = document.querySelector('.said p').firstChild, range = document.createRange(), start = text.data.indexOf('LBP');
                    range.setStart(text, start);
                    range.setEnd(text, start + 'LBP 8,950,000'.length);
                    return new Set([...range.getClientRects()].map((part) => Math.round(part.top))).size;
                }"""),
                    1,
                    "half a sum on a line of its own is a false sum",
                )
                self.assertGreater(
                    self.page.evaluate(
                        "document.querySelector('footer').getBoundingClientRect().top"
                    ),
                    568 / 2 - 30,
                )
                self.assertTrue(
                    self.page.evaluate(
                        "document.documentElement.scrollWidth <= innerWidth"
                    )
                )

    def test_when_nothing_was_said_the_bottom_bar_starts_with_the_network(self):
        """Scrolled to its end, it would hide that the sums are old, and whose entry waits."""
        self.cut_the_network()
        self.sell("180")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.page.add_init_script(
            "addEventListener('DOMContentLoaded', () => document.documentElement.style.fontSize = '200%')"
        )
        self.page.goto(self.live_server_url)
        expect(self.page.locator("#offline")).to_be_visible()
        expect(self.waiting).to_have_count(1)
        self.assertEqual(
            self.page.evaluate("document.querySelector('.news').scrollTop"), 0
        )
        self.assertGreater(
            self.page.evaluate(
                "(({ scrollHeight, clientHeight }) => scrollHeight - clientHeight)(document.querySelector('.news'))"
            ),
            0,
        )  # there is more below

    def test_a_slow_network_does_not_take_the_statement_away_from_the_finger(self):
        """After three seconds the page says that there is no network. The answer to the payment is a proof all the same."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        held = []
        self.page.route(
            self.live_server_url + "/",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else held.append(route)
            ),
        )
        self.pay("110")
        self.expect_statement(".receipt", "Total: $400")
        expect(self.page.locator("#offline")).to_be_visible()
        self.expect_statement(".receipt", "Total: $400")
        held[0].abort()  # and now it is really cut
        self.expect_no_statement(".receipt")

    def test_a_list_renewed_between_two_taps_does_not_mix_two_customers(self):
        self.two_customers()
        for customer in Customer.objects.all():
            Entry.objects.create(
                kind="old", customer=customer, amount=10000, day="2026-01-01"
            )  # on another phone
        self.page.goto(self.live_server_url)
        self.until(
            "document.querySelectorAll('[data-name]:not([hidden])').length === 2"
        )
        self.open("Karim")
        Entry.objects.create(
            kind="old", customer=self.karim, amount=2300, day="2026-01-01"
        )
        self.look_again()
        expect(
            self.page.locator("[data-name] summary", has_text="Karim")
        ).to_contain_text("$123")
        self.close_customer()
        self.open("Samir")
        self.pay("50")
        self.expect_saved("Samir")
        self.assertEqual(self.paid(), [("Samir", 5000)])

    def test_a_payment_goes_to_the_customer_who_was_tapped_even_with_a_new_name_since(
        self,
    ):
        self.cut_the_network()
        self.find("Karim")
        self.page.locator("[data-name] summary").tap()
        self.pay("50")
        self.done()
        expect(self.waiting).to_contain_text("Karim")
        Customer.objects.update(name="Karim Haddad")  # on another phone, meanwhile
        self.bring_the_network_back()
        expect(self.said).to_contain_text("Karim Haddad")
        self.assertEqual(Entry.objects.get().customer, self.karim)

    def test_a_name_is_found_however_it_is_written_and_never_twice(self):
        for name in [
            "فاطمة",
            "مصطفى",
            "علی",
            "محل ٢",
            "عبد الرحمن",
            "Karim Haddad",
            "Al-Khatib",
            "Élie",
            "أحمد",
        ]:
            Customer.objects.create(name=name, phone="9613000002")
        with self.page.expect_response("**/sell/"):
            self.page.reload()
        for pairs, same in [
            (SAME, True),
            (DIFFERENT, False),
        ]:  # the same table as the server
            for one, other in pairs:
                self.assertEqual(
                    self.page.evaluate(
                        "([one, other]) => plain(one) === plain(other)", [one, other]
                    ),
                    same,
                    (one, other),
                )
        for url in ["/", "/sell/"]:
            self.page.goto(self.live_server_url + url)
            self.until("document.querySelectorAll('[data-name]').length === 10")
            for typed, name in [
                ("karim haddad", "Karim Haddad"),
                ("Karim", "Karim"),
                ("ELIE", "Élie"),
            ]:
                self.assertEqual(
                    self.page.evaluate(
                        "(name) => placeOf({ name }).dataset.name", typed
                    ),
                    name,
                )
            for typed, name in {
                "فاطمه": "فاطمة",
                "مصطفي": "مصطفى",
                "علي": "علی",
                "محل 2": "محل ٢",
                "عبدالرحمن": "عبد الرحمن",
                "احمد": "أحمد",
                "فاطـــمة": "فاطمة",
                "haddad karim": "Karim Haddad",
                "al khatib": "Al-Khatib",
                "elie": "Élie",
            }.items():
                with self.subTest(typed, url=url):
                    self.find(typed)
                    self.assertEqual(self.seen(), [name])
            self.find("nobody at all")
            if url == "/":
                expect(self.page.get_by_text("Nobody with this name")).to_be_visible()
        expect(self.page.get_by_text("New customer: nobody at all")).to_be_visible()
        self.find(
            "karim"
        )  # exactly this name: a second Karim would go into the account of the first
        expect(self.page.get_by_text("New customer:")).to_be_hidden()
        expect(self.page.get_by_text("This name is in the list.")).to_be_visible()

    def test_what_waits_for_one_of_two_spellings_is_on_his_row(self):
        """A book from before may hold both. The server takes the name letter for letter first, and so does the phone."""
        for name in ["Elie", "Élie"]:
            self.debt(name)
        self.open_a_new_copy()
        for typed, name in [("Élie", "Élie"), ("Elie", "Elie")]:
            self.assertEqual(
                self.page.evaluate("(name) => placeOf({ name }).dataset.name", typed),
                name,
            )

    def test_a_name_typed_before_the_script_comes_is_searched(self):
        phone = self.browser.new_context(  # a first visit: no worker has the script
            service_workers="block", storage_state=self.phone.storage_state()
        )
        self.addCleanup(phone.close)
        page, held = phone.new_page(), []
        page.route("**/queue*.js", lambda route: held.append(route))
        page.goto(f"{self.live_server_url}/sell/", wait_until="commit")
        page.locator("input[data-search]").fill("فاطمة")
        self.wait_for(lambda: held, "the script is asked")
        expect(page.get_by_role("button", name="Karim")).to_be_visible()
        held[0].continue_()
        expect(page.get_by_text("New customer: فاطمة")).to_be_visible()
        expect(page.get_by_role("button", name="Karim")).to_be_hidden()

    def test_a_payment_under_another_spelling_goes_to_the_same_customer(self):
        self.cut_the_network()
        self.page.get_by_role("link", name="New sale").tap()
        self.find("فاطمة", on=self.page.locator(".customers"))
        self.page.get_by_text("New customer: فاطمة").tap()
        self.page.get_by_label("Total").fill("200")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.done()
        self.find("فاطمه")
        self.page.get_by_text("Payment from a new customer: فاطمه").tap()
        self.pay("80")
        self.done()
        expect(self.waiting).to_have_count(2)
        self.bring_the_network_back()
        expect(self.waiting).to_have_count(0)
        self.assertEqual(
            make_book(list(Entry.objects.all()))[
                Customer.objects.get(name="فاطمة").pk
            ].owes["USD"],
            12000,
        )
        self.assertEqual(Customer.objects.count(), 2)

    def test_another_customer_is_chosen_and_the_sum_stays(self):
        self.page.get_by_role("link", name="New sale").tap()
        self.page.get_by_role("button", name="Karim").tap()
        self.page.get_by_label("Total").fill("180")
        self.page.get_by_text("Other customer").tap()
        self.find("Nadia")
        self.page.get_by_text("New customer: Nadia").tap()
        expect(self.page.get_by_label("Total")).to_have_value("180")

    def test_nothing_is_removed_without_a_yes_and_a_removed_entry_says_nothing_more(
        self,
    ):
        answers = []
        self.page.remove_listener("dialog", self.accept)
        self.page.on(
            "dialog",
            lambda dialog: (
                answers.append(dialog.message),
                dialog.accept() if len(answers) > 1 else dialog.dismiss(),
            ),
        )
        self.cut_the_network()
        self.sell("$&180")  # it is asked about as it was typed
        self.done()
        for count in [0, 1]:
            self.page.get_by_role("button", name="Remove").tap()
            expect(self.page.locator("#waiting .removed")).to_have_count(count)
        self.assertIn("Karim, $$&180, On credit", answers[0])
        expect(self.page.get_by_text("It will try again")).to_be_hidden()

    def test_a_customer_page_says_when_it_is_only_a_copy(self):
        Entry.objects.create(
            kind="old", customer=self.karim, amount=5000, day="2026-01-01"
        )
        self.page.goto(self.live_server_url + self.karim.get_absolute_url())
        self.until("async () => Boolean(await caches.match(location.pathname))")
        warned = "!new DOMParser().parseFromString(await (await caches.match(location.pathname)).text(), 'text/html').querySelector('#offline').hidden"
        self.assertTrue(
            self.page.evaluate(f"async () => {warned}")
        )  # the copy itself says it, without waiting for anything
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=2000, day="2026-01-02"
        )
        # The network first: what queue.js asks is stopped here, so the new sum can only come with the page itself.
        self.page.route(
            "**/customer/**",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else route.abort()
            ),
        )
        self.page.reload()
        expect(self.page.locator(".totals")).to_have_text("$30")
        self.page.unroute("**/customer/**")
        self.cut_the_network()
        self.page.reload()
        expect(self.page.locator(".totals")).to_be_visible()
        expect(self.page.locator("#offline")).to_be_visible()
        expect(self.page.locator(".person .written")).to_have_text(
            re.compile(r"^Sums from \d+:\d\d$")
        )

    def test_back_does_not_show_a_page_that_an_earlier_version_left_in_the_browser(
        self,
    ):
        self.debt("Karim", 5000)
        with mock.patch("book.middleware.NOT_KEPT", "private, no-cache"):  # as before
            self.page.goto(self.live_server_url + self.karim.get_absolute_url())
            self.until("async () => Boolean(await caches.match(location.pathname))")
            self.page.goto(self.live_server_url)
        self.debt("Karim", 2000)  # on another phone
        # What came with the page itself: queue.js corrects the sums on the screen a moment later.
        self.assertIn("$70", self.page.go_back().text())

    def test_signing_out_without_network_does_not_empty_the_phone(self):
        self.cut_the_network()
        self.page.locator(".menu summary").tap()
        self.page.get_by_role("button", name="Sign out").tap()
        expect(
            self.page.get_by_text(
                "No network. You are still signed in, and what waits is still here."
            )
        ).to_be_visible()
        self.page.reload()
        expect(self.page.get_by_text("Owed to you")).to_be_visible()
        self.bring_the_network_back()
        self.page.locator(".menu summary").tap()
        self.page.get_by_role("button", name="Sign out").tap()
        expect(self.page.get_by_label("Password")).to_be_visible()
        self.until("async () => !(await caches.has('pages'))")

    def test_signing_in_without_network_says_nothing_about_sales(self):
        self.page.locator(".menu summary").tap()
        self.page.get_by_role("button", name="Sign out").tap()
        self.page.get_by_label("Your name").fill("Rana")
        self.page.get_by_label("Password").fill("cotton-and-linen")
        self.cut_the_network()
        self.page.get_by_role("button", name="Sign in").tap()
        expect(
            self.page.get_by_text("No network. Try again when it is back.")
        ).to_be_visible()
        expect(self.page.get_by_text("not saved")).to_have_count(0)

    def test_a_phone_that_refuses_to_keep_anything_sends_at_once_or_says_that_it_is_lost(
        self,
    ):
        refuse = "IDBFactory.prototype.open = () => { throw new DOMException('refused', 'SecurityError') }"
        self.page.add_init_script(refuse)
        self.sell("180")
        self.expect_saved("$180")
        self.page.goto(self.live_server_url)
        expect(self.summary("Karim")).to_contain_text("$180")
        offline = self.page.locator("#offline")
        expect(offline).to_be_hidden()  # it has a network, like the others
        self.assertEqual(self.owes(), 18000)
        self.cut_the_network()
        self.look_again()
        expect(offline).to_have_text("No network.", use_inner_text=True)
        self.sell("20")
        expect(
            self.page.get_by_text(
                "No network. This was not saved: the book has not changed."
            )
        ).to_be_visible()
        self.assertEqual(self.owes(), 18000)
        self.bring_the_network_back()
        self.lose_the_answers("**/sell/")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        expect(
            self.page.get_by_text("We do not know if this was done.")
        ).to_be_visible()
        self.page.unroute("**/sell/")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.expect_saved("$20")
        self.assertEqual(
            self.owes(), 20000
        )  # it had arrived the first time, and counts once

    def test_a_copy_is_never_kept_without_its_style_and_its_script(self):
        """After an update their names change, and the network may leave before they have come."""
        self.page.evaluate(
            "async () => { await caches.delete('files'); await caches.delete('pages'); dispatchEvent(new Event('online')); }"
        )
        self.until(
            "async () => Boolean(await caches.match('/', { cacheName: 'pages' }))"
        )
        self.assertTrue(
            self.page.evaluate(
                "async () => Boolean(await caches.match('/static/book/style.css') && await caches.match('/static/book/queue.js'))"
            )
        )

    def test_a_payment_can_be_saved_with_the_keyboard_open(self):
        """Where the keypad has no room. The field in use is never under the name. In the largest text, "Save payment" may be cut."""
        self.karim.name = "Abou Mohammad El Khoury"
        self.karim.save()
        for amount, currency in [(5000, "USD"), (98765432100, "LBP")]:
            self.debt(self.karim.name, amount, currency)
        self.open_a_new_copy()
        form = self.page.locator(".rows [name=account][open]")
        name = form.locator("summary bdi").first
        top = "(it) => it.getBoundingClientRect().top"
        bottom = "(it) => it.getBoundingClientRect().bottom"
        for size, button_in_sight in [("100%", 1), ("200%", 0)]:
            self.page.set_viewport_size({"width": 320, "height": 440})
            self.page.goto(self.live_server_url)
            self.page.evaluate(f"document.documentElement.style.fontSize = '{size}'")
            self.assertTrue(
                self.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            )
            self.summary("Abou").tap()
            form.get_by_label("Payment").tap()
            expect(form.locator(".keypad")).to_be_hidden()
            self.page.set_viewport_size({"width": 320, "height": 330})  # the keyboard
            with self.subTest(size=size):
                field = form.get_by_label("Payment")
                field.tap()
                self.page.wait_for_timeout(100)
                header = form.locator("summary").first.evaluate(bottom)
                self.assertGreaterEqual(field.evaluate(top), header - 1)
                expect(field).to_be_in_viewport(ratio=1)
                expect(name).to_be_in_viewport()
                if button_in_sight:
                    expect(
                        form.get_by_role("button", name="Save payment")
                    ).to_be_in_viewport(ratio=0.99)
            form.evaluate("(it) => it.scrollTo(0, 0)")
            expect(field).not_to_be_in_viewport()
            expect(name).to_be_in_viewport()  # it stays above what scrolls
            self.page.go_back()  # closed, or the same address would show him open again

    def test_save_payment_stays_above_the_keyboard_under_the_sentence_on_other_notes(
        self,
    ):
        """On both screens that take a payment."""
        self.debt("Karim", 10000)
        self.open_a_new_copy()
        opened = self.page.locator("[name=account][open]")
        for url in ["/", self.karim.get_absolute_url()]:
            with self.subTest(url):
                self.page.set_viewport_size({"width": 320, "height": 568})
                self.page.goto(self.live_server_url + url)
                self.open("Karim")
                self.tick("LBP")
                self.page.set_viewport_size({"width": 320, "height": 330})
                field = self.page.get_by_label("Payment")
                field.tap()
                for it in [
                    field,
                    self.page.get_by_text("Paid with other notes?"),
                    self.page.get_by_role("button", name="Save payment"),
                    opened.locator(".name bdi"),
                    *opened.locator("fieldset label").all(),
                ]:
                    expect(it).to_be_in_viewport(ratio=0.99)

    def test_the_bar_of_the_phone_has_the_colour_of_the_ground(self):
        self.page.goto(self.live_server_url)
        manifest = self.page.evaluate(
            "async () => (await fetch(document.querySelector('[rel=manifest]').href)).json()"
        )
        grounds = {}
        for scheme in ["dark", "light"]:
            with self.subTest(scheme):
                self.page.emulate_media(color_scheme=scheme)
                bar, grounds[scheme] = self.page.evaluate(
                    """() => [
                        [...document.querySelectorAll('[name="theme-color"]')].find((meta) => matchMedia(meta.media).matches).content,
                        getComputedStyle(document.documentElement).getPropertyValue("--ground").trim(),
                    ]"""
                )
                self.assertEqual(bar, grounds[scheme])
        self.assertNotEqual(grounds["dark"], grounds["light"])
        # A manifest has one colour only: that of the day.
        self.assertEqual(manifest["theme_color"], grounds["light"])
        self.assertEqual(manifest["background_color"], grounds["light"])

    def test_the_bottom_bar_leaves_room_for_the_list_in_large_text_too(self):
        """No network, a refused entry, two that wait, and the yellow line: all at once, on the smallest phone."""
        self.debt("Karim", 5000)
        self.open_a_new_copy()
        self.from_the_list(lambda: self.sell("1.5000"))
        expect(self.waiting).to_contain_text("is not clear")
        self.cut_the_network()
        for amount in ["10", "20"]:
            self.sell(amount)
            self.done()
        expect(self.waiting).to_have_count(3)
        self.page.evaluate(
            "document.querySelector('#said').innerHTML = '<div class=said><p>Sale written: Karim, $1,500, on credit</p><form><button>Undo</button></form></div>'"
        )
        self.page.set_viewport_size({"width": 320, "height": 568})
        for size in ["100%", "200%"]:
            self.page.evaluate(f"document.documentElement.style.fontSize = '{size}'")
            expect(self.page.get_by_role("link", name="New sale")).to_be_in_viewport(
                ratio=1
            )
            free = self.page.evaluate(
                "document.querySelector('footer').getBoundingClientRect().top"
            )
            self.assertGreater(free, 568 / 2 - 30, size)
            self.page.get_by_role("button", name="Undo").scroll_into_view_if_needed()
            expect(self.page.get_by_role("button", name="Undo")).to_be_in_viewport(
                ratio=0.9
            )
            self.summary("Karim").tap()  # a customer can still be opened
            expect(self.summary("Karim")).to_be_in_viewport()
            self.summary("Karim").tap()

    def test_the_bottom_bar_comes_back_when_the_keyboard_goes(self):
        self.debt("Karim", 5000)
        self.open_a_new_copy()
        self.page.route("**/pay/", lambda route: route.abort())
        self.open("Karim")
        self.pay("5")
        self.done()
        expect(self.waiting).to_have_count(1)
        self.page.goto(f"{self.live_server_url}{self.karim.get_absolute_url()}edit/")
        line = self.page.locator("#offline")
        expect(line).to_be_visible()  # the payment cannot leave
        for close in [
            lambda: self.page.get_by_role(
                "heading"
            ).tap(),  # words, where a tap does nothing
            lambda: self.page.set_viewport_size(
                {"width": 375, "height": 667}
            ),  # the arrow of the phone: the field keeps the focus
        ]:
            self.page.set_viewport_size({"width": 375, "height": 667})
            self.page.get_by_label("Name").tap()
            self.page.set_viewport_size({"width": 375, "height": 380})
            self.until("least === 380")  # the page has seen the keyboard
            expect(line).to_be_hidden()
            close()
            expect(line).to_be_visible()

    def test_signing_out_with_something_waiting_shows_what_waits(self):
        self.cut_the_network()
        self.sell("180")
        self.done()
        self.page.locator(".menu summary").tap()
        self.page.get_by_role("button", name="Sign out").tap()
        expect(self.page.get_by_text("Some sales are not sent yet.")).to_be_visible()
        self.page.wait_for_timeout(400)
        expect(self.waiting).to_be_visible()

    def test_nothing_moves_under_the_thumb_during_a_sale(self):
        for name in ["Samir", "Ziad"]:
            Entry.objects.create(
                kind="old",
                customer=Customer.objects.create(name=name),
                amount=5000,
                day="2026-01-01",
            )
        Entry.objects.create(
            kind="old", customer=self.karim, amount=5000, day="2026-01-02"
        )
        names = "() => [...document.querySelectorAll('[data-name]')].map((row) => [row.dataset.name, row.getBoundingClientRect().top])"
        self.open_a_new_copy()
        expect(self.page.locator("summary", has_text="Karim")).to_be_visible()
        before = self.page.evaluate(names)
        self.sell("180")
        self.expect_saved("$180")
        self.done()
        expect(self.summary("Karim")).to_be_visible()
        self.assertEqual(self.page.evaluate(names), before)
        self.page.get_by_role("link", name="New sale").tap()
        expect(self.page.locator(".customers")).to_be_visible()
        before = self.page.evaluate(names)
        Entry.objects.create(
            kind="old",
            customer=Customer.objects.get(name="Ziad"),
            amount=100,
            day="2026-01-03",
        )  # another phone
        with self.page.expect_response(
            "**/sell/"
        ):  # a newer list is kept for the next time
            self.page.evaluate("dispatchEvent(new Event('online'))")
        self.page.wait_for_timeout(300)
        self.assertEqual(self.page.evaluate(names), before)

    def test_a_question_about_a_correction_is_not_swept_away_by_the_page_being_renewed(
        self,
    ):
        sale = Entry.objects.create(
            kind="sale", customer=self.karim, amount=18000, paid=18000, day="2026-01-01"
        )
        self.page.goto(f"{self.live_server_url}/line/{sale.id}/")
        self.page.get_by_label("Sum").fill("170")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.page.get_by_role("alert")).to_contain_text("Was $180 really paid?")
        self.page.wait_for_timeout(500)  # the time for queue.js to renew what it renews
        self.page.get_by_role("button", name="Yes, save").tap()
        expect(self.said).to_contain_text("Corrected")
