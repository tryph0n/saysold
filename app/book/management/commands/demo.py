from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from book.models import Customer, Entry

# Invented, and without a number: any number could be the one of a stranger, who would get the statement.
# Days ago, kind, sum in cents or in pounds, currency, and the rest of the line.
NOTEBOOK = {
    "Hadi": [(103, "old", 75000, "USD", {}), (20, "payment", 24000, "USD", {})],
    "Rana, old market": [
        (54, "sale", 58000, "USD", {"model": "2041", "packs": 10, "pack_price": 5800}),
        (31, "payment", 26850000, "LBP", {"rate": 89500}),
    ],
    "كريم": [
        (36, "sale", 8400000, "LBP", {}),
        (12, "sale", 42000, "USD", {"model": "1187", "packs": 5}),
    ],
    "Samir": [
        (25, "sale", 18000, "USD", {"paid": 5000}),
        (3, "return", 6000, "USD", {}),
    ],
    "Maya Boutique": [
        (9, "sale", 96000, "USD", {"paid": 96000, "model": "Linen shirt"})
    ],
    "Ziad": [(15, "sale", 8000, "USD", {}), (2, "payment", 10000, "USD", {})],
}


class Command(BaseCommand):
    help = "Fills an empty notebook with invented customers, to try it."

    @transaction.atomic
    def handle(self, **options):
        if Entry.objects.exists() or Customer.objects.exists():
            raise CommandError("This notebook is not empty. Nothing was written.")
        lines = []
        for name, entries in NOTEBOOK.items():
            customer = Customer.objects.create(name=name)
            for days_ago, kind, amount, currency, more in entries:
                day = timezone.localdate() - timedelta(days=days_ago)
                lines.append(
                    Entry(
                        customer=customer,
                        kind=kind,
                        amount=amount,
                        currency=currency,
                        day=day,
                        **more,
                    )
                )
        for line in sorted(lines, key=lambda line: line.day):
            line.save()
        self.stdout.write(f"{len(NOTEBOOK)} invented customers.")
