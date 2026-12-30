"""The page of an entry from the tap on "Save" until the server has answered, and after a reload."""

import re
from uuid import uuid4

from django.contrib.sessions.models import Session
from django.utils import timezone

from book.models import Entry

from .test_offline import Phone, expect

WAITS = "Not sent yet. It leaves by itself, and then counts in the sums."
KEEP = """(item) => new Promise((kept) => {
    const opening = indexedDB.open("saysold", 1);
    opening.onsuccess = () => {
        const change = opening.result.transaction("queue", "readwrite");
        change.objectStore("queue").put(item);
        change.oncomplete = () => { opening.result.close(); kept(); };
    };
})"""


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

    def test_done_does_not_move_when_the_page_of_the_server_comes(self):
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
                        const { x, y, width, height } = document.querySelector("footer > a").getBoundingClientRect();
                        places.add([x, y, width, height].join());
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
        box = self.page.get_by_role("link", name="Done").bounding_box()
        self.page.wait_for_timeout(600)  # this one counts: it is not the second of two
        self.tap_until(box["x"] + box["width"] / 2, box["y"] + 20, ".rows")
        self.assertEqual(self.page.url, f"{self.live_server_url}/")

    def tap_until(self, x, y, sight):
        """Tap at one place without a pause, until this page has come and a little longer."""
        for _ in range(200):
            self.page.touchscreen.tap(x, y)
            if self.page.locator(sight).count():
                break
        for _ in range(3):
            self.page.touchscreen.tap(x, y)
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
        fields = {
            "customer": str(self.karim.pk),
            "amount": "180",
            "currency": "USD",
            "credit": "",
            "day": str(timezone.localdate()),
        }
        entry = str(uuid4())
        item = {
            "id": entry,
            "at": 1,
            "url": f"{self.live_server_url}/sell/",
            "fields": [list(field) for field in fields.items()],
            "customer": str(self.karim.pk),
            "name": None,
            "typed": ["Karim", "$180", "On credit"],
        }
        self.page.evaluate(KEEP, item)
        self.page.reload()
        expect(self.said).to_contain_text("$180, on credit")
        expect(self.waiting).to_have_count(0)
        self.assertEqual(self.owes(), 18000)
        self.page.goto(f"{self.live_server_url}/saved/{entry}/")
        self.expect_saved("Karim $180")
