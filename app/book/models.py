from uuid import uuid4

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class Customer(models.Model):
    # Never 1, 2, 3: after a copy of the book is put back, a number could be given to somebody else,
    # and a payment waiting in a phone would go to him.
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(_("name"), max_length=80)
    phone = models.CharField(
        _("phone"), max_length=20, blank=True
    )  # 9613123456, as WhatsApp wants it

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("customer", args=[self.pk])


class Entry(models.Model):
    """One thing written in the notebook. It is never changed and never deleted: see ledger.live_lines."""

    class Kind(models.TextChoices):
        SALE = "sale", _("Sale")
        OLD = "old", _("Old debt")
        PAYMENT = "payment", _("Payment")
        RETURN = "return", _("Goods brought back")
        DISCOUNT = "discount", _("Rest forgotten")
        REFUND = "refund", _("Money given back")
        CANCEL = "cancel", _("Cancellation")

    class Currency(models.TextChoices):
        USD = "USD", "$"
        LBP = "LBP", "LBP"

    # The key is not `id`, because the ledger needs the order of arrival and a UUID has none.
    number = models.BigAutoField(primary_key=True)
    id = models.UUIDField(
        unique=True, default=uuid4
    )  # drawn by the phone, so that sent twice counts once
    kind = models.CharField(max_length=8, choices=Kind)
    # Empty in one case only: a removal that arrived before its entry, see views.cancel.
    customer = models.ForeignKey(
        Customer, models.PROTECT, null=True, verbose_name=_("customer")
    )
    day = models.DateField(_("day"))
    amount = models.PositiveBigIntegerField(
        _("sum"), default=0
    )  # in cents, or in pounds
    currency = models.CharField(
        _("currency"), max_length=3, choices=Currency, default=Currency.USD
    )
    paid = models.PositiveBigIntegerField(_("paid now"), default=0)
    paid_currency = models.CharField(
        max_length=3, choices=Currency, default=Currency.USD
    )
    rate = models.PositiveIntegerField(
        _("rate"), null=True, blank=True
    )  # LBP for 1 USD, only when it was typed
    model = models.CharField(_("model"), max_length=80, blank=True)
    packs = models.PositiveIntegerField(_("packs"), null=True, blank=True)
    pack_price = models.PositiveBigIntegerField(
        _("price of a pack"), null=True, blank=True
    )
    # No foreign keys here, because the ledger only compares these two with `id` and never needs a join.
    # First version of the sale a return comes from.
    sale = models.UUIDField(null=True, blank=True)
    # What a correction or a cancellation comes after. Unique: when two people correct the same version,
    # the second one is refused.
    replaces = models.UUIDField(null=True, blank=True, unique=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.PROTECT,
        null=True,
        verbose_name=_("written by"),
    )
    written_at = models.DateTimeField(_("written at"), auto_now_add=True)

    class Meta:
        ordering = ["number"]
        verbose_name_plural = "entries"

    def __str__(self):
        return f"{self.get_kind_display()}, {self.customer}, {self.day}"

    def next_version(self, author, replaces, **changes):
        """A copy to be written after `replaces`. The version it comes from stays as it is."""
        fields = [
            f.attname
            for f in self._meta.concrete_fields
            if f.name not in ("number", "id", "written_at")
        ]
        values = {name: getattr(self, name) for name in fields}
        return Entry(
            **values | {"author_id": author.pk, "replaces": replaces} | changes
        )
