from django import template
from django.utils.html import format_html
from django.utils.safestring import SafeString

from book import amounts, forms, statement

register = template.Library()
register.filter("day", amounts.show_day)
register.filter("month", amounts.show_month)
register.filter("money", amounts.show_amount)
register.filter("plain", amounts.plain_amount)
register.filter("refusals", forms.refusals)
register.filter("sums", amounts.show_sums)
register.inclusion_tag("book/send.html")(statement.send_box)

LONG = len("999,999,999")


@register.filter("sum")
def write_sum(amount: int, currency: str) -> SafeString:
    """A sum as a piece of the design, with its currency in small letters (see design/README.md)."""
    unit, space, number = amounts.show_amount(amount, currency).rpartition("\u00a0")
    return format_html(
        '<bdi class="sum{}" dir="ltr">{}{}</bdi>',
        " long" if len(number) > LONG else "",
        format_html("<small>{}{}</small>", unit, space) if unit else "",
        number,
    )
