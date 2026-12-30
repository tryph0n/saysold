"""The page of an entry from the tap on "Save" until the server has answered, and after a reload."""

import re
from contextlib import suppress
from threading import Event
from unittest import mock
from uuid import uuid4

from django.contrib.sessions.models import Session
from django.utils import timezone

from book.models import Customer, Entry
from book.statement import write_links

from .test_offline import Phone, PlaywrightError, expect, without_marks

WAITS = "Not sent yet. It leaves by itself, and then counts in the sums."
KEEP = """(item) => new Promise((kept) => {
    const opening = indexedDB.open("saysold", 1);
    opening.onsuccess = () => {
        const change = opening.result.transaction("queue", "readwrite");
        change.objectStore("queue").put(item);
        change.oncomplete = () => { opening.result.close(); kept(); };
    };
})"""


# Each statement that a finger could send, at each frame: the text of its link in English.
OFFERED = """() => {
    window.offered = new Set();
    const look = () => {
        for (const link of document.querySelectorAll(".send [lang=en]")) {
            if (link.getClientRects().length) offered.add(new URL(link.href).searchParams.get("text"));
        }
        requestAnimationFrame(look);
    };
    look();
}"""


class SavedInPhoneTest(Phone):
    def setUp(self):
        super().setUp()
        self.receipt = self.page.locator(".receipt")

    def expect_waiting(self, title, *words):
        """What the phone knows, and no sum that only the server can calculate."""
        expect(self.title).to_have_text(title)
        for one in (*words, WAITS):
            expect(self.receipt).to_contain_text(one, use_inner_text=True)
        expect(self.receipt).not_to_contain_text("Still owed")

    def new_customer(self, name):
        self.find(name)
        self.page.get_by_text(f"Payment from a new customer: {name}").tap()

    def test_each_kind_of_entry_has_its_page_at_once_and_then_the_one_of_the_server(
        self,
    ):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        his = self.live_server_url + self.karim.get_absolute_url()

        def sell_to_nadia():
            self.page.get_by_role("link", name="New sale").tap()
            self.find("Nadia", on=self.page.locator(".customers"))
            self.page.locator("input[data-search]").press("Enter")
            self.page.get_by_label("Total").fill("70")
            self.page.get_by_role("button", name="On credit", exact=True).tap()

        def give_back():
            self.page.get_by_label("Sum").fill("30")
            self.page.get_by_role("button", name="Save").tap()

        for start, save, kept, words, written, owed in [
            (
                "/",
                lambda: (self.open("Karim"), self.pay("110")),
                "Payment kept in this phone",
                ("Karim", "$110"),
                "Payment written",
                "Still owed $400",
            ),
            (
                "/",
                lambda: (self.new_customer("Samir"), self.pay("20")),
                "Payment kept in this phone",
                ("Samir", "$20"),
                "Payment written",
                "Owes nothing now",
            ),
            (
                "/",
                lambda: self.sell("180"),
                "Sale kept in this phone",
                ("Karim", "$180", "On credit"),
                "Sale written, on credit",
                "Still owed $580",
            ),
            (
                "/",
                sell_to_nadia,
                "Sale kept in this phone",
                ("Nadia", "$70", "On credit"),
                "Sale written, on credit",
                "Still owed $70",
            ),
            (
                f"{self.karim.get_absolute_url()}return/",
                give_back,
                "Goods brought back, kept in this phone",
                ("Karim", "$30"),
                "Goods brought back",
                "Still owed $550",
            ),
            (
                self.karim.get_absolute_url(),
                lambda: self.page.get_by_role("button", name="Forget the rest").tap(),
                "Rest forgotten, kept in this phone",
                ("Karim", "$550"),
                "Rest forgotten",
                "Owes nothing now",
            ),
        ]:
            with self.subTest(kept, name=words[0]):
                self.page.goto(self.live_server_url + start)
                self.until("Boolean(timer)")  # all is renewed
                count = Entry.objects.count()
                self.cut_the_network()
                save()
                self.expect_waiting(kept, *words)
                self.assertEqual(Entry.objects.count(), count)
                self.bring_the_network_back()
                expect(self.title).to_have_text(written)
                self.expect_saved(owed)
                self.assertEqual(Entry.objects.count(), count + 1)
        self.assertEqual(self.page.goto(his).status, 200)

    def test_the_page_says_that_no_answer_has_come_until_a_late_one_comes(self):
        held = []
        self.page.route(
            "**/sell/",
            lambda route: (
                held.append(route)
                if route.request.method == "POST"
                else route.fallback()
            ),
        )
        self.sell("180")
        self.expect_waiting("Sale kept in this phone", "$180")
        day = self.page.locator(".saved p")
        written_on = day.text_content()
        waits = self.page.locator(".waits")
        expect(waits).to_have_text("No answer yet. It will try again.")
        self.assertEqual(self.owes(), 0)
        held[0].continue_()
        self.expect_saved("Still owed $180")
        expect(waits).to_be_hidden()
        expect(day).to_have_text(written_on)
        self.assertEqual(self.owes(), 18000)

    def test_a_page_opened_again_says_what_is_true_of_its_own_entry(self):
        self.cut_the_network()
        addresses = {}
        for amount in ("180", "20", "7"):
            self.sell(amount)
            expect(self.receipt).to_contain_text(f"${amount}")
            addresses[amount] = self.page.url
            self.done()
        for amount in ("180", "20"):
            self.page.goto(addresses[amount])
            self.expect_waiting("Sale kept in this phone", f"${amount}")
        nowhere = f"{self.live_server_url}/saved/{uuid4()}/"
        self.page.goto(nowhere)
        expect(self.title).to_have_text("No network. This page cannot be shown now.")

        self.page.goto(self.live_server_url)
        self.page.locator("#waiting summary").tap()
        self.waiting.filter(has_text="$7").get_by_role("button", name="Remove").tap()
        expect(self.page.locator("#waiting .removed")).to_have_count(1)
        self.page.goto(addresses["7"])
        expect(self.title).to_have_text("Removed")

        self.bring_the_network_back()
        for amount in ("180", "20"):
            for _ in range(2):
                self.page.goto(addresses[amount])
                self.expect_saved(f"Karim ${amount}")
        self.page.goto(addresses["7"])
        expect(self.title).to_have_text("Removed")
        self.page.goto(nowhere)
        expect(self.title).to_have_text("This is not in the book yet.")
        self.assertEqual(self.owes(), 20000)

    def test_done_and_undo_do_not_move_when_the_page_of_the_server_comes(self):
        for width, height, size in [
            (320, 568, 100),
            (320, 568, 200),
            (375, 667, 100),
            (375, 667, 200),
        ]:
            with self.subTest(width=width, text=size):
                self.page.set_viewport_size({"width": width, "height": height})
                self.page.goto(self.live_server_url)
                self.cut_the_network()
                self.sell("180")
                expect(self.title).to_have_text("Sale kept in this phone")
                self.text_at(size)
                self.page.evaluate("""() => {
                    window.places = new Set();
                    const look = () => {
                        places.add(["footer > a", "footer button:not([hidden])"].map((one) => {
                            const { x, y, width, height } = document.querySelector(one).getBoundingClientRect();
                            return [x, y, width, height];
                        }).join());
                        requestAnimationFrame(look);
                    };
                    requestAnimationFrame(look);
                }""")
                self.until("places.size > 0")
                self.bring_the_network_back()
                self.expect_saved("Still owed")
                expect(self.page.get_by_role("button", name="Undo")).to_be_visible()
                self.until("Boolean(timer)")
                self.assertEqual(self.page.evaluate("places.size"), 1)

    def test_undo_before_the_answer_leaves_nothing_in_the_book(self):
        """The row of the entry says that it is removed, and no statement counts it or leaves without the server."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        held = []

        def away(route):
            route.abort()

        def wait_for_the_network():
            self.cut_the_network()
            self.pay("110")

        def wait_for_the_answer():
            self.page.route("**/pay/", lambda route: held.append(route))
            self.pay("110")
            self.wait_for(lambda: held, "it is on its way")
            held.pop().fetch(max_redirects=0)  # the server has it

        def lose_the_answer():
            self.lose_the_answers("**/pay/")
            self.pay("110")
            expect(self.receipt).to_contain_text("No answer yet")

        def open_the_app_again():
            self.cut_the_network()
            self.pay("110")
            expect(self.title).to_have_text("Payment kept in this phone")
            address = self.page.url
            self.page.goto("about:blank")
            self.page.goto(address)

        def send_it_from_another_tab():
            self.page.route("**/*", away)
            self.pay("110")
            expect(self.receipt).to_contain_text("No answer yet")
            other = self.phone.new_page()
            other.goto(self.live_server_url)
            expect(other.locator("#said")).to_contain_text("$110")
            other.close()

        for arrived, save in [
            (False, wait_for_the_network),
            (True, wait_for_the_answer),
            (True, lose_the_answer),
            (False, open_the_app_again),
            (True, send_it_from_another_tab),
        ]:
            with self.subTest(save.__name__):
                Entry.objects.exclude(kind="old").delete()
                self.open_a_new_copy()
                self.open("Karim")
                save()
                self.assertEqual(self.owes(), 40000 if arrived else 51000)
                self.page.route("**/cancel/", away)
                self.page.get_by_role("button", name="Undo").press("Enter")
                expect(self.page.locator("#waiting .removed")).to_contain_text("$110")
                expect(self.waiting).to_have_count(1)
                self.open("Karim")
                self.expect_no_statement("[name=account][open]")
                self.page.unroute("**/pay/")
                self.page.unroute("**/cancel/")
                self.bring_the_network_back()
                self.page.evaluate("exchange()")
                self.expect_statement("[name=account][open]", "Total: $510")
                self.close_customer()
                expect(self.waiting).to_have_count(0)
                expect(self.said).to_have_count(int(arrived))
                if arrived:
                    expect(self.said).to_contain_text("Cancelled: payment of $110")
                self.assertEqual(self.owes(), 51000)

    def test_undo_tapped_again_and_again_removes_one_entry_and_opens_nothing(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.cut_the_network()
        for _ in range(2):
            self.sell("180")
            expect(self.title).to_have_text("Sale kept in this phone")
            self.done()
        self.sell("180")
        box = self.page.get_by_role("button", name="Undo").bounding_box()
        self.page.wait_for_timeout(600)  # it is not the second tap of "On credit"
        self.tap_until(box["x"] + box["width"] / 2, box["y"] + 20, ".rows")
        self.assertEqual(self.page.url, f"{self.live_server_url}/")
        expect(self.page.locator("[open]:not(#waiting *)")).to_have_count(0)
        expect(self.page.locator("#waiting .removed")).to_have_count(1)
        expect(self.waiting).to_have_count(3)
        self.bring_the_network_back()
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 51000 + 36000)

    def test_undo_is_the_way_out_for_an_entry_that_no_server_takes(self):
        """Its customer is gone, and with them the address that it goes to."""
        samir = Customer.objects.create(name="Samir")
        self.page.goto(f"{self.live_server_url}{samir.get_absolute_url()}return/")
        self.cut_the_network()
        self.page.get_by_label("Sum").fill("30")
        self.page.get_by_role("button", name="Save").tap()
        expect(self.title).to_have_text("Goods brought back, kept in this phone")
        samir.delete()
        with self.page.expect_response("**/return/") as answer:
            self.bring_the_network_back()
        self.assertEqual(answer.value.status, 404)
        self.until("Boolean(timer) && !sending")
        self.page.get_by_role("button", name="Undo").press("Enter")
        expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 0)

    def test_a_second_quick_tap_does_not_act_on_the_page_that_comes(self):
        """On "Undo" or on "Done", which come under the finger, and then on the first screen."""
        self.debt("Karim")
        self.open_a_new_copy()
        for beside in (0.25, 0.75):
            with self.subTest(beside):
                self.page.goto(self.live_server_url)
                self.open("Karim")
                self.page.locator("[open]").get_by_label("Payment").fill("10")
                save = self.page.get_by_role("button", name="Save payment")
                box = save.bounding_box()
                x, y = box["x"] + box["width"] * beside, box["y"] + box["height"] / 2
                payments = Entry.objects.filter(kind="payment").count()
                self.tap_until(x, y, "main:not([data-phone]) .receipt")
                self.expect_saved("$10")
                self.assertEqual(
                    Entry.objects.filter(kind="payment").count(), payments + 1
                )
                self.assertFalse(Entry.objects.filter(kind="cancel").exists())
        box = self.page.get_by_role("button", name="Undo").bounding_box()
        self.page.wait_for_timeout(600)  # this one counts: it is not the second of two
        x, y = box["x"] + box["width"] / 2, box["y"] + 20
        self.tap_until(x, y, "h1:text-is('Cancelled')")
        expect(self.title).to_have_text("Cancelled")
        self.assertEqual(Entry.objects.filter(kind="cancel").count(), 1)
        self.assertEqual(Entry.objects.filter(kind="payment").count(), payments + 1)
        box = self.page.get_by_role("link", name="Done").bounding_box()
        self.page.wait_for_timeout(600)
        self.tap_until(box["x"] + box["width"] / 2, box["y"] + 20, ".rows")
        self.assertEqual(self.page.url, f"{self.live_server_url}/")

    def tap_until(self, x, y, sight):
        """Tap at one place without a pause, until this page has come and a little longer."""

        def tap(limit):
            # Not touchscreen.tap, which has no time limit: a tap on a page that is just being replaced may never return.
            self.page.locator("html").tap(
                position={"x": x, "y": y}, force=True, no_wait_after=True, timeout=limit
            )

        for _ in range(200):
            with suppress(PlaywrightError):  # it went away with its page
                tap(1_000)
            if self.page.locator(sight).count():
                break
        for _ in range(3):
            tap(10_000)
        self.page.wait_for_timeout(200)  # a link would open now

    def test_done_shows_the_sums_after_the_entry_or_how_old_they_are(self):
        self.sell("180")
        self.expect_saved("$180")
        self.until(
            "async () => (await (await caches.match('/')).text()).includes('$180')"
        )
        self.cut_the_network()  # so what is shown is the copy
        before = self.page.evaluate("history.length")
        self.done()
        expect(self.summary("Karim")).to_contain_text("$180")
        self.assertEqual(self.page.evaluate("history.length"), before)
        self.sell("20")
        self.done()
        expect(self.summary("Karim")).to_contain_text("$180")
        expect(self.page.locator("#offline")).to_be_visible()
        expect(self.page.locator("main .written").first).to_have_text(
            re.compile(r"at \d+:\d\d")
        )

    def test_what_waited_leaves_first_and_the_new_entry_keeps_its_page(self):
        sent = []
        self.cut_the_network()
        for amount in ("10", "20", "30"):
            self.sell(amount)
            self.expect_waiting("Sale kept in this phone", f"${amount}")
            if amount != "30":
                self.done()
        self.page.on(
            "request",
            lambda request: (
                request.method == "POST"
                and sent.append(request.post_data_json["amount"])
            ),
        )
        self.bring_the_network_back()
        self.expect_saved("Karim $30")
        self.expect_saved("Still owed $60")
        self.assertEqual(sent, ["10", "20", "30"])
        expect(self.said).to_have_text("2 written")  # the third is the page

    def test_an_entry_that_another_tab_has_sent_never_leaves_an_empty_page(self):
        self.page.route("**/*", lambda route: route.abort())  # only for this tab
        self.sell("180")
        # The browser believes that it has network: the first try has failed when the words change.
        expect(self.receipt).to_contain_text("No answer yet")
        self.page.evaluate("""() => {
            window.empty = false;
            new MutationObserver(() => { empty ||= !document.querySelector("main h1"); })
                .observe(document.body, { childList: true, subtree: true });
        }""")
        other = self.phone.new_page()
        other.goto(self.live_server_url)
        expect(other.locator("#said")).to_contain_text("$180")
        expect(self.title).to_have_text("No network. This page cannot be shown now.")
        self.assertFalse(self.page.evaluate("empty"))
        self.page.unroute("**/*")
        self.expect_saved("Karim $180")

    def test_the_bar_offers_no_statement_without_the_payment_of_the_page(self):
        """Its text asks for money. By name too: another phone wrote Nadia, and this one has no row for her yet."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        offered = self.said.locator("a:visible")
        for name, choose, meanwhile in [
            ("Karim", self.open, lambda: None),
            ("Nadia", self.new_customer, lambda: self.debt("Nadia", 51000)),
        ]:
            with self.subTest(name):
                self.page.goto(self.live_server_url)
                self.until("Boolean(timer)")
                self.cut_the_network()
                meanwhile()
                choose(name)
                self.pay("110")
                self.done()
                choose(name)
                self.pay("400")
                expect(self.receipt).to_contain_text("$400")
                payment, statement = [], []
                self.page.route(
                    "**/pay/",
                    lambda route: (
                        payment.append(route)  # noqa: B023 - runs inside this turn
                        if route.request.post_data_json["amount"] == "400"
                        else route.fallback()
                    ),
                )
                self.page.route("**/statement/", lambda route: statement.append(route))  # noqa: B023
                self.bring_the_network_back()
                expect(self.said).to_contain_text("$110")
                self.wait_for(lambda: payment, "the second payment has left")  # noqa: B023
                self.assertEqual(offered.count(), 0)
                payment[0].continue_()
                self.expect_saved("Owes nothing now")
                self.wait_for(lambda: statement, "the statement is asked again")  # noqa: B023
                self.assertEqual(offered.count(), 0)
                statement[0].continue_()
                expect(offered).to_have_count(3)
                self.assertIn("Nothing left to pay.", self.statement("#said"))
                self.page.unroute("**/pay/")
                self.page.unroute("**/statement/")

    def statements(self):
        """What OFFERED has seen on this page."""
        return [without_marks(text) for text in self.page.evaluate("[...offered]")]

    def test_two_tabs_that_send_the_same_entries_offer_no_statement_without_one(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        online, held = [], {}

        def hold(route):
            tab, amount = (
                route.request.frame.page,
                route.request.post_data_json["amount"],
            )
            if online:
                held[tab, amount] = route
            else:
                route.abort()

        def let(tab, amount):
            self.wait_for(lambda: (tab, amount) in held, f"${amount} has left")
            held[tab, amount].continue_()

        self.phone.route("**/pay/", hold)
        self.phone.set_offline(True)
        first, second = self.page, self.phone.new_page()
        for self.page, amount in ((first, "110"), (second, "400")):
            self.page.goto(self.live_server_url)
            self.open("Karim")
            self.pay(amount)
            expect(self.page.locator(".receipt")).to_contain_text(f"${amount}")
        self.page = first
        self.page.evaluate(OFFERED)
        online.append(True)
        self.phone.set_offline(False)
        let(first, "110")
        self.expect_saved("Still owed $400")
        let(second, "110")
        let(second, "400")
        expect(second.locator("main:not([data-phone]) .receipt")).to_contain_text(
            "Owes nothing now"
        )
        let(first, "400")
        self.expect_saved("Owes nothing now")
        expect(self.page.locator("main .send a:visible")).to_have_count(3)
        self.assertEqual(self.owes(), 0)
        for text in self.statements():
            self.assertIn("Nothing left to pay.", text)

    def test_a_statement_goes_away_when_another_tab_writes_or_undoes_an_entry(self):
        """Both are in sight. It comes back when the server has answered this one again."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.pay("110")
        self.expect_saved("Still owed $400")
        links = self.page.locator("main .send a:visible")
        expect(links).to_have_count(3)
        first, second = self.page, self.phone.new_page()
        first.route("**/pay/", lambda route: route.abort())  # only the other one sends
        second.goto(self.live_server_url)

        def write():
            second.route("**/pay/", lambda route: route.abort())
            self.open("Karim")
            self.pay("400")
            expect(second.locator(".receipt")).to_contain_text("No answer yet")

        def undo():
            self.expect_saved("Owes nothing now")
            held = []
            second.route("**/cancel/", lambda route: held.append(route))
            second.get_by_role("button", name="Undo").tap()
            expect(links).to_have_count(
                0, timeout=5000
            )  # before the answer: "Done" may leave it
            self.wait_for(lambda: held, "it has left")
            held[0].continue_()
            expect(second.locator("main h1")).to_have_text("Cancelled")

        def undo_again_and_lose_the_answer():
            self.lose_the_answers("**/restore/")
            second.get_by_role("button", name="Undo").press("Enter")
            expect(second.get_by_role("alert")).to_contain_text(
                "We do not know if this was done."
            )

        for what, change, words in [
            ("written, and waiting", write, "Nothing left to pay."),
            ("undone", undo, "Total: $400"),
            (
                "undone, and the answer is lost",
                undo_again_and_lose_the_answer,
                "Nothing left to pay.",
            ),
        ]:
            with self.subTest(what):
                self.until("Boolean(timer) && !sending")
                asked = []
                first.route("**/saved/**", lambda route: asked.append(route))  # noqa: B023 - runs inside this turn
                self.page = second
                change()
                self.page = first
                expect(links).to_have_count(0)
                second.unroute("**/pay/")
                self.wait_for(lambda: asked, "the sums are asked again")  # noqa: B023
                self.assertEqual(links.count(), 0)
                first.unroute("**/saved/**")
                for route in asked:
                    route.continue_()
                expect(links).to_have_count(3)
                self.assertIn(words, self.statement("main"))

    def test_a_page_older_than_an_entry_of_another_tab_offers_no_statement(self):
        """The server had read the book for this page, and the page came after the entry had left."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        read, go, asked = Event(), Event(), []
        self.addCleanup(go.set)

        def slow(*who):
            links = write_links(*who)
            read.set()
            go.wait(30)
            return links

        first, second = self.page, self.phone.new_page()
        his = self.karim.get_absolute_url()
        first.route(
            f"**{his}",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else asked.append(route)
            ),
        )
        sent = []  # only by the second one, which wrote it before this page was asked for
        first.route("**/pay/", lambda route: route.abort())
        second.route("**/pay/", lambda route: sent.append(route))
        second.goto(self.live_server_url)
        self.page = second
        self.open("Karim")
        self.pay("400")
        self.wait_for(lambda: sent, "the payment has left")
        with mock.patch("book.views.write_links", slow):
            first.evaluate("(address) => { location.href = address; }", his)
            self.wait_for(read.is_set, "the book is read")
            sent[0].continue_()
            self.expect_saved("Still owed $110")
            self.page = first
            go.set()
            self.unfold(".person")
        self.wait_for(lambda: asked, "the sums are asked again")
        links = first.locator(".person .send a:visible")
        self.assertEqual(links.count(), 0)
        asked[0].continue_()
        expect(links).to_have_count(3)
        self.assertIn("Total: $110", self.statement(".person"))

    def test_a_removed_payment_is_in_no_statement_that_comes_before_its_removal(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.cut_the_network()
        for amount in ("110", "400"):
            self.open("Karim")
            self.pay(amount)
            expect(self.receipt).to_contain_text(f"${amount}")
            self.done()
        self.page.evaluate(OFFERED)
        tries, removal = [], []

        def answer(route):
            if route.request.post_data_json["amount"] == "400":  # written, and lost
                route.fetch(max_redirects=0)
                return route.abort()
            tries.append(route)
            return route.fulfill(status=500) if len(tries) == 1 else None

        self.page.route("**/pay/", answer)
        self.page.route("**/cancel/", lambda route: removal.append(route))
        self.bring_the_network_back()
        self.wait_for(lambda: len(tries) == 2, "the first payment has left again")
        self.assertEqual(self.owes(), 11000)
        self.page.locator("#waiting summary").tap()
        self.waiting.filter(has_text="$400").get_by_role("button", name="Remove").tap()
        expect(self.page.locator("#waiting .removed")).to_have_count(1)
        tries[1].continue_()
        expect(self.said).to_contain_text("$110")
        self.wait_for(lambda: removal, "the removal has left")
        self.assertEqual(self.said.locator("a:visible").count(), 0)
        removal[0].continue_()
        expect(self.said).to_contain_text("Cancelled")
        self.until("Boolean(timer) && !sending")
        self.assertEqual(self.owes(), 40000)
        self.open("Karim")
        self.unfold()
        expect(self.page.locator("main .send a:visible")).to_have_count(3)
        for text in self.statements():
            self.assertIn("Total: $400", text)

    def test_an_ended_session_leads_to_signing_in_and_the_entry_leaves_after_it(self):
        self.cut_the_network()
        self.sell("180")
        self.expect_waiting("Sale kept in this phone", "$180")
        Session.objects.all().delete()
        self.bring_the_network_back()
        self.page.get_by_label("Your name").fill("Rana")
        self.until("async () => !(await caches.has('pages'))")
        self.assertEqual(self.owes(), 0)
        self.page.get_by_label("Password").fill("cotton-and-linen")
        self.page.get_by_role("button", name="Sign in").tap()
        expect(self.summary("Karim")).to_contain_text("$180")
        self.assertEqual(self.owes(), 18000)

    def test_a_question_or_a_refusal_waits_on_its_page_until_a_person_decides(self):
        said = self.page.locator("footer > [role=status]")
        title = "This is not in the book yet."
        for typed, sum_, words in [
            ("200,000", "$200,000", "Is it LBP\u00a0200,000?"),
            ("1.5000", "$1.5000", "is not clear"),
        ]:
            with self.subTest(typed):
                self.cut_the_network()
                self.sell(typed)
                expect(self.title).to_have_text("Sale kept in this phone")
                self.page.get_by_role("link", name="Done").focus()
                self.bring_the_network_back()
                for _ in range(2):  # and again when the page is loaded again
                    expect(self.title).to_have_text(title)
                    expect(self.title).to_be_focused()  # its button has gone away
                    for one in ("Karim", sum_, "On credit", words):
                        expect(self.receipt).to_contain_text(one)
                    # The focus says the title, and this line says the rest: nothing is heard twice.
                    expect(said).to_contain_text(words)
                    expect(said).not_to_contain_text(title)
                    expect(self.page.get_by_role("alert")).to_have_count(0)
                    expect(self.page.locator("footer > :is(a, button)")).to_have_text(
                        ["Undo", "Remove", "Correct it", "Done"]
                    )
                    expect(
                        self.page.locator("footer > :is(a, button):visible")
                    ).to_have_text(["Remove", "Correct it"])
                    self.page.reload()
                self.page.get_by_role("button", name="Remove").tap()
                expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
                expect(self.waiting).to_have_count(0)
                self.assertFalse(Entry.objects.exists())

    def test_correct_it_moves_the_focus_to_the_form_and_no_answer_takes_it_away(self):
        self.sell("1.5000")
        self.correct_it()
        expect(self.page.locator(".sell h1")).to_be_focused()
        total = self.page.get_by_label("Total")
        expect(total).to_have_value("1.5000")
        total.fill("150")
        self.cut_the_network()
        self.page.evaluate(KEEP, self.kept_sale(str(uuid4())))  # by another tab
        self.page.evaluate("exchange()")
        self.until("!$('#offline').hidden")
        expect(total).to_have_value("150")
        self.bring_the_network_back()
        self.wait_for(lambda: self.owes() == 18000, "the other sale is written")
        self.until("Boolean(timer) && !sending")
        expect(total).to_have_value("150")

    def kept_sale(self, entry):
        """$180 on credit for Karim, as a page writes it in the queue."""
        fields = {
            "customer": str(self.karim.pk),
            "amount": "180",
            "currency": "USD",
            "credit": "",
            "day": str(timezone.localdate()),
        }
        return {
            "id": entry,
            "at": 1,
            "url": f"{self.live_server_url}/sell/",
            "fields": [list(field) for field in fields.items()],
            "customer": str(self.karim.pk),
            "name": None,
            "typed": ["Karim", "$180", "On credit"],
        }

    def test_an_entry_corrected_in_another_tab_offers_no_second_correction(self):
        self.sell("1.5000")
        expect(self.receipt).to_contain_text("is not clear")
        other = self.phone.new_page()
        other.goto(self.live_server_url)
        other.get_by_role("button", name="Correct it").tap()
        other.get_by_label("Total").fill("150")
        other.get_by_role("button", name="On credit", exact=True).tap()
        expect(other.locator("main:not([data-phone]) .receipt")).to_contain_text("$150")
        expect(self.title).to_have_text("This is not in the book yet.")
        expect(self.page.get_by_role("link", name="Done")).to_be_visible()
        expect(self.page.get_by_role("button", name="Correct it")).to_have_count(0)
        self.assertEqual(self.owes(), 15000)

    def test_a_refused_payment_of_a_customer_who_is_gone_can_be_removed(self):
        self.debt("Samir")
        self.open_a_new_copy()
        self.cut_the_network()
        self.open("Samir")
        self.pay("20")
        Entry.objects.all().delete()
        Customer.objects.filter(name="Samir").delete()
        self.bring_the_network_back()
        expect(self.title).to_have_text("This is not in the book yet.")
        expect(self.receipt).to_contain_text("Samir")
        self.page.get_by_role("button", name="Remove").press("Enter")
        expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
        expect(self.waiting).to_have_count(0)
        self.assertFalse(Entry.objects.exists())

    def expect_no_form(self, address):
        """This page, as it is when nobody has typed: no customer is open, and no sum is in a field."""
        self.page.wait_for_url(self.live_server_url + address)
        # Without IndexedDB, the same document first has the other page in it, and is then loaded again.
        on_its_page = self.page.locator(".receipt")
        expect(on_its_page).to_have_count(int(address.startswith("/saved/")))
        self.until("Boolean(timer) && !sending")
        self.assertFalse(
            self.page.evaluate("""[...document.querySelectorAll("[name=account], input[inputmode]")]
                .some((one) => one.open || (one.value && one.getClientRects().length))""")
        )

    def expect_back_and_forward(self, start):
        """From the page of an entry. The page before was opened after an empty one."""
        page, book = self.page.url, list(Entry.objects.values())
        self.page.go_back()
        self.expect_no_form(start)
        self.page.go_back()  # and it was there once
        self.assertEqual(self.page.url, "about:blank")
        self.page.go_forward()
        self.expect_no_form(start)
        self.page.go_forward()
        self.expect_no_form(page.removeprefix(self.live_server_url))
        self.assertEqual(list(Entry.objects.values()), book)

    def ways_to_save(self):
        """The page where it starts, and what a person does there."""

        def sell_to_him():
            self.page.get_by_role("link", name="New sale").tap()
            self.page.get_by_label("Total").fill("180")
            self.page.get_by_role("button", name="On credit", exact=True).tap()

        def give_back():
            self.page.get_by_role("link", name="Goods brought back").tap()
            self.page.get_by_label("Sum").fill("30")
            self.page.get_by_role("button", name="Save").tap()

        def forget_the_rest():
            self.page.get_by_role("button", name="Forget the rest").tap()

        def pay():
            self.open("Karim")
            self.pay("20")

        his = self.karim.get_absolute_url()
        return [
            ("/", pay),
            ("/", lambda: self.sell("180")),
            (his, pay),
            (his, sell_to_him),
            (his, give_back),
            (his, forget_the_rest),
        ]

    def test_back_shows_the_page_before_the_form_once_and_forward_the_entry(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        for start, save in self.ways_to_save():
            with self.subTest(start, save=save.__name__):
                self.page.goto("about:blank")
                self.page.goto(self.live_server_url + start)
                save()
                self.expect_saved("Karim")
                self.expect_back_and_forward(start)

    def test_back_is_the_same_in_a_browser_that_keeps_nothing(self):
        """There the answer writes the page of the entry, with no new document."""
        self.debt("Karim", 51000)
        self.page.add_init_script(
            "IDBFactory.prototype.open = () => { throw new Error('private window') }"
        )
        self.open_a_new_copy()
        for start, save in self.ways_to_save():
            with self.subTest(start, save=save.__name__):
                self.page.goto("about:blank")
                self.page.goto(self.live_server_url + start)
                save()
                self.expect_saved("Karim")
                self.expect_back_and_forward(start)

    def ways_to_change(self):
        """The page where it starts, what a person does there, and the title of the page that comes."""
        payment = Entry.objects.get(kind="payment")

        def correct():
            self.page.locator(f'[href="/line/{payment.id}/"]').tap()
            self.page.get_by_label("Sum").fill("30")
            self.page.get_by_role("button", name="Save").tap()

        def cancel():
            self.page.locator(f'[href="/line/{payment.id}/"]').tap()
            self.page.get_by_role("button", name="Cancel this payment").tap()

        def undo():
            self.page.get_by_role("button", name="Undo").tap()

        his, page = self.karim.get_absolute_url(), f"/saved/{payment.id}/"
        return [
            (his, correct, "Corrected"),
            (his, cancel, "Cancelled"),
            (page, undo, "Cancelled"),
        ]

    def test_back_and_a_reload_after_a_change_show_no_form_and_save_nothing(self):
        debt = self.debt("Karim", 51000)
        pay = {"kind": "payment", "customer": debt.customer, "day": debt.day}
        Entry.objects.create(**pay, amount=11000)
        self.open_a_new_copy()
        for start, change, title in self.ways_to_change():
            with self.subTest(start, change=change.__name__):
                self.page.goto("about:blank")
                self.page.goto(self.live_server_url + start)
                change()
                expect(self.title).to_have_text(title)
                address = self.page.url.removeprefix(self.live_server_url)
                last = Entry.objects.last()
                self.assertEqual(address, f"/saved/{last.id}/")
                self.page.reload()
                self.expect_no_form(address)
                expect(self.title).to_have_text(title)
                if start.startswith("/saved/"):  # it came in the place of this one
                    self.page.go_back()
                    self.assertEqual(self.page.url, "about:blank")
                else:
                    self.expect_back_and_forward(start)
                self.assertEqual(Entry.objects.last(), last)
                last.delete()

    def test_back_after_undo_in_the_bar_shows_the_first_screen(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.from_the_list(lambda: self.pay("110"))
        self.said.get_by_role("button", name="Undo").tap()
        expect(self.title).to_have_text("Cancelled")
        self.page.go_back()
        self.expect_no_form("/")
        expect(self.summary("Karim")).to_contain_text("$510")

    def hold_what_is_asked(self):
        """From now on, the server answers a form and nothing else."""
        self.page.route(
            "**/*",
            lambda route: (
                route.fallback()
                if route.request.method == "POST"
                or route.request.is_navigation_request()
                else None
            ),
        )

    def test_a_change_ends_on_its_page_with_one_request_and_no_older_sum(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.pay("110")
        self.expect_saved("Still owed $400")
        self.page.goto(f"{self.live_server_url}/line/{Entry.objects.last().id}/")
        for change, title, owed in [
            ("Cancel this payment", "Cancelled", "$510"),
            ("Undo", "Written again", "$400"),
            ("Save", "Corrected", "$410"),
            ("Undo", "Cancelled", "$400"),
        ]:
            with self.subTest(change, title=title, owed=owed):
                if change == "Save":
                    self.page.unroute("**/*")
                    last = Entry.objects.last().id
                    self.page.goto(f"{self.live_server_url}/line/{last}/")
                    self.page.get_by_label("Sum").fill("100")
                self.until("Boolean(timer) || sending")
                self.hold_what_is_asked()
                self.page.evaluate(OFFERED)
                # After the one of queue.js, which has just taken away what was there.
                self.page.evaluate("addEventListener('submit', () => offered.clear())")
                self.page.get_by_role("button", name=change).press("Enter")
                self.expect_saved(f"Still owed {owed}")
                expect(self.title).to_have_text(title)
                expect(self.page.locator("main .send a:visible")).to_have_count(3)
                self.assertIn(f"Total: {owed}", self.statement())
                for text in self.statements():
                    self.assertIn(f"Total: {owed}", text)

    def test_back_after_a_change_offers_no_statement_before_the_new_sums(self):
        """The page of the customer comes from its copy, which is older than the change."""
        debt = self.debt("Karim", 51000)
        pay = {"kind": "payment", "customer": debt.customer, "day": debt.day}
        payment = Entry.objects.create(**pay, amount=11000)
        self.open_a_new_copy()
        his = self.karim.get_absolute_url()
        self.page.goto(self.live_server_url + his)
        self.expect_statement(".person", "Total: $400")
        self.until("Boolean(timer) && !sending")
        self.page.locator(f'[href="/line/{payment.id}/"]').tap()
        self.page.get_by_role("button", name="Cancel this payment").tap()
        self.expect_saved("Still owed $510")
        asked = []
        self.page.route(
            f"**{his}",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else asked.append(route)
            ),
        )
        self.page.add_init_script(f"({OFFERED})()")
        self.page.go_back()
        self.page.wait_for_url(f"**{his}")
        self.unfold(".person")
        self.wait_for(lambda: asked, "the sums are asked again")
        for route in asked:
            route.continue_()
        self.page.unroute(f"**{his}")
        self.expect_statement(".person", "Total: $510")
        for text in self.statements():
            self.assertIn("Total: $510", text)

    def test_undo_that_is_answered_after_ten_seconds_counts_once(self):
        """Nothing is said that is not true, no statement is offered, and the button does nothing more."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.pay("110")
        self.expect_saved("Still owed $400")
        links, held = self.page.locator("main .send a:visible"), []
        expect(links).to_have_count(3)
        self.until("Boolean(timer) && !sending")
        self.page.clock.install()
        self.page.route("**/cancel/", lambda route: held.append(route))
        undo = self.page.get_by_role("button", name="Undo")
        undo.press("Enter")
        self.wait_for(lambda: held, "it has left")
        self.page.clock.fast_forward(10_000)
        expect(undo).to_be_disabled()
        undo.tap(force=True)
        expect(self.title).to_have_text("Payment written")
        self.assertEqual(self.page.get_by_role("alert").count(), 0)
        self.assertEqual(links.count(), 0)
        for route in held:
            route.continue_()
        expect(self.title).to_have_text("Cancelled")
        self.expect_saved("Still owed $510")
        self.assertEqual(Entry.objects.filter(kind="cancel").count(), 1)

    def test_undo_whose_answer_was_lost_keeps_the_page_until_the_second_tap(self):
        """The server has done it. "This was changed since." would be about the change that this person has just made."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.pay("110")
        self.expect_saved("Still owed $400")
        self.lose_the_answers("**/cancel/")
        undo, unsure = (
            self.page.get_by_role("button", name="Undo"),
            "No answer. We do not know if this was done.",
        )
        undo.press("Enter")
        expect(self.page.get_by_role("alert")).to_contain_text(unsure)
        self.until("Boolean(timer) && !sending")  # the other pages are renewed
        self.assertEqual(Entry.objects.filter(kind="cancel").count(), 1)
        self.cut_the_network()
        undo.press("Enter")
        self.until("Boolean(timer) && !sending")
        # Without network now, but it may be done since the first tap: not "Nothing was undone".
        expect(self.page.get_by_role("alert")).to_contain_text(unsure)
        expect(self.title).to_have_text("Payment written")
        expect(self.page.locator("main")).not_to_contain_text("changed since")
        expect(self.page.locator("main .send a:visible")).to_have_count(0)
        self.bring_the_network_back()
        self.page.unroute("**/cancel/")
        undo.press("Enter")
        expect(self.title).to_have_text("Cancelled")
        self.expect_saved("Still owed $510")
        self.assertEqual(Entry.objects.filter(kind="cancel").count(), 1)

    def test_an_older_answer_does_not_bring_back_the_page_before_undo(self):
        """The sums of the payment were asked for, and their answer comes after the page of its cancellation."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.open("Karim")
        self.pay("110")
        self.expect_saved("Still owed $400")
        self.until("Boolean(timer) && !sending")
        late, after = [], []
        self.page.route(
            f"**/saved/{Entry.objects.last().id}/",
            lambda route: late.append((route, route.fetch())),
        )
        self.look_again()
        self.wait_for(lambda: late, "the answer is there, and held")
        self.page.get_by_role("button", name="Undo").press("Enter")
        self.expect_saved("Still owed $510")
        # Nothing else answers: a page that came back would stay.
        self.page.route(f"{self.live_server_url}/", lambda route: after.append(route))
        [(route, answer)] = late
        route.fulfill(response=answer)
        self.wait_for(lambda: after, "the phone goes on after this answer")
        expect(self.title).to_have_text("Cancelled")
        self.expect_saved("Still owed $510")

    def test_undo_in_the_bar_without_an_answer_does_not_hold_the_page_of_another_entry(
        self,
    ):
        """A payment that is in the book, and still "Not sent yet" here, would be written again."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.cut_the_network()
        self.sell("180")
        self.done()
        self.open("Karim")
        self.pay("110")
        self.expect_waiting("Payment kept in this phone")
        held = []
        self.bring_the_network_back()
        self.page.route("**/pay/", lambda route: held.append(route))
        self.lose_the_answers("**/cancel/")
        undo = self.said.get_by_role("button", name="Undo")
        undo.press("Enter")
        expect(self.said).to_contain_text("We do not know if this was done.")
        self.wait_for(lambda: held, "the payment has left")
        for route in held:
            route.continue_()
        self.expect_saved("Still owed $400")
        expect(self.title).to_have_text("Payment written")

    def test_done_stays_in_the_app_when_the_first_screen_was_still_loading(self):
        """Until a page has loaded, a browser puts the next one in its place, unless a tap has just asked for it."""
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.page.goto("about:blank")
        # In the page, and nothing is asked of it before the next one: what Playwright runs in a page counts as a tap.
        self.page.add_init_script("""addEventListener("DOMContentLoaded", () => {
            if (location.pathname !== "/" || "typed" in sessionStorage) return;
            sessionStorage.typed = "";
            document.body.append(Object.assign(new Image(), { src: "/never.png" }));
            const form = document.querySelector(".payment"), { amount, customer } = form.elements;
            amount.value = "20";
            customer.value = document.querySelector("[data-name=Karim]").dataset.key;
            form.requestSubmit(form.querySelector("button:not([type=button])"));
        }, { once: true })""")
        held = []
        self.page.route("**/never.png", lambda route: held.append(route))
        self.page.goto(self.live_server_url, wait_until="commit")
        self.page.wait_for_url("**/saved/*/")
        self.expect_saved("Karim $20")
        self.done()
        self.page.wait_for_url(f"{self.live_server_url}/")
        held.pop().abort()

    def test_back_shows_no_form_after_a_correction_and_after_undo(self):
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        for typed, act in [
            ("1.5000", lambda: None),  # refused, and nobody has decided
            ("1.5000", self.correct_it),  # and nobody has saved
            ("1.5000", self.correct_and_save),
            ("20", lambda: self.page.get_by_role("button", name="Undo").press("Enter")),
        ]:
            with self.subTest(typed, act=act.__name__):
                self.page.goto("about:blank")
                self.page.goto(self.live_server_url)
                self.cut_the_network()
                self.open("Karim")
                self.pay(typed)
                expect(self.title).to_have_text("Payment kept in this phone")
                if typed == "1.5000":
                    self.bring_the_network_back()
                    expect(self.title).to_have_text("This is not in the book yet.")
                act()
                if typed == "20":  # it leads there itself, and the entry is removed
                    expect(self.page.locator("#waiting .removed")).to_have_count(1)
                    self.bring_the_network_back()
                    self.page.go_back()
                    self.assertEqual(self.page.url, "about:blank")
                    self.page.go_forward()
                    self.expect_no_form("/")
                    expect(self.waiting).to_have_count(0)
                else:
                    self.expect_back_and_forward("/")
                    self.page.get_by_role("button", name="Remove").or_(
                        self.page.get_by_role("link", name="Done")
                    ).press("Enter")
                    self.expect_no_form("/")

    def correct_and_save(self):
        self.correct_it()
        self.page.get_by_label("Sum").fill("10")
        self.page.get_by_role("button", name="Save").tap()
        self.expect_saved("Karim $10")

    def test_a_page_that_the_browser_brings_back_with_its_form_is_loaded_again(self):
        """Some browsers keep the whole page for "Back": the browser of these tests does not, so it is told so here."""
        self.sell("1.5000")
        self.correct_it()
        expect(self.page.get_by_label("Total")).to_have_value("1.5000")
        self.page.evaluate(
            "dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))"
        )
        expect(self.title).to_have_text("This is not in the book yet.")
        expect(self.page.get_by_label("Total")).to_have_count(0)

    def test_before_the_phone_has_a_copy_of_the_page_the_first_screen_says_what_waits(
        self,
    ):
        self.cut_the_network()
        self.page.evaluate("caches.open('pages').then((all) => all.delete('/saved/'))")
        self.sell("180")
        expect(self.waiting).to_contain_text("$180")
        self.assertEqual(self.page.url, f"{self.live_server_url}/")
        self.bring_the_network_back()
        expect(self.summary("Karim")).to_contain_text("$180")
        self.assertEqual(self.owes(), 18000)

    def test_an_entry_kept_by_an_earlier_script_is_sent_and_counts_once(self):
        """Its page was the first screen: the answer comes there, in one sentence."""
        entry = str(uuid4())
        self.page.evaluate(KEEP, self.kept_sale(entry))
        self.page.reload()
        expect(self.said).to_contain_text("$180, on credit")
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 18000)
        self.page.goto(f"{self.live_server_url}/saved/{entry}/")
        self.expect_saved("Karim $180")
