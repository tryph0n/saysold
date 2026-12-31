"""What is read from the database to answer a question about the notebook.

ledger.py holds the rules and never queries; the functions here load the entries and ask it.
"""

from .ledger import counting, live_lines, make_book
from .models import Entry


def load_book():
    """The account of each customer, calculated from every entry.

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
    first = Entry.objects.filter(id=root).first()
    return counting([first, *written_after(first)]) if first else None


def written_until(entry):
    """Everything written about the line of an entry, from its first version to this entry."""
    versions = [entry]
    while versions[0].replaces:
        versions.insert(0, Entry.objects.get(id=versions[0].replaces))
    return versions


def written_after(entry):
    """What was written later about the line of an entry, the last one at the end."""
    versions = []
    while entry := Entry.objects.filter(replaces=entry.id).first():
        versions.append(entry)
    return versions


def returns_of(sale):
    """The returns of a sale, from the id of its first version, as if this sale counted."""
    return [line.record for line in live_lines(Entry.objects.filter(sale=sale))]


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
