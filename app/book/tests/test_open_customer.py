"""A customer opens over the list, which keeps its place behind him."""

import time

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
                self.assertGreaterEqual(len(rows), 3)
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
                self.close_customer()
        self.assertEqual(self.page.url, f"{self.live_server_url}/")
        self.assertEqual(len(self.phone.pages), 1)
        self.assertFalse(Entry.objects.exclude(kind="old").exists())

    def test_a_slow_second_tap_types_nothing_when_it_begins_in_time(self):
        """It comes down on a key 440 ms after the tap that opened the customer, and leaves it after half a second."""
        self.many(30)
        send = self.phone.new_cdp_session(self.page).send
        self.summary("Customer 00").tap()
        key = self.page.locator("[open] .key[value='5']").bounding_box()
        self.close_customer()
        x, y = key["x"] + key["width"] / 2, key["y"] + key["height"] / 2
        start = time.time()

        def tap(down, up):
            for at, kind, points in [
                (down, "touchStart", [{"x": x, "y": y}]),
                (up, "touchEnd", []),
            ]:
                send(
                    "Input.dispatchTouchEvent",
                    {"type": kind, "touchPoints": points, "timestamp": start + at},
                )

        tap(0, 0.02)
        amount = self.page.locator("[open] [name=amount]")
        expect(amount).to_be_visible()
        tap(0.46, 0.58)
        self.page.wait_for_timeout(200)  # a click would come now
        expect(amount).to_have_value("")
        tap(2, 2.02)
        expect(amount).to_have_value("5")
