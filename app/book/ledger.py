"""The rules of the notebook: who owes what, and since when.

Pure functions: no query, no clock. They read entries that are already loaded and change none of them.
Money is a whole number in the smallest unit: cents for USD, pounds for LBP.
A rate is the number of LBP for 1 USD.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property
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
    rate: int | None = None
    left: int = 0  # still to pay, when it is a debt
    rate_used: int | None = (
        None  # the rate at which this money has paid a debt in the other currency
    )
    beyond: int = 0  # paid with a sale, more than this sale: it goes to the other debts, like a payment

    @property
    def is_debt(self) -> bool:
        return self.record.kind in DEBTS


@dataclass
class Sum:
    """Money still to be paid, or still to be used."""

    left: int
    currency: str
    rate: int | None
    rate_used: int | None = None


@dataclass
class Account:
    """One customer: his lines, the newest first, and the money he paid in advance."""

    lines: list[Line]
    advance: dict[str, int]

    @cached_property
    def unpaid(self) -> list[Line]:
        """The oldest first."""
        return [line for line in reversed(self.lines) if line.left]

    @cached_property
    def owes(self) -> dict[str, int]:
        return {
            c: sum(line.left for line in self.unpaid if line.record.currency == c)
            for c in CURRENCIES
        }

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


def convert(amount: int, source: str, target: str, rate: int) -> int:
    """Change a sum into the other currency, rounded to the nearest unit."""
    if source == target:
        return amount
    if target == "LBP":
        return (amount * rate + 50) // 100
    return (amount * 100 + rate // 2) // rate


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


def places_in_day(account: Account, day: date) -> list[UUID]:
    """An id for each place that a new line can have among those of its day: before them all, and just after each one.

    The id of a line is drawn when it is saved, so the page before that cannot know its place: see turn.
    """
    after = (line.root.int + 1 for line in account.lines if line.record.day == day)
    # Nothing comes after the largest id: that place is then the first one again.
    return [UUID(int=0), *(UUID(int=number % 2**128) for number in after)]


def cover(debt: Sum, money: Sum) -> None:
    """Use money on a debt, as far as it goes."""
    rate = money.rate or debt.rate
    if (
        not debt.left
        or not money.left
        or (debt.currency != money.currency and not rate)
    ):
        return
    if debt.currency != money.currency:
        money.rate_used = rate
    worth = convert(money.left, money.currency, debt.currency, rate)
    if worth <= debt.left:
        debt.left -= worth
        money.left = 0
    else:
        money.left -= min(
            money.left, convert(debt.left, debt.currency, money.currency, rate)
        )
        debt.left = 0


def same_currency_first(sums: Iterable[Sum], currency: str) -> list[Sum]:
    return sorted(sums, key=lambda one: one.currency != currency)


def take_rates(lines: list[Line]) -> None:
    """Write its rate on each line: its own, or else the last one typed before it, whoever it was typed for."""
    rate = None
    for line in sorted(lines, key=turn):
        rate = line.rate = line.record.rate or rate


def settle(lines: list[Line]) -> dict[str, int]:
    """Write on each debt of one customer what is left to pay, and return his advance.

    Money covers its own sale first, then the oldest debt whatever its currency, then waits as an
    advance for the next debt. A discount never makes an advance. "Settle the rest" and "Give his
    advance back" are said in one currency: they go to that one first.
    """
    debts, received, purse = {}, {}, []
    for line in sorted(lines, key=turn):
        record = line.record
        if line.is_debt:
            debts[line.root] = Sum(record.amount, record.currency, line.rate)
            money = received[line.root] = Sum(
                record.paid, record.paid_currency, line.rate
            )
            cover(debts[line.root], money)
            line.beyond, money.rate_used = (
                money.left,
                None,
            )  # from here on, only what it does for the other debts
            for earlier in (
                same_currency_first(purse, record.currency)
                if record.kind == "refund"
                else purse
            ):
                cover(debts[line.root], earlier)
        else:
            money = received[line.root] = Sum(record.amount, record.currency, line.rate)
            if record.sale in debts:
                cover(debts[record.sale], money)
        for debt in (
            same_currency_first(debts.values(), record.currency)
            if record.kind == "discount"
            else debts.values()
        ):
            cover(debt, money)
        if record.kind != "discount":
            purse.append(money)
    for line in lines:
        line.left = debts[line.root].left if line.root in debts else 0
        line.rate_used = (
            received[line.root].rate_used if line.root in received else None
        )
    return {
        c: sum(money.left for money in purse if money.currency == c) for c in CURRENCIES
    }


def needs_rate(account: Account, currency: str) -> bool:
    """Is a debt in the other currency still open? Only a rate can say what money in `currency` is worth there."""
    return any(left and other != currency for other, left in account.owes.items())


def return_needs_rate(account: Account, back: Entry) -> bool:
    """Does only a rate say what a return is worth? `back` is not in the account: see without_line.

    The rate has two uses:
    - To compare the return with what was taken: the sale that it names, also when it is paid, or else the open debts.
    - To settle. Goods are worth more than what is left on their sale, for example, and the rest goes to an older
      debt in the other currency. `settle` says so itself, because it alone knows the order: a debt that is closed
      today may be open on the day of the return. Without a rate of its own, the return would take the last one typed
      before it, and its worth would change with what is typed for somebody else.

    A return whose sale is cancelled needs none: it does not count.
    """
    if back.sale:
        sale = line_of(account, back.sale)
        if not sale:
            return False
        if sale.record.currency != back.currency:
            return True
    elif needs_rate(account, back.currency):
        return True
    # Any rate does: the question is if it is used, not what it gives.
    line = Line(back, back.id, back.id, False, back.customer_id, rate=1)
    settle([*(replace(other) for other in account.lines), line])
    return line.rate_used is not None


def worth_of_return(line: Line, currency: str, rate: int | None = None) -> int:
    """What a return is worth in `currency`, at its own rate, or at `rate` when it has none.

    Nothing when both are missing: nobody knows what it is worth.
    """
    record = line.record
    if record.currency == currency:
        return record.amount
    rate = record.rate or rate
    return convert(record.amount, record.currency, currency, rate) if rate else 0


def most_to_bring_back(
    account: Account, currency: str, sale: UUID | None = None, rate: int | None = None
) -> tuple[int, str] | None:
    """The most that a return in `currency` at `rate` can be worth, and the currency of this limit.

    With a sale named: the value of that sale less its other returns, in the currency of the sale. Two returns at
    two rates then add up to the sale, and the last one gets no false question. Each return in the other currency
    counts at its own rate, and not at all without one: `rate` says nothing about the day it came back.

    With no sale named: all the sales and old debts of the customer less all the returns, in `currency`. Those in
    the other currency count at `rate`, and not at all without it. A return that has its own rate keeps it.

    What is left to pay does not matter, because goods that were already paid may come back.

    A return that is corrected must not be in the account: see without_line. One that needs a rate must have it: see
    return_needs_rate.

    Returns:
        None when there is nothing to compare with: its sale is cancelled.
    """
    if sale:
        line = line_of(account, sale)
        if not line:
            return None
        took, currency = line.record.amount, line.record.currency
    else:
        took = sum(
            convert(line.record.amount, line.record.currency, currency, rate)
            for line in account.lines
            if line.record.kind in (Entry.Kind.SALE, Entry.Kind.OLD)
            and (rate or line.record.currency == currency)
        )
    back = sum(
        worth_of_return(line, currency, None if sale else rate)
        for line in account.lines
        if line.record.kind == Entry.Kind.RETURN
        and (not sale or line.record.sale == sale)
    )
    return took - back, currency


def line_of(account: Account, root: UUID) -> Line | None:
    """The line of an account that has this first version, or None when it does not count there."""
    return next((line for line in account.lines if line.root == root), None)


def without_line(
    accounts: dict[UUID, Account], customer: UUID, last: UUID | None
) -> Account:
    """The account of a customer as the book gives it when one line was never written: the one that is corrected.

    `last` is the last thing written about that line. It may be in the account of somebody else, and it still
    counts: a later line of any customer may have taken its rate from it. So the rates are read again in the whole
    book, and only this account is settled again. All of it is done on copies, because the book must stay as it is.
    """
    lines = follow_sales(
        [
            replace(line)
            for account in accounts.values()
            for line in account.lines
            if line.last != last
        ]
    )
    take_rates(lines)
    own = [line for line in lines if line.customer == customer]
    return Account(own, settle(own))


def make_book(records: list[Entry]) -> tuple[dict[UUID, Account], int | None]:
    """The account of each customer, the most recently used first, and the last rate typed."""
    lines = follow_sales(sorted(live_lines(records), key=lambda line: line.record.day))
    take_rates(lines)
    last_rate = next(
        (line.record.rate for line in reversed(lines) if line.record.rate), None
    )

    by_customer = {}
    for line in lines:
        by_customer.setdefault(line.customer, []).append(line)
    accounts = {
        customer: Account(own[::-1], settle(own))
        for customer, own in by_customer.items()
    }
    used = {record.customer_id: position for position, record in enumerate(records)}
    recent = sorted(accounts, key=lambda customer: used.get(customer, -1), reverse=True)
    return {customer: accounts[customer] for customer in recent}, last_rate
