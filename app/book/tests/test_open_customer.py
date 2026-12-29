"""A customer opens over the list, which keeps its place behind him."""

from book.models import Entry

from .test_offline import Phone, expect


class OpenCustomerTest(Phone):
    def many(self, number):
        for n in range(number):
            self.debt(f"Customer {n:02}")
        self.open_a_new_copy()

    def go_to(self, end):
        self.page.evaluate(f"scrollTo(0, {'document.body.scrollHeight' if end else 0})")
        self.page.wait_for_timeout(100)  # the rows that come into sight are drawn

    def in_sight(self):
        """The middle of each row that a finger can reach, by name."""
        return self.page.evaluate("""Object.fromEntries([...document.querySelectorAll('[data-name] > summary')].map((row) => {
            const { left, width, top, height } = row.getBoundingClientRect(), x = left + width / 2, y = top + height / 2;
            return [row.parentElement.dataset.name, [x, y], row.contains(document.elementFromPoint(x, y))];
        }).filter(([, , seen]) => seen))""")

    def main_buttons(self):
        """What the main buttons in sight say."""
        return self.page.evaluate("""[...document.querySelectorAll('.main')].filter((it) => {
            const { left, width, top, height } = it.getBoundingClientRect();
            return it.contains(document.elementFromPoint(left + width / 2, top + height / 2));
        }).map((it) => it.innerText)""")

    def test_a_tap_on_any_row_moves_no_row_and_the_list_comes_back_as_it_was(self):
        for number in [5, 100]:
            Entry.objects.all().delete()
            self.many(number)
            for typed, end in [("", False), ("", True), ("customer", True)]:
                self.find(typed)
                self.go_to(end)
                places = self.places()
                rows = self.in_sight()
                self.assertEqual(len(places), number)
                self.assertGreaterEqual(len(rows), 5)
                for name, (x, y) in rows.items():
                    self.page.touchscreen.tap(x, y)
                    opened = self.page.locator(".rows [name=account][open]")
                    expect(opened).to_have_attribute("data-name", name)
                    expect(opened.locator(".owes").first).to_have_text("$50")
                    self.assertEqual(self.main_buttons(), ["Save payment"])
                    behind = {**places, name: 0}  # he is at the top, and nobody moved
                    self.assertEqual(self.places(), behind, (number, typed, end))
                    self.close_customer()
                    expect(opened).to_have_count(0)
                    self.assertEqual(self.places(), places, (number, typed, end))
                    self.assertEqual(self.main_buttons(), ["New sale"])
                    self.assertEqual(
                        self.page.locator("[data-search]").input_value(), typed
                    )

    def tap_twice(self, x, y):
        for _ in range(2):
            self.page.touchscreen.tap(x, y)
        self.page.wait_for_timeout(200)  # a link would open now

    def test_the_second_of_two_quick_taps_does_nothing(self):
        """What opened stands under the finger, and so does the list once it is back."""
        self.many(30)
        opened = self.page.locator(".rows [name=account][open]")
        for end in [False, True]:
            self.go_to(end)
            for name, (x, y) in self.in_sight().items():
                self.tap_twice(x, y)
                expect(opened).to_have_attribute("data-name", name)
                back = self.page.locator("[name=account][open] .back").bounding_box()
                self.tap_twice(back["x"] + 20, back["y"] + 24)
                expect(opened).to_have_count(0)
                self.tap_twice(330, y)  # on the sum of the row: a currency opens there
                expect(opened).to_have_attribute("data-name", name)
                expect(self.page.locator("footer")).to_be_visible()  # with "Undo"
                self.close_customer()
        self.assertEqual(self.page.url, f"{self.live_server_url}/")
        self.assertEqual(len(self.phone.pages), 1)
        self.assertFalse(Entry.objects.exclude(kind="old").exists())

    def test_what_was_said_and_what_waits_can_be_used_while_a_customer_is_open(self):
        self.many(5)
        self.summary("Customer 01").tap()
        self.pay("7")
        expect(self.said).to_contain_text("$7")
        self.summary("Customer 02").tap()
        self.page.get_by_role("button", name="Undo").tap()
        expect(self.said).to_contain_text("Cancelled")
        self.cut_the_network()
        self.pay("8")
        expect(self.waiting).to_have_count(1)
        self.summary("Customer 03").tap()
        expect(self.page.locator("#offline")).to_be_in_viewport(ratio=1)
        self.page.locator("#waiting").get_by_role("button", name="Remove").tap()
        expect(self.page.locator("#waiting .removed")).to_have_count(1)
        expect(self.page.locator(".rows [name=account][open]")).to_contain_text(
            "Customer 03"
        )
