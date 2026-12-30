"""A sale and an old debt, in two steps: who, then how much."""

import re
from uuid import uuid4

from book.models import Entry

from .test_offline import Phone, expect

# In the screen, and nothing lies over its middle: Playwright alone does not say when the total covers a field.
ON_TOP = """(it) => {
    const { left, top, bottom } = it.getBoundingClientRect();
    return it.contains(document.elementFromPoint(left + 8, (top + bottom) / 2));
}"""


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
        # The keys are gone, so each number has the keyboard of the phone.
        expect(self.page.locator(".key:visible, [inputmode=none]")).to_have_count(0)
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

    def test_the_customer_of_the_address_is_chosen_without_network(self):
        self.debt("Karim")
        samir = self.debt("Samir").customer
        self.page.goto(self.live_server_url + samir.get_absolute_url())
        self.until("Boolean(timer)")  # his page has its copy
        self.open_a_new_copy()
        self.cut_the_network()
        for path, shown in [
            (f"/sell/?customer={samir.pk}", ["Samir"]),
            (f"/sell/?customer={uuid4()}", ["Samir", "Karim"]),
        ]:
            with self.subTest(shown=shown):
                self.page.goto(self.live_server_url + path)
                expect(self.page.locator("a.row:visible")).to_have_text(
                    shown, use_inner_text=True
                )
        self.page.goto(self.live_server_url + samir.get_absolute_url())
        self.page.get_by_role("link", name="New sale").tap()
        self.page.get_by_label("Total").fill("25")
        self.page.get_by_role("button", name="On credit", exact=True).tap()
        expect(self.waiting).to_contain_text("Samir")
        self.bring_the_network_back()
        expect(self.said).to_contain_text("$25, on credit")
        sale = Entry.objects.get(kind="sale")
        self.assertEqual((sale.customer, sale.amount), (samir, 2500))

    def tap(self, *names):
        for name in names:
            self.page.get_by_role("button", name=name, exact=True).tap()

    def test_a_sale_typed_with_the_keypad_is_saved_as_it_was_shown(self):
        """Packs are whole, and the cents of the two other sums follow the rule of a payment."""
        self.choose()
        packs = self.page.get_by_label("Packs")
        packs.tap()
        self.tap(*"1200")
        point = self.page.get_by_role("button", name="Decimal point")
        expect(point).to_be_disabled()
        point.tap(force=True)
        expect(packs).to_have_value("1200")
        self.page.get_by_text("Model and price of a pack").tap()
        for label in ["Paid now", "Price of a pack"]:
            with self.subTest(label):
                field = self.page.get_by_label(label)
                field.tap()
                self.tap(*"12", "Decimal point", *"500")
                expect(field).to_have_value("12.50")
                told = self.page.locator(".field", has=field).locator(".told")
                expect(told).to_have_text("Cents have two digits.")
        self.page.get_by_label("Total").tap()
        self.tap(*"15000", "On credit")
        expect(self.said).to_contain_text("$15,000")
        sale = Entry.objects.get()
        self.assertEqual(
            (sale.amount, sale.currency, sale.packs, sale.paid, sale.pack_price),
            (1500000, "USD", 1200, 1250, 1250),
        )

    def test_a_keyboard_goes_on_in_the_total_after_the_keys_typed_in_another_field(
        self,
    ):
        """The commas of the total stay those of the keypad: "1,23" would be saved as $1.23."""
        self.choose()
        self.tap(*"1234")
        self.page.get_by_label("Packs").tap()
        self.tap(*"10")
        total = self.page.get_by_label("Total")
        total.tap()
        self.page.keyboard.press("End")
        self.page.keyboard.press("Backspace")
        expect(total).to_have_value("123")

    def test_the_keys_go_on_in_the_field_in_use_when_the_focus_is_lost(self):
        """The phone is turned and turned back. The field is in sight with its edge, and the extra key stays off as "Packs" are whole.

        After a currency the keys are for the total, also in Safari, which gives no focus to a radio button at a tap.
        """
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.choose()
        self.tap(*"1234")
        packs, total = self.page.get_by_label("Packs"), self.page.get_by_label("Total")
        packs.tap()
        self.tap("7")
        edges = """() => ["packs", "amount"].map((id) => getComputedStyle(document.getElementById(id).closest(".field, .money")).outlineStyle)"""
        self.page.set_viewport_size({"width": 568, "height": 320})
        expect(self.page.locator(".keypad")).to_be_hidden()
        self.page.set_viewport_size({"width": 320, "height": 568})
        expect(self.page.locator(".keypad")).to_be_visible()
        expect(self.page.locator("input:focus")).to_have_count(0)
        self.assertEqual(self.page.evaluate(edges), ["solid", "none"])
        self.assertTrue(packs.evaluate(ON_TOP))
        point = self.page.get_by_role("button", name="Decimal point")
        expect(point).to_be_disabled()
        self.tap("5")
        expect(packs).to_have_value("75")
        expect(total).to_have_value("1,234")
        self.page.get_by_role("radio", name="LBP").evaluate("(it) => it.click()")
        self.assertEqual(self.page.evaluate(edges), ["none", "solid"])
        self.tap("000")
        expect(total).to_have_value("1,234,000")

    def test_an_old_debt_typed_with_the_keypad_is_saved_with_its_day(self):
        self.choose(path="/old/")
        self.page.get_by_label("Since").fill("2026-01-15")
        self.page.locator(".sum fieldset label", has_text="LBP").tap()
        self.page.get_by_label("Still owed").tap()
        self.tap("9", "000", "000", "Save old debt")
        expect(self.said).to_contain_text("9,000,000")
        debt = Entry.objects.get()
        self.assertEqual(
            (debt.customer, debt.kind, debt.amount, debt.currency, str(debt.day)),
            (self.karim, "old", 9000000, "LBP", "2026-01-15"),
        )

    def test_what_is_typed_out_of_sight_is_said_right_above_the_total(self):
        self.page.set_viewport_size({"width": 320, "height": 568})
        line = self.page.locator(".above")
        for size in (100, 200):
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
                # Before a tap, which would scroll to it.
                expect(line).to_be_in_viewport(ratio=0.99)
                for name in ["packs", "model"]:
                    line.tap()
                    field = self.page.locator(f"#{name}")
                    expect(field).to_be_focused()
                    self.assertTrue(field.evaluate(ON_TOP))
                    self.page.keyboard.press("End")  # else a quick second tap
