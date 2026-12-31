"""The rules of the notebook: who owes what, and since when.

Pure functions: no query, no clock. They read entries that are already loaded and change none of them.
Money is a whole number in the smallest unit: cents for USD, pounds for LBP.
Each currency is settled apart: a sum is never changed into the other one, because only the customer and the seller
know what it is worth.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cached_property
from typing import NamedTuple
from uuid import UUID

from .models import Entry

CURRENCIES = ("USD", "LBP")
# These raise what the customer owes. Everything else lowers it: payment, return, discount.
# Money given back is a debt too: his advance pays it, and he owes what is left of it.
DEBTS = ("sale", "old", "refund")


@dataclass
class Line:
    """One line of the notebook, as it stands now."""

    record: Entry  # the version that counts
    root: UUID  # id of the first version
    last: UUID  # id of the last thing written about it: a correction must come after exactly that
    corrected: bool
    customer: UUID
    left: int = 0  # still to pay, when it is a debt
    beyond: int = 0  # paid with a sale, more than this sale: it goes to the other debts, like a payment
    unused: int = 0  # of the money that it brings: it waits as an advance
    # What lowered it, when it is a debt, in the order of use. Not compared: a sale can be in its own list.
    paid_by: list["Share"] = field(default_factory=list, repr=False, compare=False)

    @property
    def is_debt(self) -> bool:
        return self.record.kind in DEBTS

    @property
    def money(self) -> int:
        """What it brings to pay debts: the part paid at once of a sale, or all of a payment, return or discount."""
        return self.record.paid if self.is_debt else self.record.amount


class Share(NamedTuple):
    """The part of the money of one line that went to one place: a debt, the advance, or nothing."""

    source: Line  # the debt itself, for what was paid at once
    amount: int

    @property
    def is_part(self) -> bool:
        """Did the rest of this money go elsewhere? The rest of a discount goes nowhere: it is dropped."""
        return self.source.record.kind != "discount" and self.amount < self.source.money


@dataclass
class Account:
    """One customer: his lines, the newest first, and the money he paid in advance."""

    lines: list[Line]
    advance: dict[str, int]

    @cached_property
    def unpaid(self) -> list[Line]:
        """The oldest first."""
        return [line for line in reversed(self.lines) if line.left]

    @property
    def debts(self) -> list[Line]:
        """What the customer still has to pay, the oldest first, then what is paid, the newest first."""
        paid = [line for line in self.lines if line.is_debt and not line.left]
        return self.unpaid + paid

    @property
    def waiting(self) -> dict[str, list[Share]]:
        """Where the advance comes from, the oldest first."""
        return self.by_currency(
            Share(line, line.unused) for line in reversed(self.lines) if line.unused
        )

    @property
    def idle(self) -> dict[str, list[Share]]:
        """What lowers no debt and does not wait: a discount written when nothing was owed. The oldest first."""
        used = {share.source.root for line in self.lines for share in line.paid_by}
        return self.by_currency(
            Share(line, line.money)
            for line in reversed(self.lines)
            if not (line.is_debt or line.unused or line.root in used)
        )

    def paid_with(self, root: UUID) -> list[tuple[Line, int]]:
        """The debts that the money of one line lowered, each with its part, the oldest first."""
        return [
            (debt, share.amount)
            for debt in reversed(self.lines)
            for share in debt.paid_by
            if share.source.root == root
        ]

    @staticmethod
    def by_currency(shares: Iterable[Share]) -> dict[str, list[Share]]:
        """Only the currencies that have one."""
        sorted_out = {}
        for share in shares:
            sorted_out.setdefault(share.source.record.currency, []).append(share)
        return {c: sorted_out[c] for c in CURRENCIES if c in sorted_out}

    @cached_property
    def owes(self) -> dict[str, int]:
        return {
            c: sum(line.left for line in self.unpaid if line.record.currency == c)
            for c in CURRENCIES
        }

    @property
    def owes_only(self) -> str:
        """The currency in which something is owed, when it is the only one. Else empty."""
        owed = [currency for currency, left in self.owes.items() if left]
        return owed[0] if len(owed) == 1 else ""

    @property
    def since(self) -> date | None:
        return self.unpaid[0].record.day if self.unpaid else None

    @property
    def stamp(self) -> str:
        """The sums in one word. The phone compares it: is this statement the one of the sums on its screen?"""
        return "/".join(
            str(sums[currency])
            for sums in (self.owes, self.advance)
            for currency in CURRENCIES
        )


# A customer who has nothing in the book. Shared, so never changed.
NO_LINE = Account([], dict.fromkeys(CURRENCIES, 0))


def live_lines(records: Iterable[Entry]) -> list[Line]:
    """Find the version that counts for each line. `records` come in the order they were written.

    Nothing is ever erased. A correction adds a version, a cancellation goes back one version.
    When no version is left, the line does not count any more.
    """
    roots, last, versions = {}, {}, {}
    for record in records:
        root = roots[record.id] = roots.get(record.replaces, record.id)
        last[root] = record.id
        stack = versions.setdefault(root, [])
        if record.kind != "cancel":
            stack.append(record)
        elif stack:
            stack.pop()
    return [
        Line(
            stack[-1],
            root,
            last[root],
            corrected=len(stack) > 1,
            customer=stack[-1].customer_id,
        )
        for root, stack in versions.items()
        if stack
    ]


def counting(versions: list[Entry]) -> Entry | None:
    """The version of one line that counts, from everything written about it, or None when none does."""
    lines = live_lines(versions)
    return lines[0].record if lines else None


def follow_sales(lines: list[Line]) -> list[Line]:
    """A return follows its sale: to another customer, or out of the notebook.

    store.customer_of gives the same customer for one entry without calculating the book: change both together.
    """
    by_root = {line.root: line for line in lines}
    for line in lines:
        if line.record.sale in by_root:
            line.customer = by_root[line.record.sale].customer
    return [
        line for line in lines if not line.record.sale or line.record.sale in by_root
    ]


def turn(line: Line) -> tuple:
    """The order for counting. The order of arrival is not in it: two phones may send in any order."""
    record = line.record
    # Money given back comes first: an advance goes back to the customer before it pays a sale of the same day.
    rank = {"refund": 0, "discount": 3}.get(record.kind, 1 if line.is_debt else 2)
    return record.day, rank, line.root


def pay(debts: list[Line], source: Line) -> None:
    """Use the money that a line still has on these debts, in their order."""
    for debt in debts:
        if used := min(debt.left, source.unused):
            debt.left -= used
            source.unused -= used
            debt.paid_by.append(Share(source, used))


def settle(lines: list[Line]) -> dict[str, int]:
    """Write on each line of one customer what is left to pay, what paid it and what it did not use. Return his advance.

    Money covers its own sale first, then the oldest debt in its currency, then waits as an advance for the next one
    in this currency. A discount never makes an advance: what is more than the debts is dropped.
    """
    # Both the oldest first: the debts with something left, and the lines whose money waits as an advance.
    unpaid = {currency: [] for currency in CURRENCIES}
    waiting = {currency: [] for currency in CURRENCIES}
    for line in sorted(lines, key=turn):
        record = line.record
        currency = record.currency
        # A new list each time: the copy of a line shares the one of the book.
        line.unused, line.paid_by = line.money, []
        own = record.sale
        if line.is_debt:
            line.left, own = record.amount, line.root
            unpaid[currency].append(line)
        # Nothing is found here when that sale is in the other currency: the money is then like any other.
        pay([debt for debt in unpaid[currency] if debt.root == own], line)
        if line.is_debt:
            line.beyond = line.unused
            for source in waiting[currency]:
                pay([line], source)
        pay(unpaid[currency], line)
        if record.kind == "discount":
            line.unused = 0
        waiting[currency].append(line)
        unpaid[currency] = [debt for debt in unpaid[currency] if debt.left]
        waiting[currency] = [source for source in waiting[currency] if source.unused]
    return {
        currency: sum(source.unused for source in sources)
        for currency, sources in waiting.items()
    }


def most_to_bring_back(
    account: Account, currency: str, sale: UUID | None = None
) -> int | None:
    """The most that a return can be worth: what was taken in its currency, less what already came back in it.

    With a sale named: only this sale and its returns. What is left to pay does not matter, because goods that were
    already paid may come back. A return that is corrected must not be in the account: see without_line.

    Returns:
        None when there is nothing to compare with: its sale is cancelled.
    """
    if sale and not line_of(account, sale):
        return None
    most = 0
    for line in account.lines:
        record = line.record
        if record.currency != currency:
            continue
        if record.kind in (Entry.Kind.SALE, Entry.Kind.OLD):
            if sale in (None, line.root):
                most += record.amount
        elif record.kind == Entry.Kind.RETURN and sale in (None, record.sale):
            most -= record.amount
    return most


def line_of(account: Account, root: UUID) -> Line | None:
    """The line of an account that has this first version, or None when it does not count there."""
    return next((line for line in account.lines if line.root == root), None)


def without_line(account: Account, last: UUID | None) -> Account:
    """An account as the book gives it when one line was never written: the one that is corrected.

    `last` is the last thing written about that line. When the line is in the account of somebody else, nothing
    changes here. All of it is done on copies, because the book must stay as it is.
    """
    lines = follow_sales([replace(line) for line in account.lines if line.last != last])
    return Account(lines, settle(lines))


def pays_beside_a_debt(account: Account, payment: Entry) -> bool:
    """Does this payment make the advance larger, while something is still owed in the other currency?

    What is owed today does not say it alone: a payment dated before a discount can take the place of this discount. So
    the account, which must not hold the payment, is settled again with it, on copies: the book must stay as it is.
    """
    paid = Line(payment, payment.id, payment.id, False, payment.customer_id)
    advance = settle([*(replace(line) for line in account.lines), paid])
    return advance[payment.currency] > account.advance[payment.currency] and any(
        left for currency, left in account.owes.items() if currency != payment.currency
    )


def make_book(records: list[Entry]) -> dict[UUID, Account]:
    """The account of each customer, the most recently used first."""
    lines = follow_sales(sorted(live_lines(records), key=lambda line: line.record.day))
    by_customer = {}
    for line in lines:
        by_customer.setdefault(line.customer, []).append(line)
    accounts = {
        customer: Account(own[::-1], settle(own))
        for customer, own in by_customer.items()
    }
    used = {record.customer_id: position for position, record in enumerate(records)}
    recent = sorted(accounts, key=lambda customer: used.get(customer, -1), reverse=True)
    return {customer: accounts[customer] for customer in recent}
