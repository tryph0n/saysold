from django import template

from book import amounts, forms, statement

register = template.Library()
register.filter("day", amounts.show_day)
register.filter("money", amounts.show_amount)
register.filter("plain", amounts.plain_amount)
register.filter("refusals", forms.refusals)
register.filter("sums", amounts.show_sums)
register.inclusion_tag("book/send.html")(statement.send_box)
