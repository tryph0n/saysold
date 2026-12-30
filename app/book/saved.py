"""What the page after saving says about one entry.

Its address holds the id of the entry and nothing else. Everything comes from the book at the moment when the page opens, so
it is still true after a reload, or an hour later when somebody else has corrected the line.
"""

from uuid import uuid4

from django.urls import reverse
from django.utils.translation import gettext as _

from .ledger import NO_LINE, counting, line_of
from .statement import write_links
from .store import (
    counting_version,
    customer_of,
    load_book,
    returns_of,
    written_after,
    written_until,
)


def accounts_shown(user):
    """The accounts that this person may see on the page, or None: then it says only what was written.

    This is the one place that decides it. What is owed, what a payment has paid and the statement all come from here.
    """
    return load_book()


def describe(entry, user):
    """What book/saved.html needs, from what was written about the line until this entry, and after it."""
    versions = written_until(entry)
    later = written_after(entry)
    if versions[0].kind == "cancel":
        return {"title": _("Removed")}  # in the phone, before it came: no line
    before, after = counting(versions[:-1]), counting(versions)
    shown = before if entry.kind == "cancel" else entry
    first = len(versions) == 1
    context = {
        "title": title_of(entry, versions),
        "entry": shown,
        "kind": "" if first else shown.get_kind_display(),
        "cancelled": entry.kind == "cancel",
        # The title of a new sale that is all paid says it already.
        "paid_now": 0 if first and entry.paid == entry.amount else shown.paid,
        # After any "Undo" on it, the page comes again with the sums of that moment.
        "here": page_of(entry),
        "last": page_of(later[-1]) if later else "",
    }
    if not later:
        context |= {
            "undo": reverse(
                "restore" if entry.kind == "cancel" else "cancel", args=[entry.id]
            ),
            "undo_id": uuid4(),  # two quick taps send the same one: they count once
            "dropped": no_longer_counting(versions[0], after),
        }
        if entry.kind == "cancel" and not context["dropped"]:
            context["counts_again"] = after
    accounts = accounts_shown(user)
    # A line that moved: both customers, the one of what was just written first.
    people = dict.fromkeys(customer_of(v) for v in (shown, after, before) if v)
    context["people"] = [
        person(customer, accounts, shown.kind == "payment") for customer in people
    ]
    if accounts and not later and entry.kind == "payment":
        root, account = versions[0].id, accounts.get(entry.customer_id, NO_LINE)
        if line := line_of(account, root):  # not cancelled since we began
            context["paid_with"] = account.paid_with(root)
            context["in_advance"] = line.unused
            # The whole advance is this payment: said once is enough.
            context["advance_said"] = line.unused == sum(account.advance.values())
    return context


def page_of(entry):
    """The address of the page about this entry."""
    return reverse("saved", args=[entry.id])


def title_of(entry, versions):
    """What was done, in a few words."""
    if entry.kind == "cancel":
        return _("Cancelled")
    if len(versions) > 1:
        # "Undo" of a cancellation writes again exactly what counted before it. Anything else is a correction.
        cancelled = versions[-2].kind == "cancel" and counting(versions[:-2])
        same = cancelled and cancelled.content == entry.content
        return _("Written again") if same else _("Corrected")
    if entry.kind == "sale" and not entry.paid:
        return _("Sale written, on credit")
    if entry.kind == "sale" and entry.paid == entry.amount:
        return _("Sale written, paid")
    return {
        "sale": _("Sale written"),
        "old": _("Old debt written"),
        "payment": _("Payment written"),
    }.get(entry.kind) or entry.get_kind_display()


def no_longer_counting(first, after):
    """The returns that are out of the book although nobody cancelled them: their sale is."""
    if first.kind == "sale" and not after:
        return returns_of(first.id)
    if after and after.sale and not counting_version(after.sale):
        return [after]
    return []


def person(customer, accounts, is_payment):
    """One customer of the page. Only a payment has a statement: it makes the last one in the phone of the customer wrong."""
    if accounts is None:
        return {"customer": customer}
    account = accounts.get(customer.pk) or NO_LINE
    links = write_links(customer, account) if is_payment else []
    return {"customer": customer, "account": account, "links": links}
