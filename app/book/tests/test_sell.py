"""A sale and an old debt, in two steps: who, then how much."""

import re

from book.models import Entry

from .test_offline import Phone, expect


class SellTest(Phone):
    def many(self, number):
        for n in range(number):
            self.debt(f"Customer {n:02}")
        self.open_a_new_copy()

    def choose(self, name="Karim", path="/sell/"):
        self.page.goto(self.live_server_url + path)
        self.page.get_by_role("button", name=name).tap()

    def test_two_quick_taps_on_a_name_choose_it_and_save_nothing_with_a_sum_typed(self):
        """The main button stands where a name stood, and a sum typed for somebody else is still there."""
        self.many(30)
        self.choose()
        self.page.get_by_label("Total").fill("180")
        another = self.page.get_by_role("button", name="Other customer")
        rows = """[...document.querySelectorAll('.customers a.row')].map((row) => [row.dataset.name, row.getBoundingClientRect()])
            .filter(([, { top, bottom }]) => top > 0 && bottom < innerHeight).map(([name, { top, bottom }]) => [name, (top + bottom) / 2])"""
        another.tap()
        names = self.page.evaluate(rows)
        self.assertGreater(len(names), 5)
        for name, y in names:
            for x in [90, 280]:  # over each of the two buttons
                for _ in range(2):
                    self.page.touchscreen.tap(x, y)
                expect(self.page.locator(".row:visible")).to_have_text(name)
                expect(self.page.get_by_label("Total")).to_have_value("180")
                another.tap()
        self.assertFalse(Entry.objects.exclude(kind="old").exists())

    def test_a_sale_with_a_question_comes_back_with_all_that_was_typed_and_is_saved_once(
        self,
    ):
        typed = {
            "Packs": "3",
            "Paid now": "200",
            "Model": "shirts",
            "Price of a pack": "50",
            "Total": "150",
        }
        self.choose()
        for label, value in typed.items():
            if label == "Model":
                self.page.get_by_text("Model and price of a pack").tap()
            self.page.get_by_label(label).fill(value)
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        self.page.get_by_role("button", name="Correct it").tap()
        expect(self.page.get_by_role("alert")).to_contain_text("more than the sale")
        expect(self.page.locator(".row:visible")).to_have_text("Karim")
        for label, value in typed.items():
            field = self.page.get_by_label(label)
            expect(field).to_be_visible()
            expect(field).to_have_value(value)
        self.page.get_by_role("button", name="Yes, save").tap()
        expect(self.said).to_contain_text("$150, $200 paid now")
        sale = Entry.objects.get()
        self.assertEqual(
            (sale.customer, sale.packs, sale.paid, sale.model, sale.pack_price),
            (self.karim, 3, 20000, "shirts", 5000),
        )

    def test_what_is_typed_out_of_sight_is_said_right_above_the_total(self):
        self.page.set_viewport_size({"width": 320, "height": 568})
        line = self.page.locator(".above")
        for size, first in [(100, "model"), (200, "packs")]:
            with self.subTest(size):
                self.choose()
                self.page.evaluate(
                    f"document.documentElement.style.fontSize = '{size}%'"
                )
                self.page.get_by_label("Packs").fill("10")
                self.page.get_by_label("Paid now").fill("200000")
                self.page.locator(".sum fieldset label", has_text="LBP").tap()
                fold = self.page.get_by_text("Model and price of a pack")
                fold.tap()
                self.page.get_by_label("Model").fill("shirts")
                fold.tap()
                self.page.get_by_label("Total").tap()
                expect(line).to_be_visible()
                expect(line).to_have_text(
                    re.compile(
                        "10\\W* packs, \\W*LBP\\s200,000\\W* paid now, \\W*shirts"
                    )
                )
                line.tap()
                field = self.page.locator(f"#{first}")
                expect(field).to_be_focused()
                self.assertTrue(
                    field.evaluate("""(field) => {
                        const { left, top, bottom } = field.getBoundingClientRect();
                        return field.contains(document.elementFromPoint(left + 8, (top + bottom) / 2));
                    }""")
                )
