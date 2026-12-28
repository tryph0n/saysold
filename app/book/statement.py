"""The statement: what a customer owes, written for him. The seller reads it in WhatsApp and sends it himself.

One text to ask for money and to confirm a payment, so it is always the whole account as it is now.
It exists in three writings, and the seller chooses each time. The wording is in locale/ar and locale/ar_Latn.
"""

from datetime import date
from urllib.parse import quote

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone, translation
from django.utils.translation import pgettext

from .amounts import show_amount, show_worth
from .ledger import CURRENCIES, Account, make_book
from .models import Customer, Entry

# The language, its button, and the invisible mark that starts a line without any word, like "3/12: $90": such a line
# goes to the side that the phone of the customer prefers, and in the middle of an Arabic text that is the wrong one.
WRITINGS = [
    ("ar", "عربي", "\u200f"),
    ("ar-latn", "3arabi", "\u200e"),
    ("en", "English", "\u200e"),
]

NO_LINE = Account(
    [], dict.fromkeys(CURRENCIES, 0)
)  # a customer with a number, who has nothing in the book


def apart(text: str) -> str:
    """Invisible marks around a name or a sum: Hadi and $90 keep their own direction inside an Arabic sentence."""
    return f"\u2068{text}\u2069"


def write_statement(customer: Customer, account: Account, mark: str) -> str:
    """The text, in the language of the moment. One sum per line: this is what people check."""
    today = timezone.localdate()
    if account.lines:  # after midnight, the phone that wrote the last line is one day ahead of the server
        today = max(today, account.lines[0].record.day)

    def show_day(day: date) -> str:
        return f"{day.day}/{day.month}" + (
            f"/{day.year}" if day.year != today.year else ""
        )

    def show_sum(amount: int, currency: str) -> str:
        return apart(show_amount(amount, currency))

    text = [
        pgettext("statement", "Hello %(name)s,") % {"name": apart(customer.name)},
        pgettext("statement", "Your account with %(business)s, %(day)s")
        % {"business": apart(settings.SAYSOLD_NAME), "day": show_day(today)},
        "",  # these empty lines: on a phone, the text would be one grey block
    ]
    # The money of the last day, one by one: he knows what he gave each time, not what it makes in all. What he paid with
    # a sale is here only for the part beyond this sale: it has lowered his other debts, or waits for him. The rest has
    # not, and "Received today: $960" above a debt that did not change would look forgotten.
    received = [
        line
        for line in reversed(account.lines)
        if line.record.kind == "payment" or line.beyond
    ]
    last_day = received[-1].record.day if received else None
    for line in received:
        paid = line.record
        if paid.day != last_day:
            continue
        amount, currency = (
            (line.beyond, paid.paid_currency)
            if line.beyond
            else (paid.amount, paid.currency)
        )
        shown = show_amount(amount, currency)
        if line.rate_used:
            shown += f" (= {show_worth(amount, currency, line.rate_used)})"
        sentence = pgettext("statement", "Received on %(day)s: %(sum)s")
        if last_day == today:
            sentence = pgettext("statement", "Received today: %(sum)s")
        text.append(sentence % {"day": show_day(last_day), "sum": apart(shown)})
        if line.beyond:
            text[-1] += " " + pgettext("statement", "(on top of the sale)")

    if account.unpaid:
        if received:
            text.append("")
        text.append(pgettext("statement", "Still to pay:"))
    for line in account.unpaid[:10]:  # the oldest: a longer message is not read
        debt = line.record
        shown = f"{mark}{show_day(debt.day)}: {show_sum(line.left, debt.currency)}"
        if line.left != debt.amount:
            shown += " " + pgettext("statement", "(of %(sum)s)") % {
                "sum": show_sum(debt.amount, debt.currency)
            }
        if (
            debt.kind == "refund"
        ):  # among the sales, he would look for what he bought that day
            shown += " " + pgettext("statement", "(given back to you)")
        text.append(shown)
    if len(account.unpaid) > 10:
        text.append(
            pgettext("statement", "and %(count)s more")
            % {"count": len(account.unpaid) - 10}
        )
    for currency in CURRENCIES:
        if account.owes[currency]:
            text.append(
                pgettext("statement", "Total: %(sum)s")
                % {"sum": show_sum(account.owes[currency], currency)}
            )
    if not account.unpaid:
        text.append(pgettext("statement", "Nothing left to pay."))
    for currency in CURRENCIES:
        if account.advance[currency]:
            # Paid in advance, paid too much, or goods brought back after they were paid: these words are true for all.
            text.append(
                pgettext("statement", "In your favour: %(sum)s")
                % {"sum": show_sum(account.advance[currency], currency)}
            )
    text += ["", pgettext("statement", "Thank you.")]
    return "\n".join(text)


def write_links(customer: Customer, account: Account) -> list[dict]:
    """One WhatsApp link for each writing, with its text ready."""
    links = []
    for language, button, mark in WRITINGS:
        with translation.override(language):
            text = write_statement(customer, account, mark)
        links.append(
            {
                "language": language,
                "button": button,
                "url": f"https://wa.me/{customer.phone}?text={quote(text)}",
            }
        )
    return links


def send_box(customer_id) -> dict:
    """What book/send.html needs, with the sums of this moment."""
    customer = get_object_or_404(Customer, pk=customer_id)
    accounts, _rate = make_book(list(Entry.objects.all()))
    account = accounts.get(customer.pk) or NO_LINE
    return {
        "customer": customer,
        "account": account,
        "links": write_links(customer, account),
    }
