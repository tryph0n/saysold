import io
from itertools import groupby
from threading import Lock
from uuid import UUID, uuid4, uuid5

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from . import forms
from .amounts import show_amount
from .export import write_xlsx
from .ledger import CURRENCIES, NO_LINE, live_lines
from .models import Customer, Entry
from .names import plain
from .saved import describe, page_of
from .sign_in import SignInForm
from .statement import send_box, write_links
from .store import (
    customer_of,
    load_book,
    returns_of,
    usual_currency,
    written_after,
    written_until,
)

FORMS = {
    "sale": forms.SaleForm,
    "old": forms.OldDebtForm,
    "return": forms.ReturnForm,
    "discount": forms.EntryForm,
    "refund": forms.RefundForm,
}
CANCEL = {
    "sale": gettext_lazy("Cancel this sale"),
    "old": gettext_lazy("Cancel this old debt"),
    "payment": gettext_lazy("Cancel this payment"),
    "return": gettext_lazy("Cancel this return"),
    "discount": gettext_lazy("Cancel this: the rest is owed again"),
    "refund": gettext_lazy("Cancel this: no money was given back"),
}


class SignIn(LoginView):
    template_name = "book/login.html"
    form_class = SignInForm


# What people see


@login_required
def owed(request):
    """The first screen. It holds every customer and one payment form: that works without network."""
    accounts = load_book()
    everyone = customers_with(accounts)
    wanted = request.GET.get(
        "q", ""
    ).strip()  # without JavaScript, the search comes here. The same as in queue.js
    if wanted:
        everyone = [
            (c, account)
            for c, account in everyone
            if all(plain(word) in plain(c.name) for word in wanted.split())
        ]
    owing = [(c, account) for c, account in everyone if account.unpaid]
    return render(
        request,
        "book/owed.html",
        {
            "months": by_month(owing),
            "others": [(c, account) for c, account in everyone if not account.unpaid],
            "totals": {
                c: sum(account.owes[c] for account in accounts.values())
                for c in CURRENCIES
            },
            "wanted": wanted,
            "currency": usual_currency(request.user),
        },
    )


def by_month(owing):
    """The customers who owe, under the month of their oldest debt: the oldest month first, then the oldest day.

    A day that is ahead of the server (a phone just after midnight) counts as this month.
    """
    today = timezone.localdate()
    rows = sorted(owing, key=lambda row: (row[1].since, row[0].name))
    return [
        {
            "first": first,
            "ago": (today.year - first.year) * 12 + today.month - first.month,
            "rows": list(group),
        }
        for first, group in groupby(
            rows, key=lambda row: min(row[1].since, today).replace(day=1)
        )
    ]


def customers_with(accounts):
    """Every customer and his account, the most recently used first.

    Without a line and without a number, he is a name typed by mistake: his only line was cancelled.
    """
    customers = Customer.objects.in_bulk()
    known = [(customers[pk], account) for pk, account in accounts.items()]
    return known + [
        (c, NO_LINE) for pk, c in customers.items() if pk not in accounts and c.phone
    ]


@login_required
def customer(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    accounts = load_book()
    account = accounts.get(pk) or NO_LINE
    return render(
        request,
        "book/customer.html",
        {
            "customer": customer,
            "account": account,
            "links": write_links(customer, account),
            "currency": usual_currency(request.user),
            "today": timezone.localdate(),
        },
    )


@login_required
def statement(request, pk):
    """The WhatsApp links of one customer.

    queue.js asks for them when his row opens: with the three texts of a thousand
    customers in it, the first screen would weigh megabytes, and its copy would send old sums.
    """
    return render(request, "book/send.html", send_box(pk))


@login_required
def saved(request, entry_id):
    """The page after saving. Not found: the entry is not in the book, or not yet, because it is still in a phone."""
    entry = Entry.objects.filter(id=entry_id).first()
    page = describe(entry, request.user) if entry else {}
    return render(request, "book/saved.html", page, status=200 if entry else 404)


@login_required
def in_phone(request):
    """The same page for what is still in a phone, with no entry in it: the phone keeps one copy, and fills it itself."""
    return render(request, "book/in_phone.html")


# Writing in the notebook


def sent_id(request):
    """The id of what is sent, drawn by the phone. Without JavaScript, only a form with {% once %} has one.

    There, as in queue.js, the same thing sent twice has one id, and another sum on the same page has another one: it is
    refused in words, and not taken for the first.
    """
    try:
        drawn = UUID(request.POST.get("id", ""))
    except ValueError:
        return None
    return drawn if by_script(request) else uuid5(drawn, request.POST.urlencode())


def sent_before(request):
    """The entry with this id: the phone sends it again when it missed our answer. It must count once."""
    entry = Entry.objects.filter(id=sent_id(request)).first()
    if entry:
        list(
            messages.get_messages(request)
        )  # read, so gone: what the lost answer had to say would be said twice
    return entry


@transaction.atomic
def write_once(request, form):
    """Save the form, or find what was already saved. None when the form is refused.

    The others wait during this: the long calculations are done before or after.
    """
    return sent_before(request) or (form.save() if form.is_valid() else None)


@login_required
def write_first(request, kind):
    """A sale or an old debt: the customer is chosen on the page, or is new."""
    entry = Entry(
        id=sent_id(request) or uuid4(),
        author=request.user,
        kind=kind,
        currency=Entry.Currency.USD if request.POST else usual_currency(request.user),
    )
    form = FORMS[kind](
        request.POST or None,
        instance=entry,
        initial={"customer": request.GET.get("customer")},
    )
    if form.is_bound and (entry := write_once(request, form)):
        return say(request, entry)
    accounts = load_book()
    customers = customers_with(accounts)
    chosen = next(
        (c for c, _ in customers if str(c.pk) == str(form["customer"].value())), None
    )
    context = {"form": form, "kind": kind, "customers": customers, "chosen": chosen}
    return render(
        request, "book/sell.html", context, status=422 if form.errors else 200
    )


@login_required
def pay(request):
    """A payment, from the first screen or from the page of a customer."""
    if request.method != "POST":  # the session had ended, and signing in leads here
        return redirect("owed")
    entry = Entry(id=sent_id(request) or uuid4(), author=request.user, kind="payment")
    accounts = load_book()
    form = forms.PaymentForm(request.POST, instance=entry, accounts=accounts)
    if written := write_once(request, form):
        return say(request, written)
    customer = form.cleaned_data.get("customer") or Customer(
        name=form.data.get("name", "")
    )
    return render(
        request,
        "book/entry.html",
        {
            "form": form,
            "customer": customer,
            "account": accounts.get(customer.pk),
            "kind": entry.get_kind_display(),
        },
        status=422,
    )


@login_required
def write(request, pk, kind):
    """A return, a discount or money given back, for a customer we know."""
    customer = get_object_or_404(Customer, pk=pk)
    if kind not in ("return", "discount", "refund"):
        raise Http404
    accounts = load_book()
    account = accounts.get(pk) or NO_LINE
    entry = Entry(
        id=sent_id(request) or uuid4(),
        author=request.user,
        kind=kind,
        customer=customer,
    )
    form = FORMS[kind](request.POST or None, instance=entry, account=account)
    # A button of settle.html, tapped before queue.js could ask "are you sure?": queue.js always sends "answer". This is
    # money, so nothing is saved yet: the form is shown with the sum, and its "Save" has no "tapped".
    unasked = "tapped" in request.POST and "answer" not in request.POST
    if form.is_bound and not unasked and (written := write_once(request, form)):
        return say(request, written)
    return render(
        request,
        "book/entry.html",
        {
            "form": form,
            "customer": customer,
            "kind": entry.get_kind_display(),
            "asks": kind if kind != "return" else None,
        },
        status=422 if form.errors else 200,
    )


@login_required
def correct(request, last):
    """Write a new version of a line. `last` is the last thing written about it when the page was opened."""
    if entry := sent_before(request):
        return say(request, entry, _("Corrected: %(what)s"))
    lines = live_lines(history(last))
    if not lines or was_changed(last):
        return refuse(request, last, lines)
    line = lines[0]
    accounts = load_book()
    entry = line.record.next_version(
        request.user, replaces=last, id=sent_id(request) or uuid4()
    )
    form = forms.CorrectionForm(
        request.POST or None,
        instance=entry,
        accounts=accounts,
        root=line.root,
    )
    if form.is_valid():
        with (
            transaction.atomic()
        ):  # only now, after the long calculation. So look again before writing.
            written = sent_before(request)  # a second tap, while the first one was read
            if not written and was_changed(last):
                return refuse(request, last, lines)
            return say(request, written or form.save(), _("Corrected: %(what)s"))
    return render(
        request,
        "book/entry.html",
        {
            "form": form,
            "customer": customer_of(line.record),
            "line": line,
            "kind": line.record.get_kind_display(),
            "cancel": CANCEL[line.record.kind],
        },
        status=422 if form.errors else 200,
    )


@login_required
@transaction.atomic
def cancel(request, last):
    """Go back one version. This is also what "Undo" does, and "Remove" on an entry that waits in a phone."""
    if (
        request.method != "POST"
    ):  # the session had ended, and signing in leads here: show the line and its button
        return redirect("correct", last)
    if not Entry.objects.filter(id=last).exists():
        # Removed in the phone before it came here. It may still be on its way: with its id taken, it will not count.
        entry = Entry.objects.create(
            id=last, kind="cancel", day=timezone.localdate(), author=request.user
        )
        return done(request) if wants_words(request) else show_saved(request, entry)
    lines, entry = live_lines(history(last)), sent_before(request)
    if lines and (entry or not was_changed(last)):
        line = lines[0]
        if not entry:
            entry = line.record.next_version(
                request.user,
                replaces=last,
                kind="cancel",
                id=sent_id(request) or uuid4(),
            )
            entry.save()
        if not wants_words(request):
            return show_saved(request, entry)
        messages.success(
            request,
            _("Cancelled: %(what)s") % {"what": named(line.record)},
            extra_tags=buttons(reverse("restore", args=[entry.id]), entry),
        )
        if not line.corrected:  # the sale itself goes away, and its returns with it: see ledger.follow_sales
            for back in returns_of(line.root):
                amount = show_amount(back.amount, back.currency)
                messages.success(
                    request,
                    _("The return of %(amount)s no longer counts.")
                    % {"amount": amount},
                )
        return done(request)
    return refuse(request, last, lines)


@login_required
@transaction.atomic
def restore(request, last):
    """Undo a cancellation: write again the version that counted before it."""
    if request.method != "POST":
        return redirect("correct", last)
    get_object_or_404(Entry, id=last, kind="cancel")
    lines, entry = live_lines(history(last)[:-1]), sent_before(request)
    if not entry and lines and not was_changed(last):
        entry = lines[0].record.next_version(
            request.user, replaces=last, id=sent_id(request) or uuid4()
        )
        entry.save()
    if entry:
        return say(request, entry, _("Written again: %(what)s"))
    return refuse(request, last, lines)


def history(last):
    """Everything written about a line, from the first version to `last`."""
    return written_until(get_object_or_404(Entry, id=last))


def was_changed(last):
    """Has somebody written something about this line since it was opened?"""
    return Entry.objects.filter(replaces=last).exists()


def refuse(request, last, lines):
    """Two people on the same line: the second one is told, and nothing is written.

    `lines` is empty when nothing counted any more at `last`.
    """
    if wants_words(request) or request.method != "POST":
        if lines:
            messages.error(
                request,
                _(
                    "Somebody changed this before you. Nothing was saved. Look at it again."
                ),
            )
        return done(request)
    entry = Entry.objects.get(id=last)
    later = written_after(entry)
    if not later:  # it is cancelled already, and its page says so
        return show_saved(request, entry)
    page = {"title": _("Nothing was saved"), "last": page_of(later[-1])}
    # Nothing was written, so this page has no address. In the phone it takes the one of the last change: a reload shows it.
    page |= as_answer(request, later[-1])
    return TemplateResponse(request, "book/saved.html", page, status=409)


class LatePage(TemplateResponse):
    """A page whose context is a function, called after the view and so after its transaction: see done()."""

    def resolve_context(self, context):
        return context()


def by_script(request):
    """Does queue.js send this form? It proves what it does with "data-done". Without it, an address answers."""
    return wants_words(request) or wants_page(request)


def wants_words(request):
    """The answer is a message for the bar at the bottom, also for a script from before a correction had its page."""
    return request.POST.get("answer") in ("message", "done")


def wants_page(request):
    """The answer is the page of the entry itself: a second request for it could fail after the book has changed."""
    return request.POST.get("answer") == "page"


def show_saved(request, entry):
    """Go to the page of the entry. To queue.js, give it at once."""
    if not wants_page(request):
        return redirect("saved", entry.id)
    return LatePage(
        request,
        "book/saved.html",
        lambda: describe(entry, request.user) | as_answer(request, entry),
    )


def as_answer(request, entry):
    """What puts a page in the place of the form that queue.js has sent: the id of the form, and the address of the page."""
    if not wants_page(request):
        return {}
    return {"done": sent_id(request), "address": page_of(entry)}


def say(request, entry, sentence=""):
    """Go to the page of the entry. To queue.js, say what was understood, with "Undo" beside it.

    Old debts are copied in a series: a new one leads to the next empty form, which says it.
    """
    in_series = entry.kind == "old" and not sentence
    if wants_page(request) or not (in_series or wants_words(request)):
        return show_saved(request, entry)
    nth = request.POST.get(
        "nth", ""
    )  # several entries leave a phone together, and only the last message stays in sight
    if entry.kind == "cancel":
        pass  # it was removed before it came: there is nothing to say
    elif nth.isdecimal() and int(nth) > 1:
        messages.success(
            request,
            ngettext("%(count)s written", "%(count)s written", int(nth))
            % {"count": int(nth)},
        )
    else:
        text = sentence % {"what": named(entry)} if sentence else written(entry)
        messages.success(
            request, text, extra_tags=buttons(reverse("cancel", args=[entry.id]), entry)
        )
    return done(request, reverse("old" if in_series else "owed"))


def buttons(undo, entry):
    """What the yellow line offers, for base.html: the address of "Undo", then the customers who get a new statement.

    Only for a payment: written, corrected or undone, it makes the statement in the phone of the customer wrong.
    When it has moved from one customer to another, both get one: everybody it was ever written for.
    """
    versions = written_until(entry)
    customers = [
        str(version.customer_id)
        for version in reversed(versions)
        if versions[0].kind == "payment"
    ]
    return " ".join([undo, *dict.fromkeys(customers)])


def done(request, url="/"):
    """To queue.js, an empty page that names the id it has sent: an entry leaves the phone on that proof only.

    TemplateResponse and not render(): the page is made after the transaction, because the statement in it is long to
    calculate and the other phones would wait.
    """
    answer = request.POST.get("answer")  # sent by queue.js only
    if answer == "message":  # it stays on its page, and shows this
        return TemplateResponse(request, "book/base.html", {"done": sent_id(request)})
    if answer == "done":  # it goes to another page, which will show what we say
        return TemplateResponse(
            request, "book/base.html", {"done": sent_id(request), "messages": []}
        )
    return redirect(
        f"{url}?done"
    )  # an address of which the phone has no copy: the new page is shown


def in_words(entry):
    """In the messages, isolates keep a name in Arabic and a sum from mixing."""
    return {
        "name": f"\u2068{customer_of(entry)}\u2069",
        "amount": show_amount(entry.amount, entry.currency),
        "paid": show_amount(entry.paid, entry.currency),
    }


def written(entry):
    """The customer first: this is what a hurried person must check."""
    if entry.kind == "sale" and not entry.paid:
        text = _("Sale written: %(name)s, %(amount)s, on credit")
    elif entry.kind == "sale" and entry.paid == entry.amount:
        text = _("Sale written: %(name)s, %(amount)s, paid")
    elif entry.kind == "sale":
        text = _("Sale written: %(name)s, %(amount)s, %(paid)s paid now")
    else:
        text = {
            "old": _("Old debt written: %(name)s, %(amount)s"),
            "payment": _("Payment written: %(name)s, %(amount)s"),
            "return": _("Goods brought back: %(name)s, %(amount)s"),
            "discount": _("Rest forgotten: %(name)s, %(amount)s"),
            "refund": _("Money given back: %(name)s, %(amount)s"),
        }[entry.kind]
    return text % in_words(entry)


def named(entry):
    """The same entry inside another sentence. Cancelled: sale of $180, Karim."""
    return {
        "sale": _("sale of %(amount)s, %(name)s"),
        "old": _("old debt of %(amount)s, %(name)s"),
        "payment": _("payment of %(amount)s, %(name)s"),
        "return": _("return of goods for %(amount)s, %(name)s"),
        "discount": _("rest of %(amount)s forgotten, %(name)s"),
        "refund": _("%(amount)s given back, %(name)s"),
    }[entry.kind] % in_words(entry)


@login_required
def edit(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    form = forms.CustomerForm(request.POST or None, instance=customer)
    if form.is_valid():
        form.save()
        return done(request, customer.get_absolute_url())
    return render(
        request,
        "book/edit.html",
        {"form": form, "customer": customer},
        status=422 if form.errors else 200,
    )


# Around the notebook


EXPORTING = (
    Lock()
)  # a large notebook is long to write: four impatient taps would stop everybody else


@login_required
def export(request):
    if not EXPORTING.acquire(blocking=False):
        return render(request, "book/offline.html", {"case": "busy"}, status=429)
    try:
        file = io.BytesIO()
        write_xlsx(file)
    finally:
        EXPORTING.release()
    file.seek(0)
    name = (
        slugify(settings.SAYSOLD_NAME) or "saysold"
    )  # nothing is left of a name in Arabic
    return FileResponse(
        file,
        as_attachment=True,
        filename=f"{name}-{timezone.localdate()}.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def health(request):
    Customer.objects.exists()
    return HttpResponse("ok", content_type="text/plain")


def offline(request):
    """Kept in the phone by the service worker, one for each case, also after somebody has signed out.

    Without a user: no sum on it, and nothing to renew. Without messages: they name a customer and a sum, and wait for
    the next page that is shown.
    """
    return render(
        request,
        "book/offline.html",
        {"case": next(iter(request.GET), ""), "user": None, "messages": []},
    )


def service_worker(request):
    """At the root of the site, because a service worker only sees what is under its own address."""
    return render(request, "book/sw.js", content_type="text/javascript")


def manifest(request):
    """What the phone needs to put the notebook on its home screen."""
    return JsonResponse(
        {
            "name": settings.SAYSOLD_NAME,
            "short_name": settings.SAYSOLD_NAME,
            "start_url": "/",
            "display": "standalone",
            "background_color": "#8fd0ff",
            "theme_color": "#8fd0ff",
            "icons": [
                {
                    "src": static("book/icon.svg"),
                    "sizes": "any",
                    "type": "image/svg+xml",
                },
                {
                    "src": static("book/icon-512.png"),
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "any maskable",
                },
            ],
        },
        content_type="application/manifest+json",
    )
