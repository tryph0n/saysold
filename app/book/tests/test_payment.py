"""The payment, which opens over the list."""

from .test_offline import Phone, expect


class PaymentTest(Phone):
    def setUp(self):
        super().setUp()
        self.debt("Karim", 51000)
        self.open_a_new_copy()
        self.opened = self.page.locator(".rows [name=account][open]")
        self.sum = self.opened.get_by_label("Payment")

    def test_the_name_of_the_field_says_the_currency(self):
        self.summary("Karim").tap()
        for currency, name in [("LBP", "Payment LBP"), ("$", "Payment $")]:
            self.opened.locator("label", has_text=currency).tap()
            expect(self.sum).to_have_accessible_name(name)
