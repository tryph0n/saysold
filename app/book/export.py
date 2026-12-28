"""The whole notebook in one Excel file: a sheet of customers, a sheet of entries."""

from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter

from .ledger import CURRENCIES, make_book
from .models import Customer, Entry

# Formats that every spreadsheet knows, and shows as its own country does: 1,500.50 or 1 500,50.
MONEY = {"USD": "#,##0.00", "LBP": "#,##0"}
DAY, MOMENT = "mm-dd-yy", "m/d/yy h:mm"
# The columns of each sheet, and how many letters wide they are.
CUSTOMERS = {
    "id": 38,
    "name": 30,
    "phone": 18,
    "owes USD": 14,
    "owes LBP": 18,
    "since": 12,
    "advance USD": 14,
    "advance LBP": 18,
}
ENTRIES = {
    "number": 9,
    "day": 12,
    "customer id": 38,
    "customer": 30,
    "kind": 20,
    "counts": 8,
    "sum": 18,
    "currency": 10,
    "paid now": 18,
    "paid currency": 14,
    "LBP for 1 USD": 14,
    "model": 20,
    "packs": 8,
    "price of a pack": 16,
    "written by": 14,
    "written at (UTC)": 18,
    "id": 38,
    "comes after": 38,
    "return of": 38,
}


def write_xlsx(file):
    entries = list(
        Entry.objects.filter(customer__isnull=False).select_related(
            "customer", "author"
        )
    )
    accounts, _rate = make_book(entries)
    customers = Customer.objects.in_bulk()
    # What counts, and for whom: a return follows its sale to another customer, or out of the notebook.
    counting = {
        line.record.id: customers[pk]
        for pk, account in accounts.items()
        for line in account.lines
    }

    def sums(amounts):
        return [(amounts[currency], currency) for currency in CURRENCIES]

    def customer_row(customer):
        account, nothing = accounts.get(customer.pk), dict.fromkeys(CURRENCIES, 0)
        return [
            customer.pk,
            customer.name,
            f"+{customer.phone}" if customer.phone else None,
            *sums(account.owes if account else nothing),
            account.since if account else None,
            *sums(account.advance if account else nothing),
        ]

    def entry_row(entry):
        customer = counting.get(entry.id, entry.customer)
        return [
            entry.number,
            entry.day,
            customer.pk,
            customer.name,
            entry.get_kind_display(),
            "yes" if entry.id in counting else "no",
            (entry.amount, entry.currency),
            entry.currency,
            (entry.paid, entry.paid_currency),
            entry.paid_currency,
            entry.rate,
            entry.model,
            entry.packs,
            entry.pack_price and (entry.pack_price, entry.currency),
            entry.author and entry.author.username,
            entry.written_at,
            entry.id,
            entry.replaces,
            entry.sale,
        ]

    book = Workbook(
        write_only=True
    )  # row by row: a large book does not fill the memory of the server
    add_sheet(book, "Customers", CUSTOMERS, map(customer_row, customers.values()))
    add_sheet(book, "Entries", ENTRIES, map(entry_row, entries))
    book.save(file)


def add_sheet(book, title, columns, rows):
    sheet = book.create_sheet(title)
    sheet.freeze_panes = "A2"  # the names of the columns stay in sight
    for position, width in enumerate(columns.values(), start=1):
        sheet.column_dimensions[get_column_letter(position)].width = width
    sheet.append(list(columns))
    for row in rows:
        sheet.append([to_cell(sheet, value) for value in row])


def to_cell(sheet, value):
    """A sum comes with its currency. Numbers and dates stay what they are, so that a total counts them."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    cell = WriteOnlyCell(sheet)
    if isinstance(value, tuple):
        amount, currency = value
        cell.value, cell.number_format = (
            amount / 100 if currency == "USD" else amount,
            MONEY[currency],
        )
    elif isinstance(value, datetime):  # before date: a datetime is a date too
        cell.value, cell.number_format = value.replace(tzinfo=None), MOMENT
    elif isinstance(value, date):
        cell.value, cell.number_format = value, DAY
    else:
        text = ILLEGAL_CHARACTERS_RE.sub("", str(value)).translate(
            {0xFFFE: None, 0xFFFF: None}
        )
        cell.value = (
            text or None
        )  # one letter that is not allowed, and Excel refuses the whole file
        cell.data_type = "s"  # a text, always: a name like =1+1 would be a formula
    return cell
