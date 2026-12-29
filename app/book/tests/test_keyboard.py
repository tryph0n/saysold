"""Choosing the customer of a sale or of an old debt with a keyboard, with a finger, and with no script."""

from book.models import Entry

from .test_offline import Phone, expect


class ChooseWithKeyboardTest(Phone):
    def setUp(self):
        super().setUp()
        for name in ["Layla", "Samir"]:
            self.debt(name)
        self.open_a_new_copy()
        expect(self.page.get_by_role("link", name="New sale")).to_be_visible()

    def names(self):
        """The customers in the order of the screen."""
        return self.page.evaluate(
            "[...document.querySelectorAll('.customers .row[data-name]')].map((row) => row.dataset.name)"
        )

    def open(self, path):
        self.page.goto(self.live_server_url + path)
        self.page.locator("[data-search]").focus()

    def focused(self):
        return self.page.evaluate("document.activeElement.dataset.name")

    def tab_to(self, name):
        for _ in range(5):
            self.page.keyboard.press("Tab")
            if self.focused() == name:
                return
        self.fail(f"Tab never stopped on {name}")

    def back_to_other_customer(self):
        another = self.page.get_by_role("button", name="Other customer")
        for _ in range(8):  # through the fields above the total
            self.page.keyboard.press("Shift+Tab")
            if another.evaluate("link => link === document.activeElement"):
                return
        self.fail("Shift+Tab never stopped on Other customer")

    def written(self, amount=18000):
        self.wait_for(
            lambda: Entry.objects.filter(amount=amount).exists(), "the entry is written"
        )
        return Entry.objects.get(amount=amount)

    def test_tab_stops_on_each_customer_with_a_visible_focus_and_chooses_nobody(self):
        for path in ["/sell/", "/old/"]:
            with self.subTest(path):
                self.page.goto(self.live_server_url + path)
                self.page.locator(".back").focus()
                self.page.keyboard.press("Tab")
                self.assertEqual(
                    self.page.evaluate("document.activeElement.type"), "search"
                )
                names = self.names()
                self.assertCountEqual(names, ["Karim", "Layla", "Samir"])
                for name in names:
                    self.page.keyboard.press("Tab")
                    self.assertEqual(self.focused(), name)
                    self.assertEqual(
                        self.page.evaluate(
                            "(({ outlineStyle, outlineWidth }) => outlineStyle + ' ' + outlineWidth)(getComputedStyle(document.activeElement))"
                        ),
                        "solid 3px",
                    )
                for key in ["ArrowDown", "ArrowUp", "Shift+Tab", "Tab", "ArrowRight"]:
                    self.page.keyboard.press(key)
                self.assertEqual(
                    self.page.locator(".customers .row:visible").count(), 3
                )
                expect(self.page.locator(".rest")).to_be_hidden()

    def choose_in_the_middle_and_type(self, path, key, amount):
        self.open(path)
        middle = self.names()[1]
        self.tab_to(middle)
        self.page.keyboard.press(key)
        self.assertEqual(self.page.evaluate("document.activeElement.name"), "amount")
        self.page.keyboard.type(amount)
        return middle

    def test_enter_or_space_on_a_customer_in_the_middle_chooses_it_and_the_sale_is_saved(
        self,
    ):
        for key, amount in [("Enter", "181"), ("Space", "182")]:
            with self.subTest(key):
                middle = self.choose_in_the_middle_and_type("/sell/", key, amount)
                self.page.keyboard.press("Enter")
                entry = self.written(int(amount) * 100)
                self.assertEqual((entry.kind, entry.customer.name), ("sale", middle))
                self.page.wait_for_url(self.live_server_url + "/")

    def test_enter_on_a_customer_in_the_middle_chooses_it_and_the_old_debt_is_saved(
        self,
    ):
        middle = self.choose_in_the_middle_and_type("/old/", "Enter", "183")
        self.page.get_by_label("Since").fill("2026-01-01")  # a day is always asked
        self.page.keyboard.press("Enter")
        entry = self.written(18300)
        self.assertEqual((entry.kind, entry.customer.name), ("old", middle))

    def test_a_held_enter_chooses_at_most_once_and_saves_nothing(self):
        self.open("/sell/")
        self.page.keyboard.type("Zed")
        self.page.keyboard.press("Tab")
        self.page.keyboard.press("Enter")
        self.page.keyboard.type("66")
        self.back_to_other_customer()
        for _ in range(8):  # the key stays down: the browser repeats it
            self.page.keyboard.down("Enter")
        self.page.keyboard.up("Enter")
        self.assertEqual(self.page.evaluate("document.activeElement.type"), "search")
        expect(self.page.locator(".rest")).to_be_hidden()
        self.page.wait_for_timeout(1000)  # what a repeat would have saved is on its way
        self.assertEqual(Entry.objects.filter(amount=6600).count(), 0)

    def test_a_tap_puts_the_focus_in_the_sum_and_other_customer_brings_the_list_back(
        self,
    ):
        self.open("/sell/")
        self.page.get_by_role("button", name="Layla").tap()
        self.assertEqual(self.page.evaluate("document.activeElement.name"), "amount")
        self.page.get_by_role("button", name="Other customer").tap()
        self.assertNotEqual(self.page.evaluate("document.activeElement.type"), "search")
        expect(self.page.locator(".customers .row:visible")).to_have_count(3)

    def test_other_customer_with_the_keyboard_keeps_the_sum_and_the_second_customer_gets_it(
        self,
    ):
        self.open("/sell/")
        first, second = self.names()[:2]
        self.tab_to(first)
        self.page.keyboard.press("Enter")
        self.page.keyboard.type("180")
        self.back_to_other_customer()
        self.page.keyboard.press("Enter")
        self.assertEqual(self.page.evaluate("document.activeElement.type"), "search")
        expect(self.page.locator(".customers .row:visible")).to_have_count(3)
        self.tab_to(second)
        self.page.keyboard.press("Space")
        expect(self.page.get_by_label("Total")).to_have_value("180")
        self.page.keyboard.press("Enter")
        self.assertEqual(self.written().customer.name, second)

    def test_a_new_name_is_typed_chosen_and_saved_with_the_keyboard(self):
        self.open("/sell/")
        self.page.keyboard.type("Zed")
        self.page.keyboard.press("Tab")
        self.page.keyboard.press("Enter")
        self.page.keyboard.type("180")
        self.page.keyboard.press("Enter")
        self.assertEqual(self.written().customer.name, "Zed")

    def test_the_keyboard_choice_works_on_the_copy_without_network(self):
        self.page.get_by_role("link", name="New sale").tap()
        self.cut_the_network()
        self.page.locator("[data-search]").focus()
        name = self.names()[1]
        self.tab_to(name)
        self.page.keyboard.press("Enter")
        self.page.keyboard.type("180")
        self.page.keyboard.press("Enter")
        expect(self.waiting).to_contain_text(name)
        self.bring_the_network_back()
        self.assertEqual(self.written().customer.name, name)

    def test_a_page_without_the_script_still_lets_a_person_choose_and_save(self):
        phone = self.browser.new_context(java_script_enabled=False)
        self.addCleanup(phone.close)
        page = phone.new_page()
        page.goto(self.live_server_url)
        page.get_by_label("Your name").fill("Rana")
        page.get_by_label("Password").fill("cotton-and-linen")
        page.get_by_role("button", name="Sign in").click()
        page.goto(self.live_server_url + "/sell/")
        page.get_by_role("button", name="Layla").click()  # a link
        page.get_by_label("Total").fill("180")
        page.get_by_role("button", name="On credit").click()
        self.assertEqual(self.written().customer.name, "Layla")
        page.goto(self.live_server_url + "/sell/")
        page.locator("[data-search]").fill("Zed")
        page.get_by_label("Total").fill("1.5000")  # refused
        page.get_by_role("button", name="On credit").click()
        expect(page.get_by_text("New customer: Zed")).to_be_visible()
        page.get_by_label("Total").fill("190")
        page.get_by_role("button", name="On credit").click()
        self.assertEqual(self.written(19000).customer.name, "Zed")
