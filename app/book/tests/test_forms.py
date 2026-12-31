"""The forms with a page of their own, sign-in too, and the pages for no network."""

from datetime import date

from django.test import override_settings
from django.urls import reverse

from book.models import Customer, Entry

from .test_offline import Phone, expect

PIECES = (
    "a, h1, .problem, .note, label, input:not([type=hidden]), select, summary, button"
)


class FormsTest(Phone):
    def setUp(self):
        super().setUp()
        customer = Customer.objects.create(
            name="Establishment Abdel Rahman Kheireddine and Sons", phone="96170123456"
        )
        sale = Entry.objects.create(
            kind="sale",
            customer=customer,
            amount=98765432100,
            currency="LBP",
            paid=12345678900,
            packs=120,
            model="Winter dresses, long, size 38 to 52",
            day=date(2026, 10, 2),
        )
        self.sale = self.live_server_url + reverse("correct", args=[sale.id])
        self.edit = self.live_server_url + reverse("edit", args=[customer.pk])
        self.back = self.live_server_url + reverse(
            "write", args=[customer.pk, "return"]
        )

    def test_on_the_smallest_phone_in_large_text_everything_can_be_reached(self):
        """Also what is refused and what is asked, which come at the top and between the fields."""
        self.page.set_viewport_size({"width": 320, "height": 568})
        for address, typed, said in [
            (self.back, None, None),
            (self.sale, None, None),
            (self.sale, ("Sum", "1.5000"), "not clear"),
            (self.sale, ("Sum", "50000000"), "more than the sale"),
            (self.edit, ("WhatsApp number", "123"), "not a complete number"),
            (self.edit, ("WhatsApp number", "9613123456"), "Karim"),
        ]:
            with self.subTest(address=address, typed=typed):
                self.page.goto(address)
                if typed:
                    self.page.get_by_label(typed[0], exact=True).fill(typed[1])
                    self.page.get_by_role("button", name="Save", exact=True).tap()
                    expect(self.page.locator("main .problem")).to_contain_text(said)
                self.text_at(200)
                self.assertEqual(
                    self.out_of_reach(self.page.locator("main"), PIECES), []
                )

    @override_settings(SAYSOLD_NAME="Establishment Kheireddine and Sons")
    def test_a_wrong_password_and_a_lost_network_are_read_in_large_text(self):
        """On the smallest phone, with the button that comes after the words."""
        self.page.set_viewport_size({"width": 320, "height": 568})
        self.phone.clear_cookies()
        self.page.goto(self.live_server_url + reverse("login"))
        self.page.get_by_label("Your name").fill("Rana")
        self.page.get_by_label("Password").fill("cotton")
        self.page.get_by_role("button", name="Sign in").tap()
        expect(self.page.locator("form .problem")).to_contain_text("is wrong")
        self.text_at(200)
        self.assertEqual(self.out_of_reach(self.page.locator("main"), PIECES), [])
        self.page.goto(self.live_server_url + reverse("offline") + "?sent")
        self.text_at(200)
        self.assertEqual(
            self.out_of_reach(self.page.locator("main"), PIECES + ", p"), []
        )

    def test_the_field_in_use_stays_in_sight_when_the_keyboard_opens(self):
        """On the longest form, on the smallest phone."""
        for name in ["Customer", "Sum", "Paid now", "Packs", "Model"]:
            with self.subTest(field=name):
                self.page.set_viewport_size({"width": 320, "height": 568})
                self.page.goto(self.sale)
                field = self.page.get_by_label(name).first
                field.scroll_into_view_if_needed()
                field.focus()
                self.page.set_viewport_size({"width": 320, "height": 300})
                expect(field).to_be_in_viewport(ratio=1)
