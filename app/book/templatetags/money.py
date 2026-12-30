from uuid import uuid4

from django import template
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

from book import amounts, forms, statement

register = template.Library()
register.filter("day", amounts.show_day)
register.filter("long_day", amounts.show_long_day)
register.filter("month", amounts.show_month)
register.filter("plain", amounts.plain_amount)
register.filter("amount", amounts.show_amount)
register.filter("apart", statement.apart)
register.filter("refusals", forms.refusals)
register.inclusion_tag("book/send.html")(statement.send_box)


@register.simple_tag(name="once")
def draw_id() -> SafeString:
    """Two quick taps on this form count once, also without the script: see views.sent_id. Not for a page kept in the phone."""
    return format_html('<input type="hidden" name="id" value="{}">', uuid4())


LONG = len("999,999,999")


def _long(amount: int, currency: str) -> str:
    return " long" if len(amounts.plain_amount(amount, currency)) > LONG else ""


@register.filter("less")
def write_less(amount: int, currency: str) -> SafeString:
    """What lowers a debt: a sum with a minus in front, never apart from it."""
    return write_sum(amount, currency, sign="\u2212")


@register.filter("sum")
def write_sum(amount: int, currency: str, sign: str = "") -> SafeString:
    """A sum as a piece of the design, with its currency in small letters (see design/README.md)."""
    unit, space, number = amounts.show_amount(amount, currency).rpartition("\u00a0")
    return format_html(
        '<bdi class="sum{}" dir="ltr">{}{}{}</bdi>',
        _long(amount, currency),
        sign,
        format_html("<small>{}{}</small>", unit, space) if unit else "",
        number,
    )


@register.filter("within")
def write_within(amount: int, currency: str) -> SafeString:
    """A sum inside a sentence: it is never cut, and right-to-left words around it do not move its sign."""
    return format_html(
        '<bdi class="within{}" dir="ltr">{}</bdi>',
        _long(amount, currency),
        amounts.show_amount(amount, currency),
    )


@register.filter("sums")
def write_sums(sums: dict[str, int]) -> SafeString:
    """The sums of both currencies inside a sentence."""
    # Only our own markup and the words of the catalogue.
    return mark_safe(amounts.show_sums(sums, write_within))
