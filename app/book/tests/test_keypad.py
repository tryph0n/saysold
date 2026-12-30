"""The keypad under the sum of a payment: one more way to type, next to the keyboards of the phone and of a table."""

from book.models import Entry

from .test_offline import Phone, expect

PORTRAIT = [(320, 568), (360, 640), (375, 667), (390, 844)]
SIDEWAYS = [(667, 375), (844, 390)]


class KeypadTest(Phone):
    def setUp(self):
        super().setUp()
        self.debt("Karim", 500000)
        self.open_a_new_copy()
        self.opened = self.page.locator(".rows [name=account][open]")
        self.sum = self.opened.get_by_label("Payment")
        self.keys = self.opened.locator(".keypad")
        self.save = self.opened.get_by_role("button", name="Save payment")

    def open_karim(self, currency="$"):
        self.summary("Karim").tap()
        expect(self.keys).to_be_visible()
        if currency != "$":
            self.choose(currency)

    def choose(self, currency):
        self.opened.locator("fieldset label", has_text=currency).tap()

    def key(self, name):
        return self.keys.get_by_role("button", name=name, exact=True)

    def tap(self, *names):
        for name in names:
            self.key(name).tap()

    def put(self, value, start, end):
        """The sum was typed before, and the cursor is at one place, or some of the sum is selected."""
        self.sum.fill(value)
        self.sum.evaluate(
            "(field, [start, end]) => field.setSelectionRange(start, end)", [start, end]
        )

    def shown(self):
        """The sum, with | where the cursor is."""
        return self.sum.evaluate(
            "({ value, selectionStart: at }) => `${value.slice(0, at)}|${value.slice(at)}`"
        )

    def paste(self, text):
        self.phone.grant_permissions(["clipboard-read", "clipboard-write"])
        self.page.evaluate("(text) => navigator.clipboard.writeText(text)", text)
        self.sum.press("Control+V")

    def cut_off(self):
        """The pieces of the payment that a finger or an eye does not reach without scrolling."""
        return self.opened.evaluate("""(account) => [...account.querySelectorAll('.name bdi, [name=amount], fieldset label, .key, .main, .other-notes')]
            .filter((it) => it.checkVisibility()).filter((it) => {
                const { left, right, top, bottom } = it.getBoundingClientRect();
                const seen = (y) => { const hit = document.elementFromPoint((left + right) / 2, y); return it.contains(hit) || hit?.contains(it); };
                return left < 0 || right > innerWidth || top < 0 || bottom > innerHeight || !seen(top + 2) || !seen(bottom - 2)
                    || it.scrollWidth > it.clientWidth && it.matches('bdi');
            }).map((it) => it.className || it.name || it.textContent)""")

    def test_the_keypad_is_there_when_all_is_in_sight_else_the_phone_has_its_keyboard(
        self,
    ):
        """With LBP, the sentence on other notes takes its place too: over it, the smallest screen has no room for three lines of name."""
        two_lines = "Abou Mohammad El Khoury"
        three_lines = "Establishment Abdel Rahman Kheireddine and Sons"
        self.debt(two_lines)
        self.debt(three_lines)
        self.open_a_new_copy()
        for who, (width, height), size in [
            (who, screen, size)
            for who in ["Karim", two_lines, three_lines]
            for screen in PORTRAIT + SIDEWAYS
            for size in (100, 200)
        ]:
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.goto(self.live_server_url)
            self.page.evaluate(f"document.documentElement.style.fontSize = '{size}%'")
            self.summary(who).tap()
            for currency in ["$", "LBP"]:
                with self.subTest(
                    who=who, width=width, height=height, size=size, currency=currency
                ):
                    self.choose(currency)
                    # Once drawn: the room is measured when the sizes change.
                    keys, keyboard = self.opened.evaluate("""async (account) => {
                        await new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn)));
                        return [[...account.querySelectorAll('.key')].filter((key) => key.checkVisibility()).length, account.querySelector('[name=amount]').inputMode];
                    }""")
                    no_room = (who, width, currency) == (three_lines, 320, "LBP")
                    if (width, height) in PORTRAIT and size == 100 and not no_room:
                        self.assertEqual(keys, 12)
                    if keys:
                        self.assertEqual((keys, keyboard), (12, "none"))
                        self.assertEqual(self.cut_off(), [])
                        sides = self.key("5").bounding_box()
                        self.assertGreaterEqual(
                            min(sides["width"], sides["height"]), 44
                        )
                    else:
                        self.assertEqual(keyboard, "decimal")
                        self.save.scroll_into_view_if_needed()
                        expect(self.save).to_be_in_viewport(ratio=0.99)
            self.page.go_back()

    def test_a_key_types_at_the_cursor_and_the_commas_follow(self):
        self.open_karim()
        for what, (value, start, end), key, shown in [
            ("a comma comes before the cursor", ("234,567", 1, 1), "1", "2,1|34,567"),
            ("a comma goes", ("1,234,567", 1, 1), "Erase", "|234,567"),
            ("a digit in the middle", ("1,234,567", 3, 3), "9", "12,9|34,567"),
            ("erase next to a comma", ("1,234,567", 2, 2), "Erase", "|234,567"),
            ("a selection is replaced", ("1,234,567", 0, 9), "5", "5|"),
            ("a selection is erased", ("1,234,567", 2, 7), "Erase", "1|67"),
            ("only a comma is selected", ("1,234", 1, 2), "Erase", "|234"),
            ("cents have no commas", ("1234.5", 6, 6), "0", "1,234.50|"),
            ("a zero in front", ("1,000", 1, 1), "Erase", "|000"),
            ("a comma for cents", ("12,50", 5, 5), "Erase", "12,5|"),
            ("a second point", ("1,234.5", 7, 7), "Decimal point", "1,234.5.|"),
            ("commas under two points", ("1,234.5.", 5, 5), "Erase", "123|.5."),
            ("erase goes through a pasted sum", ("1.500.", 6, 6), "Erase", "1.500|"),
            ("spaces", ("1 500 000", 9, 9), "7", "1 500 0007|"),
            ("Arabic digits", ("١٥٠٠", 4, 4), "7", "١٥٠٠7|"),
            ("Arabic digits, erased", ("١٥٠٠", 4, 4), "Erase", "١٥٠|"),
        ]:
            with self.subTest(what):
                self.put(value, start, end)
                self.tap(key)
                self.assertEqual(self.shown(), shown)
                expect(self.sum).to_be_focused()

    def test_a_digit_is_corrected_and_the_sum_in_sight_is_the_one_that_is_saved(self):
        """No tap in the field first. In the end, the digit in the middle is erased and typed again."""
        self.open_karim()
        self.tap(*"1294", "Decimal point", *"50")
        self.assertEqual(self.shown(), "1,294.50|")
        self.sum.evaluate("(field) => field.setSelectionRange(4, 4)")
        self.tap("Erase", "3")
        self.assertEqual(self.shown(), "1,23|4.50")
        self.save.tap()
        self.expect_saved("$1,234.50")
        self.assertEqual(Entry.objects.get(kind="payment").amount, 123450)

    def test_what_is_pasted_stays_as_it_is_and_is_read_or_refused_as_shown(self):
        self.debt("Karim", 900000000, "LBP")
        self.open_a_new_copy()
        asked, page = ".receipt .problem", "main:not([data-phone]) .receipt"
        for text, key, shown, place, said in [
            ("١٥٠٠", None, "١٥٠٠", asked, "LBP\u00a01,500"),
            ("١٥٠٠", "7", "١٥٠٠7", asked, "LBP\u00a015,007"),
            ("1 500 000", "7", "1 500 0007", asked, "is not clear"),
            ("1 500 000", None, "1 500 000", page, "LBP\u00a01,500,000"),
        ]:
            with self.subTest(text, key=key):
                self.open_karim("LBP")
                self.sum.focus()
                self.paste(text)
                if key:
                    self.tap(key)
                expect(self.sum).to_have_value(shown)
                self.save.tap()
                expect(self.page.locator(place)).to_contain_text(said)
                self.page.goto(self.live_server_url)

    def test_no_key_turns_cents_into_thousands(self):
        """The server reads "12.500" as twelve thousand five hundred. A key that would give it says why it types nothing."""
        self.open_karim()
        words = self.opened.locator(".told")
        for what, (value, start, end), key, kept in [
            ("a third digit", ("12.50", 5, 5), "0", "12.50|"),
            ("under a thousands comma", ("1,234.50", 8, 8), "0", "1,234.50|"),
            ("a point in the middle", ("12500", 2, 2), "Decimal point", "12|500"),
            ("a digit in the middle", ("12.50", 3, 3), "7", "12.|50"),
            ("one of two points goes", ("12.5.00", 5, 5), "Erase", "12.5.|00"),
            ("two groups", ("1.250.50", 8, 8), "0", "1.250.50|"),
            ("a comma for cents", ("12,50", 5, 5), "0", "12,50|"),
            ("Arabic digits", ("١٢،٥٠", 5, 5), "0", "١٢،٥٠|"),
            ("a mark of a copy", ("12.50\u200f", 6, 6), "0", "12.50\u200f|"),
        ]:
            with self.subTest(what):
                self.put(value, start, end)
                expect(words).to_be_hidden()
                self.tap(key)
                self.assertEqual(self.shown(), kept)
                expect(words).to_be_visible()
                expect(self.keys.get_by_role("status")).to_have_text(
                    "Cents have two digits."
                )
        self.choose("LBP")
        self.put("12.", 3, 3)
        self.tap("000")
        self.assertEqual(self.shown(), "12.|")
        self.choose("$")
        self.put("", 0, 0)
        self.tap(*"12", "Decimal point", *"500")
        self.save.tap()
        self.expect_saved("$12.50")
        self.assertEqual(Entry.objects.get(kind="payment").amount, 1250)

    def test_a_keyboard_goes_on_after_the_keys(self):
        """The commas are of the keypad: "1,234" without its last digit is no "1,23", which would be read as 1.23."""
        self.open_karim()
        self.tap(*"1234")
        for key, shown in [
            ("5", "12,345|"),
            ("Backspace", "1,234|"),
            ("Backspace", "123|"),
            (",", "123,|"),
            ("5", "123,5|"),
        ]:
            self.page.keyboard.press(key)
            self.assertEqual(self.shown(), shown)

    def test_the_other_key_follows_the_currency_and_the_sum_stays(self):
        self.open_karim()
        self.tap(*"12", "Decimal point", "5")
        expect(self.key("000")).to_be_hidden()
        self.choose("LBP")
        expect(self.key("Decimal point")).to_be_hidden()
        expect(self.sum).to_have_value("12.5")
        self.choose("$")
        expect(self.key("000")).to_be_hidden()
        expect(self.sum).to_have_value("12.5")
        self.choose("LBP")
        self.sum.fill("")
        self.tap("7", "000", "000")
        self.assertEqual(self.shown(), "7,000,000|")

    def test_tab_passes_over_the_keys(self):
        self.open_karim()
        self.sum.tap()
        self.tap("1")
        self.page.keyboard.type("5")
        expect(self.sum).to_have_value("15")
        self.page.keyboard.press("Tab")
        expect(self.opened.get_by_role("radio", name="$")).to_be_focused()
        self.page.keyboard.press("Tab")
        expect(self.save).to_be_focused()

    def test_a_screen_reader_hears_the_sum_once_when_the_typing_pauses(self):
        self.page.clock.install()
        self.open_karim()
        heard = """() => { window.heard = []; new MutationObserver(() => heard.push(document.querySelector('.keypad [role=status]').textContent))
            .observe(document.querySelector('.keypad [role=status]'), { childList: true }); }"""
        self.page.evaluate(heard)
        self.tap(*"1500")
        self.page.clock.run_for(5000)
        self.assertEqual(self.page.evaluate("heard"), ["$ 1,500"])

    def test_the_phone_turns_while_a_sum_is_typed_and_again_before_it_is_saved(self):
        self.open_karim()
        self.tap(*"1234")
        self.page.set_viewport_size({"width": 667, "height": 375})
        expect(self.keys).to_be_hidden()
        expect(self.sum).to_have_attribute("inputmode", "decimal")
        expect(self.sum).to_be_focused()
        self.page.keyboard.press(".")
        self.page.set_viewport_size({"width": 375, "height": 667})
        expect(self.keys).to_be_visible()
        expect(self.sum).to_have_attribute("inputmode", "none")
        self.tap("5")
        expect(self.sum).to_have_value("1,234.5")
        self.page.set_viewport_size({"width": 667, "height": 375})
        expect(self.keys).to_be_hidden()
        self.save.tap()
        self.expect_saved("$1,234.50")
        self.assertEqual(Entry.objects.get(kind="payment").amount, 123450)

    def test_fingers_that_type_fast_lose_no_digit_and_double_none(self):
        self.open_karim()
        send = self.phone.new_cdp_session(self.page).send
        one, six = [self.key(name).bounding_box() for name in "16"]

        def at(box, more=0):
            return {
                "x": box["x"] + box["width"] / 2 + more,
                "y": box["y"] + box["height"] / 2,
            }

        def fingers(kind, *points):
            send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

        first, second = {**at(one), "id": 1}, {**at(six), "id": 2}
        edge = one["width"] / 2
        for what, moves, shown in [
            (
                "the second thumb is down before the first is up",
                [
                    ("touchStart", first),
                    ("touchStart", first, second),
                    ("touchEnd", second),
                    ("touchEnd",),
                ],
                "16|",
            ),
            (
                "it rolls over the edge of the key",
                [
                    ("touchStart", {**at(one, edge - 3), "id": 1}),
                    ("touchMove", {**at(one, edge + 9), "id": 1}),
                    ("touchEnd",),
                ],
                "1|",
            ),
            (
                "it goes away",
                [
                    ("touchStart", first),
                    ("touchMove", {**at(one, one["width"] + 9), "id": 1}),
                    ("touchEnd",),
                ],
                "|",
            ),
        ]:
            with self.subTest(what):
                self.sum.fill("")
                for move in moves:
                    fingers(*move)
                self.assertEqual(self.shown(), shown)
        self.sum.fill("")
        for _ in range(8):
            self.page.touchscreen.tap(at(one)["x"], at(one)["y"])
        self.page.touchscreen.tap(at(one, edge + 2)["x"], at(one)["y"])  # a gap
        self.assertEqual(self.shown(), "111,111,111|")
        self.key("6").evaluate("(key) => key.click()")  # as a screen reader does
        self.assertEqual(self.shown(), "1,111,111,116|")

    def test_a_key_moves_nothing_and_saves_nothing(self):
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.open_karim()
        self.opened.evaluate("(it) => it.scrollTo(0, 40)")
        places = "(it) => [...it.querySelectorAll('summary, nav, .money, label, .key, .main')].map((it) => it.getBoundingClientRect().top)"
        before = self.opened.evaluate(places)
        self.tap(*"123456789", "Erase")
        self.assertEqual(self.opened.evaluate(places), before)
        expect(self.sum).to_have_value("12,345,678")
        self.assertFalse(Entry.objects.filter(kind="payment").exists())

    def test_the_words_about_cents_fit_beside_the_currencies_and_move_nothing(self):
        places = """(it) => [...it.querySelectorAll('.name, .owing, nav, .money, .figure, fieldset label, .key, .main')]
            .map((it) => Object.values(it.getBoundingClientRect().toJSON()))"""
        for (width, height), size in [(s, z) for s in PORTRAIT for z in (100, 200)]:
            with self.subTest(width=width, size=size):
                self.page.set_viewport_size({"width": width, "height": height})
                self.page.goto(self.live_server_url)
                self.page.evaluate(
                    f"document.documentElement.style.fontSize = '{size}%'"
                )
                self.open_karim()
                self.tap("1", "Decimal point", *"50")
                before = self.opened.evaluate(places)
                self.tap("0")
                words = self.opened.locator(".told")
                expect(words).to_have_text("Cents have two digits.")
                self.assertEqual(self.opened.evaluate(places), before)
                covered = words.evaluate("""(it) => {
                    const near = (other) => other.getBoundingClientRect(), range = new Range(); range.selectNodeContents(it);
                    const lines = [...range.getClientRects()], card = near(it.closest('.money'));
                    const others = [...it.closest('form').querySelectorAll('fieldset, .figure input')].map(near);
                    return lines.flatMap((l) => [l.left < card.left || l.right > card.right || l.top < card.top,
                        ...others.map((o) => l.left < o.right && l.right > o.left && l.top < o.bottom - 1 && l.bottom > o.top + 1)]);
                }""")
                self.assertGreater(len(covered), 0)
                self.assertNotIn(True, covered)
                self.page.go_back()

    def test_what_takes_the_focus_is_not_under_the_keys(self):
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.open_karim()
        self.page.keyboard.press("Tab")
        for link in [
            self.opened.locator(".share > summary"),
            self.opened.get_by_role("link", name="Sales and payments"),
        ]:
            expect(link).to_be_focused()
            box, form = (
                link.bounding_box(),
                self.opened.locator(".payment").bounding_box(),
            )
            self.assertLessEqual(box["y"] + box["height"], form["y"] + 1)
            self.page.keyboard.press("Tab")
