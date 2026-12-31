"""An open customer closes with what a person tries: "Back" of the phone, Escape, his first line. And the keyboard."""

from django.contrib.sessions.models import Session

from book.models import Customer, Entry

from .test_offline import Phone, expect


class CloseCustomerTest(Phone):
    def setUp(self):
        super().setUp()
        for name in ["Layla", "Samir", "Walid"]:
            self.debt(name)
        self.open_a_new_copy()
        self.page.goto("about:blank")  # what one "Back" too many shows
        self.page.goto(self.live_server_url)
        self.opened = self.page.locator("[name=account][open]")
        self.sum = self.opened.get_by_label("Payment")

    def back(self):
        self.page.go_back()

    def escape(self):
        self.page.keyboard.press("Escape")

    def expect_open(self, name):
        expect(self.opened).to_have_attribute("data-name", name)

    def expect_the_list(self):
        expect(self.opened).to_have_count(0)
        expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
        self.assertEqual(self.page.url, f"{self.live_server_url}/")

    def expect_one_back_to_leave(self):
        """Nothing stays behind in the history."""
        self.expect_the_list()
        self.back()
        self.assertEqual(self.page.url, "about:blank")

    def focused(self):
        """The row or the "Payment" that has the focus, by the name of its customer."""
        return self.page.evaluate(
            "document.activeElement.closest('[name=account] > summary')?.parentElement.dataset.name"
        )

    def test_each_way_to_close_brings_the_list_back_and_leaves_nothing_in_the_history(
        self,
    ):
        self.find("a")
        for close in [self.back, self.escape, self.close_customer] * 2:
            for name in ["Layla", "Walid"]:
                self.summary(name).tap()
                self.expect_open(name)
                close()
                self.expect_the_list()
                self.assertEqual(self.focused(), name)
        expect(self.page.locator("[data-search]")).to_have_value("a")
        self.expect_one_back_to_leave()

    def test_a_page_loaded_again_shows_the_customer_who_was_open(self):
        self.find("Sam")
        self.summary("Samir").tap()
        self.page.reload()
        self.expect_open("Samir")
        self.pay("5")
        self.expect_saved("Samir")
        self.done()
        self.find("Zed")
        self.page.get_by_text("Payment from a new customer: Zed").tap()
        self.page.reload()
        expect(self.opened.locator("summary")).to_contain_text("Zed")
        self.back()
        expect(self.page.locator("[data-search]")).to_have_value("Zed")
        self.expect_one_back_to_leave()

    def test_back_from_the_page_of_a_customer_shows_him_open_then_the_list(self):
        self.summary("Samir").tap()
        self.opened.get_by_role("link", name="Sales and payments").tap()
        expect(self.page.get_by_role("heading", name="Samir")).to_be_visible()
        self.back()
        self.expect_open("Samir")
        self.back()
        self.expect_one_back_to_leave()

    def test_the_payment_on_the_page_of_a_customer_closes_like_a_row(self):
        """And the page stays: to load it again takes seconds on a slow network, and shows an old copy without one."""
        self.page.goto(
            self.live_server_url + Customer.objects.get(name="Samir").get_absolute_url()
        )
        self.page.evaluate("window.same = true")
        title = self.page.get_by_role("heading", name="Samir")
        for close in [self.escape, self.close_customer, self.back]:
            self.summary("Samir").tap()
            self.expect_open("Samir")
            expect(title).to_be_hidden()
            close()
            expect(self.opened).to_have_count(0)
            expect(title).to_be_visible()
            self.assertEqual(self.focused(), "Samir")
        self.assertTrue(self.page.evaluate("window.same"))
        self.back()  # nothing stays behind in the history
        self.expect_the_list()

    def test_after_payments_one_back_leaves(self):
        for amount in ["5", "6"]:
            self.summary("Samir").tap()
            self.pay(amount)
            self.expect_saved(f"${amount}")
            self.done()
        self.expect_one_back_to_leave()

    def test_a_session_that_ends_while_a_customer_is_open_leaves_nothing_behind(self):
        self.summary("Samir").tap()
        Session.objects.all().delete()
        self.look_again()
        expect(self.page.get_by_role("button", name="Sign in")).to_be_visible()
        self.back()
        self.assertEqual(self.page.url, "about:blank")

    def test_forward_from_a_refused_entry_being_corrected_shows_the_customer(self):
        self.from_the_list(lambda: self.sell("1.5000"))
        expect(self.waiting).to_contain_text("not clear")
        self.summary("Samir").tap()
        self.back()
        self.page.get_by_role("button", name="Correct it").tap()
        expect(self.page.get_by_label("Total")).to_have_value("1.5000")
        self.page.go_forward()  # Samir is not in this page any more
        self.expect_open("Samir")
        self.back()
        self.expect_the_list()
        expect(self.waiting).to_have_count(1)

    def test_forward_opens_him_again_or_shows_the_list_when_he_is_gone(self):
        self.summary("Samir").tap()
        self.back()
        self.expect_the_list()
        self.page.go_forward()
        self.expect_open("Samir")
        self.back()
        self.expect_the_list()
        Entry.objects.filter(customer__name="Samir").delete()
        Customer.objects.get(name="Samir").delete()
        self.page.reload()
        self.until(  # the copy that the next load shows is renewed
            "caches.match('/').then((copy) => copy.text()).then((page) => !page.includes('Samir'))"
        )
        self.page.reload()
        expect(self.summary("Samir")).to_have_count(0)
        self.page.go_forward()
        self.until("history.state === null")
        self.expect_one_back_to_leave()

    def test_the_focus_goes_to_the_row_of_a_new_customer_written_by_another_phone(self):
        self.find("Zed")
        self.page.get_by_text("Payment from a new customer: Zed").tap()
        self.debt("Zed")
        self.look_again()
        expect(self.summary("Zed")).to_have_count(1)
        self.escape()
        self.expect_the_list()
        self.assertEqual(self.focused(), "Zed")

    def test_a_sum_that_was_typed_is_still_there_for_the_same_customer_only(self):
        self.summary("Samir").tap()
        self.opened.locator("[name=currency][value=LBP]").tap()
        size = "(field) => getComputedStyle(field).fontSize"
        full = self.sum.evaluate(size)
        self.sum.fill("98765432100")
        fitted = self.sum.evaluate(size)
        for open_again in [self.summary("Samir").tap, self.page.go_forward]:
            self.escape()
            self.expect_the_list()
            open_again()
            expect(self.sum).to_have_value("98765432100")
            expect(self.sum).to_have_css("font-size", fitted)
            expect(self.opened.locator("[name=currency]:checked")).to_have_value("LBP")
        self.escape()
        self.expect_the_list()
        self.summary("Layla").tap()
        expect(self.sum).to_have_value("")
        expect(self.sum).to_have_css("font-size", full)
        expect(self.opened.locator("[name=currency]:checked")).to_have_value("USD")
        self.assertFalse(Entry.objects.exclude(kind="old").exists())

    def test_a_sum_typed_for_somebody_new_is_not_there_for_another_new_name(self):
        self.find("Zed")
        self.page.get_by_text("Payment from a new customer: Zed").tap()
        self.sum.fill("99")
        self.close_customer()
        self.expect_the_list()
        self.find("Zoe")
        self.page.get_by_text("Payment from a new customer: Zoe").tap()
        expect(self.sum).to_have_value("")

    def test_nothing_closes_and_nothing_is_erased_while_a_sum_is_typed(self):
        samir = Customer.objects.get(name="Samir")
        row = self.page.locator(f"[data-key='{samir.pk}'] > summary")
        row.tap()
        self.opened.locator("[name=currency][value=LBP]").tap()
        self.sum.tap()
        self.page.keyboard.type("77")

        def expect_everything():
            expect(self.sum).to_be_focused()
            expect(self.sum).to_have_value("77")
            expect(self.opened.locator("[name=currency]:checked")).to_have_value("LBP")
            expect(self.opened.locator(".back")).to_have_count(1)

        self.debt("Samir", 7000)  # on another phone
        self.look_again()
        expect(row).to_contain_text("$120")
        expect(self.opened.locator(".owing")).to_contain_text("$120")
        expect_everything()
        self.cut_the_network()
        self.look_again()
        expect(self.page.locator("#offline")).not_to_have_attribute("hidden", "")
        expect_everything()
        Customer.objects.filter(pk=samir.pk).update(name="Samir Haddad")
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(row).to_contain_text("Samir Haddad")
        expect_everything()
        Entry.objects.filter(customer=samir).delete()
        self.look_again()
        expect(row).not_to_contain_text("$")
        expect_everything()
        self.escape()
        self.expect_the_list()
        expect(row).to_be_focused()

    def tab(self, key="Tab"):
        """One press, and where the focus is then: in what opened, at the bottom, on the list behind, or out of the page."""
        self.page.keyboard.press(key)
        return self.page.evaluate("""(() => {
            const it = document.activeElement;
            if (it === document.body) return ["out", ""];
            const where = it.closest(".rows [name=account][open]") ? "customer" : it.closest("footer") ? "bottom" : "behind";
            return [where, it.name || it.innerText.trim().split("\\n")[0]];
        })()""")

    def focus_in_sight(self):
        """What has the focus has an edge that says so, and nothing covers it."""
        return self.page.evaluate("""(() => {
            const it = document.activeElement, { left, width, top, height } = it.getBoundingClientRect();
            const edged = [it, it.nextElementSibling, it.closest(".money")].some((one) => one
                && getComputedStyle(one).outlineStyle === "solid" && parseFloat(getComputedStyle(one).outlineWidth) >= 3);
            const hit = document.elementFromPoint(left + width / 2, top + height / 2);
            return edged && (it.contains(hit) || it.parentElement.contains(hit));
        })()""")

    def test_with_the_keyboard_only_a_customer_is_opened_paid_and_left(self):
        self.summary("Walid").tap()
        self.pay("7")
        self.expect_saved("$7")
        self.done()
        self.page.locator("[data-search]").focus()
        while self.focused() != "Samir":
            self.assertEqual(self.tab()[0], "behind")
        self.page.keyboard.press("Enter")
        self.expect_open("Samir")
        self.assertEqual(self.focused(), "Samir")
        while self.tab()[1] != "Send on WhatsApp":
            pass
        self.page.keyboard.press("Enter")
        expect(self.opened.get_by_role("link", name="English")).to_be_visible()
        for key in ["Tab", "Shift+Tab"]:
            stops = []
            for _ in range(20):
                stops.append(self.tab(key))
                self.assertTrue(stops[-1][0] == "out" or self.focus_in_sight(), stops)
            self.assertEqual({where for where, _ in stops} - {"out"}, {"customer"})
            for stop in [
                ("customer", "amount"),
                ("customer", "currency"),
                ("customer", "English"),
                ("customer", "Save payment"),
                ("customer", "Sales and payments"),
            ]:
                self.assertIn(list(stop), stops)
        self.escape()
        self.expect_the_list()
        self.assertEqual(self.focused(), "Samir")
        self.page.keyboard.press("Space")
        self.expect_open("Samir")
        while self.tab()[1] != "amount":
            pass
        self.page.keyboard.type("8")
        self.page.keyboard.press("Enter")
        self.expect_saved("Samir $8")
        expect(self.title).to_be_focused()  # the page says what was written
        while self.tab()[1] != "Done":
            self.assertTrue(self.focus_in_sight())
        self.page.keyboard.press("Enter")
        expect(self.summary("Samir")).to_be_focused()
        self.assertEqual(
            [one.customer.name for one in Entry.objects.filter(amount=800)], ["Samir"]
        )

    def test_a_held_enter_opens_a_customer_once(self):
        self.summary("Samir").focus()
        for _ in range(8):  # the key stays down: the browser repeats it
            self.page.keyboard.down("Enter")
        self.page.keyboard.up("Enter")
        self.expect_open("Samir")
        self.back()
        self.expect_one_back_to_leave()

    def test_the_row_keeps_the_focus_when_the_keyboard_of_the_phone_goes_with_him(self):
        # No room for the keypad: the phone opens its keyboard.
        self.page.set_viewport_size({"width": 667, "height": 375})
        self.summary("Samir").tap()
        self.sum.tap()
        self.page.set_viewport_size({"width": 667, "height": 200})
        self.until("least === 200")  # the page has seen the keyboard
        self.back()
        self.expect_the_list()
        self.page.set_viewport_size({"width": 667, "height": 375})
        self.until("least === 375")
        self.assertEqual(self.focused(), "Samir")
