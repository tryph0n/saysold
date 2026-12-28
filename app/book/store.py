"""What is read from the database to answer a question about the notebook.

ledger.py holds the rules and never queries; the functions here load the entries and ask it.
"""

from .ledger import live_lines, make_book
from .models import Entry


def load_book():
    """The account of each customer and the last rate typed, calculated from every entry.

    It is long in a large notebook: never call it while a write transaction is open.
    """
    return make_book(list(Entry.objects.all()))


def customer_of(entry):
    """The customer as the book counts it.

    A return follows the version of its sale that counts. When the sale is cancelled the return counts for nobody,
    so it keeps the customer written on it: a page about it must still open.
    """
    if entry.sale:
        sale = counting_version(entry.sale)
        if sale:
            return sale.customer
    return entry.customer


def counting_version(root):
    """The version of a line that counts, from the id of its first version, or None when none counts."""
    versions = []
    version = Entry.objects.filter(id=root).first()
    while version:
        versions.append(version)
        version = Entry.objects.filter(replaces=version.id).first()
    lines = live_lines(versions)
    return lines[0].record if lines else None


def usual_currency(user):
    """The one of the last sale of this person that still counts: somebody else may sell in the other one.

    A sale belongs to the author of its first version: a colleague who corrects it writes a new version.
    """
    firsts = Entry.objects.filter(
        kind=Entry.Kind.SALE, author=user, replaces=None
    ).order_by("-number")
    for first in firsts:
        if version := counting_version(first.id):
            return version.currency
    return Entry.Currency.USD
