"""The payment, which opens over the list, or over the page of a customer. And this page."""

from book.models import Entry

from .test_offline import Phone, expect


class PaymentTest(Phone):
    def setUp(self):
        super().setUp()
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.opened = self.page.locator("[name=account][open]")
        self.sum = self.opened.get_by_label("Payment")

    def text_at(self, size):
        self.page.evaluate(f"document.documentElement.style.fontSize = '{size}%'")

    def test_the_first_tap_on_a_currency_chooses_it(self):
        """The finger leaves the sum: what is above must keep its height, or the currency slips away from under it."""
        for width, size in [(w, s) for w in (320, 390) for s in (100, 160, 200)]:
            self.page.set_viewport_size({"width": width, "height": 568})
            for typed in [None, "", "5"]:
                with self.subTest(width=width, size=size, typed=typed):
                    self.page.goto(self.live_server_url)
                    self.text_at(size)
                    self.summary("Karim").tap()
                    for currency, value in [("LBP", "LBP"), ("$", "USD")]:
                        if typed is not None:
                            self.sum.tap()
                            self.sum.fill(typed)
                        label = self.opened.locator("fieldset label", has_text=currency)
                        label.scroll_into_view_if_needed()
                        box = label.bounding_box()
                        self.page.touchscreen.tap(
                            box["x"] + box["width"] / 2, box["y"] + box["height"] - 4
                        )
                        expect(
                            self.opened.locator("[name=currency]:checked")
                        ).to_have_value(value, timeout=1000)
                    self.page.go_back()

    def test_on_the_smallest_phone_everything_can_be_reached_and_no_sum_is_cut(self):
        """With text twice as large, a long name, two long sums, and an entry that waits."""
        name = "Establishment Abdel Rahman Kheireddine and Sons"
        for amount, currency in [(123456700, "USD"), (98765432100, "LBP")]:
            self.debt(name, amount, currency)
        self.open_a_new_copy()
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.cut_the_network()
        self.summary(name).tap()
        self.pay("1234567")
        expect(self.waiting).to_have_count(1)
        self.page.goto(self.live_server_url)
        self.text_at(200)
        self.summary(name).tap()
        self.unfold()
        self.page.set_viewport_size({"width": 844, "height": 390})
        self.opened.locator("fieldset label", has_text="LBP").tap()
        self.sum.fill("98765432100")
        self.sum.blur()
        self.page.set_viewport_size({"width": 320, "height": 568})  # the phone turns
        self.until(
            "(({ scrollWidth, clientWidth }) => scrollWidth <= clientWidth)(document.querySelector('.rows [name=amount]'))"
        )
        self.assertEqual(self.opened.locator(".owing .sum").count(), 2)
        # Each piece is brought into sight as a person does. A finger can then hit its middle, and it is whole from side to side.
        missed = self.opened.evaluate("""(panel) => [...panel.querySelectorAll('.back, .name bdi, .owing .sum, .owing .note, .written, .waits span, a, .share > summary, .unsure, .payment label, .payment input:not([type=hidden]), .payment button')].filter((it) => {
            if (!it.getClientRects().length) return false;
            it.scrollIntoView({ block: 'end' });
            const range = document.createRange();
            range.selectNodeContents(it);
            const box = it.getBoundingClientRect(), words = it.matches('input') ? box : range.getBoundingClientRect();
            const hit = document.elementFromPoint(words.left + words.width / 2, box.top + Math.min(box.height, 20) / 2);
            return !it.contains(hit) && !hit?.contains(it) || words.left < 0 || words.right > innerWidth || it.scrollWidth > it.clientWidth + 1 && it.matches('input')
                || it.matches('.sum') && words.height > 1.9 * parseFloat(getComputedStyle(it).fontSize);
        }).map((it) => it.outerHTML)""")
        self.assertEqual(missed, [])

    def test_the_keyboard_that_lies_over_the_page_hides_nothing_of_the_payment(self):
        """Most phones draw it over a page that keeps its size, and may push the page up: only the visual viewport tells."""
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.summary("Karim").tap()
        self.sum.tap()
        self.page.evaluate("""() => {
            for (const [name, value] of [['height', 330], ['offsetTop', 60]]) {
                Object.defineProperty(visualViewport, name, { configurable: true, get: () => value });
            }
            visualViewport.dispatchEvent(new Event('resize'));
        }""")
        for it in [
            self.opened.locator(".name bdi"),
            self.sum,
            self.opened.get_by_role("button", name="Save payment"),
        ]:
            box = it.bounding_box()
            self.assertGreaterEqual(box["y"], 60)
            self.assertLessEqual(box["y"] + box["height"], 60 + 330)
        self.page.evaluate("""() => {
            for (const name of ['height', 'offsetTop']) delete visualViewport[name];
            visualViewport.dispatchEvent(new Event('resize'));
        }""")
        box = self.opened.bounding_box()
        self.assertEqual((box["y"], box["height"]), (0, 568))

    def test_what_waits_is_under_the_sums_and_moves_nothing_when_it_is_sent(self):
        self.cut_the_network()
        for amount in ["50", "20"]:
            self.summary("Karim").tap()
            self.pay(amount)
        expect(self.waiting).to_have_count(2)
        self.summary("Karim").tap()
        waits = self.opened.locator(".waits")
        expect(waits).to_be_visible()
        expect(waits).to_have_text("Not sent yet: Payment, $50; Payment, $20")
        expect(self.opened.locator(".owing")).to_contain_text("$510")
        expect(self.opened.locator(".keypad")).to_be_visible()  # once drawn
        places = """() => [...document.querySelectorAll('.share, [open] nav > a, .payment input, .payment button')]
            .map((it) => it.getBoundingClientRect().top)"""
        before = self.page.evaluate(places)
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.opened.locator(".owing")).to_contain_text("$440")
        expect(waits).to_be_hidden()
        self.assertEqual(self.page.evaluate(places), before)

    def test_who_owes_nothing_and_who_is_new_can_pay_too(self):
        """Paid in advance is said. Nothing is owed by a new name: no sums, no statement and no page."""
        Entry.objects.create(
            kind="payment", customer=self.karim, amount=56000, day="2026-01-02"
        )
        self.open_a_new_copy()
        self.find("Karim")
        self.summary("Karim").tap()
        expect(self.opened.locator(".owing")).to_have_text(
            "Owes nothingPaid in advance: $50"
        )
        self.pay("5")
        expect(self.said).to_contain_text("Karim")
        self.find("Zed")
        self.page.get_by_text("Payment from a new customer: Zed").tap()
        expect(self.opened.get_by_text("Zed")).to_be_visible()
        for words in ["Sums from", "Send on WhatsApp", "Sales and payments"]:
            expect(self.opened.get_by_text(words)).to_have_count(0)
        self.pay("6")
        expect(self.said).to_contain_text("Zed")
        self.assertEqual(
            list(
                Entry.objects.filter(amount__in=[500, 600])
                .order_by("amount")
                .values_list("customer__name", flat=True)
            ),
            ["Karim", "Zed"],
        )

    def test_the_name_of_the_field_says_the_currency(self):
        self.summary("Karim").tap()
        for currency, name in [("LBP", "Payment LBP"), ("$", "Payment $")]:
            self.opened.locator("fieldset label", has_text=currency).tap()
            expect(self.sum).to_have_accessible_name(name)

    def test_a_tap_on_the_card_goes_to_the_sum_and_one_on_a_currency_does_not(self):
        self.summary("Karim").tap()
        card = self.opened.locator(".money")
        for place, position in [
            (self.opened.locator(".unit"), None),
            (card, {"x": 4, "y": 4}),  # its edge
            (card, {"x": 40, "y": 12}),  # above "Payment"
        ]:
            place.tap(position=position)
            expect(self.sum).to_be_focused()
            self.opened.locator("fieldset label", has_text="LBP").tap()
            expect(self.sum).not_to_be_focused()

    def test_a_payment_is_saved_without_the_script(self):
        plain = self.browser.new_context(
            java_script_enabled=False,
            storage_state=self.phone.storage_state(),
            viewport={"width": 375, "height": 667},
        )
        self.addCleanup(plain.close)
        page = plain.new_page()
        page.goto(self.live_server_url)
        page.locator("[data-name=Karim] > summary").click()
        page.get_by_role("link", name="Sales and payments").click()
        page.locator("[name=account] > summary").click()
        expect(page.locator(".keypad")).to_be_hidden()
        expect(page.get_by_label("Payment")).to_have_attribute("inputmode", "decimal")
        page.get_by_label("Payment").fill("110")
        page.get_by_role("button", name="Save payment").click()
        expect(page.locator("#said")).to_contain_text("Payment written")
        self.assertEqual(self.owes(), 40000)

    def test_a_payment_from_the_page_of_a_customer_is_saved_or_waits_in_the_phone(self):
        his_page = self.live_server_url + self.karim.get_absolute_url()
        self.page.goto(his_page)
        self.until("Boolean(timer)")  # his page has its copy
        self.summary("Karim").tap()
        expect(self.opened.locator(".owing")).to_contain_text("$510")
        self.pay("110")
        expect(self.said).to_contain_text("Payment written")
        self.assertEqual(self.owes(), 40000)
        self.cut_the_network()
        self.page.goto(his_page)
        expect(self.page.locator("#offline")).to_be_visible()
        self.summary("Karim").tap()
        self.pay("50")
        expect(self.waiting).to_contain_text("Payment")
        self.bring_the_network_back()
        self.page.evaluate("dispatchEvent(new Event('online'))")
        expect(self.said).to_contain_text("Payment written")
        self.assertEqual(self.owes(), 35000)

    def test_the_page_of_a_customer_fits_the_smallest_phone(self):
        """A name of 80 letters, the longest sums, in large text too: all in sight, and each sum on one line."""
        name = "Establishment Abdel Rahman Kheireddine and Sons, Import and Export, Tripoli Mina"
        self.assertEqual(len(name), 80)
        self.debt(name, 123456700)
        self.debt(name, 1250000000, "LBP")
        customer = self.debt(name, 1250000000, "LBP", "2026-01-02").customer
        Entry.objects.create(
            kind="payment",
            customer=customer,
            amount=1250000001,
            currency="LBP",
            day="2026-01-03",
        )
        self.page.goto(self.live_server_url + customer.get_absolute_url())
        self.until("Boolean(timer)")
        self.page.set_viewport_size({"width": 320, "height": 568})
        for size in (100, 200):
            with self.subTest(size=size):
                self.text_at(size)
                wrong = self.page.evaluate("""() => {
                    const lines = (it) => { const range = new Range(); range.selectNodeContents(it); return [...range.getClientRects()]; };
                    const seen = [...document.querySelectorAll('main *, footer *')].filter((it) => it.checkVisibility({ visibilityProperty: true }) && !it.closest('.unseen, svg'));
                    const outside = seen.filter((it) => !it.children.length && lines(it).some((line) => line.left < 0 || line.right > innerWidth));
                    const tall = (it) => { const range = new Range(); range.selectNodeContents(it); return range.getBoundingClientRect().height; };
                    const broken = seen.filter((it) => it.matches('bdi[dir=ltr]') && tall(it) > 1.9 * parseFloat(getComputedStyle(it).fontSize));
                    return [...outside, ...broken].map((it) => it.outerHTML);
                }""")
                self.assertEqual(wrong, [])
                self.assertEqual(
                    self.page.evaluate("document.documentElement.scrollWidth"), 320
                )
                self.assertGreater(self.page.locator("main bdi[dir=ltr]").count(), 8)
