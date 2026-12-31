"""The list of who owes, by month. Its sums on two phones, its queue and its open customer have their own tests."""

import re
from datetime import UTC, datetime, timedelta
from html import unescape
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from book.models import Customer, Entry

from .test_offline import Phone, expect

# The last hour of January in Beirut: a phone that is a little ahead writes in February.
NOW = datetime(2030, 1, 31, 21, 30, tzinfo=UTC)


def words(html):
    return " ".join(re.sub("<[^>]+>", " ", html).split())


@override_settings(TIME_ZONE="Asia/Beirut")  # whatever this computer is set for
class MonthsTest(TestCase):
    def setUp(self):
        clock = mock.patch("django.utils.timezone.now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.client.force_login(get_user_model().objects.create_user("Rana"))

    def debt(self, name, day, amount=5000, currency="USD"):
        customer, _ = Customer.objects.get_or_create(name=name)
        Entry.objects.create(
            kind="old", customer=customer, amount=amount, currency=currency, day=day
        )

    def cards(self, **query):
        """What a reader sees of each card: its leaf, its heading, and the words of each row by name."""
        html = unescape(self.client.get("/", query).content.decode())
        cards = []
        for card in re.findall('<section class="card.*?</section>', html, re.DOTALL):
            rows = re.findall(
                r'data-name="([^"]+)"([^>]*)>\s*<summary.*?(<span class="name.*?)</summary>',
                card,
                re.DOTALL,
            )
            shown = {
                name: words(row) for name, more, row in rows if "hidden" not in more
            }
            title = re.findall(
                '<span class="leaf".*?</span>|<h2.*?</h2>', card, re.DOTALL
            )
            cards.append((*map(words, title), shown))
        return cards

    def test_each_customer_is_under_the_month_of_the_oldest_debt(self):
        for name, day in [
            ("Ziad", "2030-02-01"),  # ahead of the server
            ("Layla", "2030-01-02"),
            ("Karim", "2029-12-31"),
            ("Samir", "2029-09-30"),
            ("Hadi", "2029-08-20"),
            ("Rana", "2029-08-03"),
        ]:
            self.debt(name, day)
        self.debt("Rana", "2030-01-05")  # a newer debt moves nobody
        self.assertEqual(
            [(leaf, title, list(rows)) for leaf, title, rows in self.cards()[:-1]],
            [
                ("Aug 2029", "Since August 2029 5 months", ["Rana", "Hadi"]),
                ("Sep 2029", "Since September 2029 4 months", ["Samir"]),
                ("Dec 2029", "Since December 2029 1 month", ["Karim"]),
                ("Jan", "This month", ["Layla", "Ziad"]),
            ],
        )

    def test_a_customer_who_owes_in_both_currencies_is_in_the_list_once(self):
        self.debt("Karim", "2030-01-05", 25000)
        self.debt("Karim", "2029-09-10", 15000000, "LBP")
        [(_, title, rows), (nobody_else,)] = self.cards()
        self.assertEqual(title, "Since September 2029 4 months")
        self.assertEqual(rows, {"Karim": "Karim since 10 Sep 2029 $250 LBP 15,000,000"})
        self.assertEqual(nobody_else, {})

    def test_a_search_finds_also_who_owes_nothing(self):
        self.debt("Karim Haddad", "2030-01-05")
        self.debt("Samir", "2029-09-10")
        Customer.objects.create(name="Karima", phone="9613000009")
        self.assertEqual(self.cards()[-1], ({},))  # not in the list
        [(_, title, rows), (others,)] = self.cards(q="kar")
        self.assertEqual((title, list(rows)), ("This month", ["Karim Haddad"]))
        self.assertEqual(others, {"Karima": "Karima Owes nothing"})

    def test_an_empty_list_says_why(self):
        starts, nobody = "Your notebook starts today", "Nobody owes you anything"
        page = self.client.get("/")
        self.assertContains(page, starts)
        self.assertNotContains(page, nobody)
        self.debt("Karim", "2030-01-05")
        for sentence in [starts, nobody]:
            self.assertNotContains(self.client.get("/"), sentence)
        Entry.objects.create(
            kind="payment",
            customer=Customer.objects.get(),
            amount=5000,
            day="2030-01-06",
        )
        page = self.client.get("/")
        self.assertContains(page, nobody)
        self.assertNotContains(page, starts)
        # He has a number and no line left: the first day has no search, and he must be found.
        Entry.objects.all().delete()
        Customer.objects.update(phone="9613000002")
        self.assertContains(self.client.get("/"), nobody)


class FirstScreenTest(Phone):
    def setUp(self):
        super().setUp()
        first = timezone.localdate().replace(day=1)
        self.months = [first]  # this one, and the four before
        for _ in range(4):
            self.months.append((self.months[-1] - timedelta(days=1)).replace(day=1))

    def set_text(self, size):
        """From now on, each page has its text at this size."""
        self.page.add_init_script(
            f"document.addEventListener('DOMContentLoaded', () => document.documentElement.style.fontSize = '{size}')"
        )

    def look(self, size, width=320, height=568):
        self.page.set_viewport_size({"width": width, "height": height})
        self.set_text(size)
        self.open_a_new_copy()

    def cards(self, page=None):
        """The cards in sight: the heading of each one, and the names in it."""
        return (
            page or self.page
        ).evaluate("""[...document.querySelectorAll('.rows > .card')].filter((card) => card.offsetHeight).map((card) =>
            [card.querySelector('h2')?.innerText.replace(/\\s+/g, ' ') ?? '',
             [...card.querySelectorAll('[data-name]')].filter((row) => row.offsetHeight).map((row) => row.dataset.name)])""")

    def whole_rows(self):
        """The rows that are in sight from their top to their bottom, above what stands at the bottom."""
        return self.page.evaluate("""(() => {
            const parts = [...document.querySelectorAll('footer, .news')].filter((part) => part.offsetHeight);
            const end = Math.min(...parts.map((part) => part.getBoundingClientRect().top));
            return [...document.querySelectorAll('[data-name]')].filter((row) => {
                const { top, bottom, height } = row.getBoundingClientRect();
                return height && top >= 0 && bottom <= end;
            }).map((row) => row.dataset.name);
        })()""")

    def test_no_row_moves_until_the_page_is_opened_again(self):
        """A save opens the page again, from its copy: from there on, nothing moves when the answer comes."""
        this_month, *_, long_ago = self.months
        for size, width in [("100%", 390), ("200%", 320)]:
            with self.subTest(size):
                Entry.objects.all().delete()
                Customer.objects.all().delete()
                for name in ["Karim", "Rana"]:
                    self.debt(name, day=long_ago)
                self.debt("Karim", 7000, day=this_month)
                self.debt("Samir", day=self.months[2])
                self.debt("Ziad", day=this_month)
                self.look(size, width)
                before = self.places()
                self.assertEqual(list(before), ["Karim", "Rana", "Samir", "Ziad"])

                # On another phone. The older debt of Karim is paid: his month is another one.
                Entry.objects.create(
                    kind="payment",
                    customer=Customer.objects.get(name="Karim"),
                    amount=5000,
                    day=this_month,
                )
                self.debt("Samir", 1250000000, "LBP", day=this_month)  # one line more
                self.debt("Rana", 99999999900, day=this_month)  # a much longer one
                self.debt("Zed", day=long_ago)
                self.look_again()
                expect(self.summary("Karim")).to_contain_text("$70")
                expect(self.summary("Samir")).to_contain_text("1,250,000,000")
                expect(self.summary("Rana")).to_contain_text("$1,000,000,049")
                expect(self.summary("Zed")).to_be_visible()
                after = self.places()
                self.assertGreater(after.pop("Zed"), before["Ziad"])  # after the others
                self.assertEqual(after, before)
                self.open_a_new_copy()
                self.assertEqual(
                    [names for _, names in self.cards()],
                    [["Rana", "Zed"], ["Samir"], ["Karim", "Ziad"]],
                )

                self.cut_the_network()
                self.summary("Rana").tap()
                self.pay("50")
                self.done()
                expect(self.summary("Rana")).to_contain_text("Not sent yet")
                before = self.places()
                self.bring_the_network_back()
                self.page.evaluate("dispatchEvent(new Event('online'))")
                expect(self.said).to_contain_text("Payment written")
                expect(self.summary("Rana")).to_contain_text("$999,999,999")
                expect(self.summary("Rana")).not_to_contain_text("Not sent yet")
                self.assertEqual(self.places(), before)
                self.open_a_new_copy()
                self.assertEqual(
                    [names for _, names in self.cards()],
                    [["Zed"], ["Samir"], ["Karim", "Rana", "Ziad"]],
                )

    def test_what_comes_and_goes_at_the_bottom_moves_no_row(self):
        """With the list at the top of the screen, and at its end, where nothing is left to scroll."""
        for n in range(12):
            self.debt(f"Customer {n:02}")
        for size in ["100%", "200%"]:
            self.look(size)
            for row, block in [("first", "start"), ("last", "end")]:
                with self.subTest(size, row=row):
                    self.page.reload()
                    self.until("Boolean(timer)")
                    getattr(self.page.locator("[data-name]"), row).evaluate(
                        f"(row) => row.scrollIntoView({{ block: '{block}' }})"
                    )
                    before = self.places()
                    self.assertTrue(self.whole_rows())
                    self.cut_the_network()
                    self.look_again()
                    expect(self.page.locator("#offline")).to_be_visible()
                    self.page.evaluate(
                        "keep({ url: '/sell/', fields: [], name: 'Zed', typed: ['Zed', '$40', 'On credit'] }).then(showWaiting)"
                    )
                    expect(self.waiting).to_have_count(1)
                    self.assertEqual(self.places(), before)
                    self.assertTrue(self.whole_rows())
                    self.page.evaluate(
                        "waiting().then(([{ id }]) => forget(id)).then(showWaiting)"
                    )
                    expect(self.waiting).to_have_count(0)
                    self.bring_the_network_back()
                    self.look_again()
                    expect(self.page.locator("#offline")).to_be_hidden()
                    self.assertEqual(self.places(), before)

    def test_a_search_leaves_no_empty_card(self):
        self.debt("Karim Haddad", day=self.months[2])
        self.debt("Samir", day=self.months[1])
        self.debt("Ziad", day=self.months[0])
        Customer.objects.create(name="Karima", phone="9613000009")
        self.karim.delete()
        self.open_a_new_copy()
        whole = self.cards()
        self.assertEqual(
            [names for _, names in whole], [["Karim Haddad"], ["Samir"], ["Ziad"]]
        )
        plain = self.browser.new_context(
            java_script_enabled=False, storage_state=self.phone.storage_state()
        )
        self.addCleanup(plain.close)
        without = plain.new_page()
        for typed, expected in [
            ("kar", [[whole[0][0], ["Karim Haddad"]], ["", ["Karima"]]]),
            ("samir", [whole[1]]),
            ("nobody", [["", []]]),
        ]:
            with self.subTest(typed):
                self.find(typed)
                self.assertEqual(self.cards(), expected)
                without.goto(f"{self.live_server_url}/?q={typed}")
                self.assertEqual(self.cards(without), expected)
        self.find("")
        self.assertEqual(self.cards(), whole)

    def sums_in_sight(self):
        """Each sum on the page, and those that are on two lines or outside of what holds them, wherever they are written."""
        return self.page.evaluate(r"""() => {
            const SUM = /(LBP\u00a0|\$)?\d[\d,.]*,\d{3}(\.\d\d)?/g, seen = [], cut = [], texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            for (let text; (text = texts.nextNode());) {
                const it = text.parentElement;
                if (it.closest('.unseen, script, select') || !it.checkVisibility({ contentVisibilityAuto: true, visibilityProperty: true })) continue;
                for (const found of text.data.matchAll(SUM)) {
                    const range = document.createRange();
                    range.setStart(text, found.index);
                    range.setEnd(text, found.index + found[0].length);
                    const box = it.closest('.left, .waits, .row, .card, .person, header, .news'), { left, right } = box.getBoundingClientRect();
                    const { paddingLeft, paddingRight } = getComputedStyle(box), sum = range.getBoundingClientRect();
                    seen.push(found[0]);
                    if (new Set([...range.getClientRects()].map(({ top }) => Math.round(top))).size > 1
                        || sum.left < left + parseFloat(paddingLeft) - 1 || sum.right > right - parseFloat(paddingRight) + 1) cut.push(found[0]);
                }
            }
            for (const list of document.querySelectorAll('select')) { // the browser draws its choice: is there room for the sum alone, with the arrow?
                const [sum] = list.selectedOptions[0].text.match(SUM) ?? [], alone = list.cloneNode();
                if (!sum) continue;
                alone.append(new Option(sum));
                alone.style.cssText = 'position: absolute; inline-size: max-content';
                list.after(alone);
                seen.push(sum);
                if (alone.offsetWidth > list.offsetWidth) cut.push(sum);
                alone.remove();
            }
            if (document.documentElement.scrollWidth > innerWidth) cut.push('the page');
            return [seen, cut];
        }""")

    def test_no_sum_is_cut_on_the_smallest_phone(self):
        """0 is the widest figure: a round sum is the worst one of its length."""
        for dollars, pounds, shown in [
            (123456700, 80_000_000, "80,000,000"),
            (123456700, 400_000_000, "400,000,000"),
            (800000050, 9_000_000_000, "9,000,000,000"),
            (10**13, 10**13, "10,000,000,000,000"),  # the largest that can be typed
        ]:
            Entry.objects.all().delete()
            for name, month in [("Karim", 4), ("Abou Mohammad", 3), ("Samir", 0)]:
                for amount, currency in [(dollars, "USD"), (pounds, "LBP")]:
                    self.debt(name, amount, currency, day=self.months[month])
            sale, paid = (
                Entry.objects.create(
                    kind=kind,
                    customer=self.karim,
                    amount=pounds,
                    currency="LBP",
                    day=self.months[1],
                )
                for kind in ["sale", "payment"]
            )
            for size in ["100%", "200%"]:
                self.look(size)
                for path in [
                    "/",
                    self.karim.get_absolute_url(),
                    f"/saved/{paid.id}/",
                    f"{self.karim.get_absolute_url()}return/",
                ]:
                    with self.subTest(shown, size=size, path=path):
                        self.page.goto(self.live_server_url + path)
                        expect(self.page.locator("main .sum").first).to_be_visible()
                        for sales in self.page.locator("[name=sale]").all():
                            sales.select_option(str(sale.id))
                        seen, cut = self.sums_in_sight()
                        self.assertIn(shown, [sum.split("\u00a0")[-1] for sum in seen])
                        self.assertEqual(cut, [])

    def test_no_sum_is_cut_in_what_waits_is_asked_or_was_written(self):
        self.look("200%")
        self.page.goto(f"{self.live_server_url}/old/")
        for currency, typed, answer in [
            ("LBP", "400,000,000", self.said),
            ("$", "1,000,000.50", self.waiting.locator(".reason")),
        ]:
            with self.subTest(typed):
                self.page.get_by_role("button", name="Karim").press("Enter")
                self.page.get_by_label(currency, exact=True).check(force=True)
                self.page.get_by_label("Still owed").fill(typed)
                self.page.get_by_label("Since").fill("2026-01-05")
                self.cut_the_network()
                self.page.get_by_role("button", name="Save old debt").press("Enter")
                expect(self.waiting).to_contain_text(typed)
                waits = self.sums_in_sight()
                self.bring_the_network_back()
                self.look_again()
                expect(answer).to_contain_text(typed)
                for seen, cut in [waits, self.sums_in_sight()]:
                    self.assertIn(typed, " ".join(seen))
                    self.assertEqual(cut, [])

    def test_no_sum_is_cut_on_the_page_of_an_entry_that_waits_or_is_asked_about(self):
        self.debt("Karim", 123456700)
        self.look("200%")

        def pay_a_part():
            self.page.get_by_label("LBP", exact=True).check(force=True)
            self.page.get_by_label("Paid now").fill("200,000,000")

        self.cut_the_network()
        self.sell("1,450,000,000", pay_a_part)
        expect(self.title).to_have_text("Sale kept in this phone")
        waits = self.sums_in_sight()
        self.bring_the_network_back()
        self.expect_saved("Still owed")
        self.done()
        self.open("Karim")
        self.page.locator("[open]").get_by_label("LBP", exact=True).check(force=True)
        self.pay("1,500,000,000")
        expect(self.title).to_have_text("This is not in the book yet.")
        asked = self.sums_in_sight()
        self.correct_it()
        expect(self.page.get_by_text("Without this payment")).to_be_visible()
        for (seen, cut), typed in [
            (waits, "200,000,000"),
            (asked, "1,500,000,000"),
            (self.sums_in_sight(), "1,250,000,000"),
        ]:
            self.assertIn(typed, " ".join(seen))
            self.assertEqual(cut, [])

    def test_the_menu_needs_no_network_no_script_and_no_finger(self):
        link = "Download everything (Excel)"
        self.page.reload()
        plain = self.browser.new_context(
            java_script_enabled=False,
            storage_state=self.phone.storage_state(),
            viewport={"width": 375, "height": 667},
        )
        self.addCleanup(plain.close)
        without = plain.new_page()
        without.goto(self.live_server_url)
        self.cut_the_network()
        self.page.goto(self.live_server_url)
        for page in [self.page, without]:
            button, card = page.locator(".menu summary"), page.get_by_text(link)
            for close in [
                lambda: button.press("Enter"),  # noqa: B023 - used in this turn only
                lambda: page.mouse.click(200, 600),  # noqa: B023 - beside the card
            ]:
                expect(card).to_be_hidden()
                button.press("Enter")
                expect(card).to_be_visible()
                close()
            expect(card).to_be_hidden()
        button = self.page.locator(".menu summary")
        button.press("Enter")
        self.page.keyboard.press("Tab")
        self.page.keyboard.press("Escape")
        expect(self.page.get_by_text(link)).to_be_hidden()
        expect(button).to_be_focused()
