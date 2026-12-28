"""What is read from the database to answer a question about the notebook.

ledger.py holds the rules and never queries; the functions here load the entries and ask it.
"""

from .ledger import make_book
from .models import Entry


def load_book():
    """The account of each customer and the last rate typed, calculated from every entry.

    It is long in a large notebook: never call it while a write transaction is open.
    """
    return make_book(list(Entry.objects.all()))
