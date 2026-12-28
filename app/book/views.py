import io
from threading import Lock
from uuid import UUID, uuid4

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
from .amounts import show_amount, show_worth
from .export import write_xlsx
from .ledger import CURRENCIES, live_lines
from .models import Customer, Entry
from .names import plain
from .sign_in import SignInForm
from .statement import NO_LINE, send_box, write_links
from .store import customer_of, load_book, usual_currency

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
    accounts, last_rate = load_book()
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
            "owing": sorted(owing, key=lambda row: (row[1].since, row[0].name)),
            "others": [(c, account) for c, account in everyone if not account.unpaid],
            "totals": {
                c: sum(account.owes[c] for account in accounts.values())
                for c in CURRENCIES
            },
            "last_rate": last_rate,
            "wanted": wanted,
            "currency": usual_currency(request.user),
        },
    )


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
    accounts, last_rate = load_book()
    account = accounts.get(pk) or NO_LINE
    return render(
        request,
        "book/customer.html",
        {
            "customer": customer,
            "account": account,
            "last_rate": last_rate,
            "links": write_links(customer, account),
            "currency": usual_currency(request.user),
        },
    )


@login_required
def statement(request, pk):
    """The WhatsApp links of one customer.

    queue.js asks for them when his row opens: with the three texts of a thousand
    customers in it, the first screen would weigh megabytes, and its copy would send old sums.
    """
    return render(request, "book/send.html", send_box(pk))


# Writing in the notebook


def sent_id(request):
    """The id drawn by the phone. Without JavaScript there is none."""
    try:
        return UUID(request.POST.get("id", ""))
    except ValueError:
        return None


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
    last_rate = None
    if request.POST.get(
        "paid"
    ):  # long: before write_once(), and only for the few sales that need it
        last_rate = load_book()[1]
    form = FORMS[kind](
        request.POST or None,
        instance=entry,
        last_rate=last_rate,
        initial={"customer": request.GET.get("customer")},
    )
    if form.is_bound and (entry := write_once(request, form)):
        return say(request, entry)
    accounts, _rate = load_book()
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
    accounts, last_rate = load_book()
    entry = Entry(id=sent_id(request) or uuid4(), author=request.user, kind="payment")
    form = forms.PaymentForm(
        request.POST, instance=entry, accounts=accounts, last_rate=last_rate
    )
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
            "last_rate": last_rate,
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
    accounts, last_rate = load_book()
    account = accounts.get(pk) or NO_LINE
    entry = Entry(
        id=sent_id(request) or uuid4(),
        author=request.user,
        kind=kind,
        customer=customer,
    )
    form = FORMS[kind](
        request.POST or None, instance=entry, account=account, last_rate=last_rate
    )
    if form.is_bound and (written := write_once(request, form)):
        return say(request, written)
    return render(
        request,
        "book/entry.html",
        {
            "form": form,
            "customer": customer,
            "account": account,
            "last_rate": last_rate,
            "kind": entry.get_kind_display(),
        },
        status=422 if form.errors else 200,
    )


@login_required
def correct(request, last):
    """Write a new version of a line. `last` is the last thing written about it when the page was opened."""
    if entry := sent_before(request):
        return say(request, entry, _("Corrected: %(what)s"))
    lines = live_lines(history(last))
    if not lines or was_changed(request, last):
        return done(request)
    line = lines[0]
    accounts, last_rate = load_book()
    entry = line.record.next_version(
        request.user, replaces=last, id=sent_id(request) or uuid4()
    )
    form = forms.CorrectionForm(
        request.POST or None,
        instance=entry,
        accounts=accounts,
        root=line.root,
        last_rate=last_rate,
    )
    if form.is_valid():
        with (
            transaction.atomic()
        ):  # only now, after the long calculation. So look again before writing.
            if was_changed(request, last):
                return done(request)
            return say(request, form.save(), _("Corrected: %(what)s"))
    return render(
        request,
        "book/entry.html",
        {
            "form": form,
            "customer": customer_of(line.record),
            "last_rate": last_rate,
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
        Entry.objects.create(
            id=last, kind="cancel", day=timezone.localdate(), author=request.user
        )
        return done(request)
    lines, entry = live_lines(history(last)), sent_before(request)
    if lines and (entry or not was_changed(request, last)):
        line = lines[0]
        if not entry:
            entry = line.record.next_version(
                request.user,
                replaces=last,
                kind="cancel",
                id=sent_id(request) or uuid4(),
            )
            entry.save()
        messages.success(
            request,
            _("Cancelled: %(what)s") % {"what": named(line.record)},
            extra_tags=buttons(reverse("restore", args=[entry.id]), entry),
        )
        if not line.corrected:  # the sale itself goes away, and its returns with it: see ledger.follow_sales
            for back in live_lines(Entry.objects.filter(sale=line.root)):
                amount = show_amount(back.record.amount, back.record.currency)
                messages.success(
                    request,
                    _("The return of %(amount)s no longer counts.")
                    % {"amount": amount},
                )
    return done(request)


@login_required
@transaction.atomic
def restore(request, last):
    """Undo a cancellation: write again the version that counted before it."""
    if request.method != "POST":
        return redirect("correct", last)
    lines, entry = live_lines(history(last)[:-1]), sent_before(request)
    if not entry and lines and not was_changed(request, last):
        entry = lines[0].record.next_version(
            request.user, replaces=last, id=sent_id(request) or uuid4()
        )
        entry.save()
    return say(request, entry, _("Written again: %(what)s")) if entry else done(request)


def history(last):
    """Everything written about a line, from the first version to `last`."""
    versions = [get_object_or_404(Entry, id=last)]
    while versions[0].replaces:
        versions.insert(0, Entry.objects.get(id=versions[0].replaces))
    return versions


def was_changed(request, last):
    """Two people on the same line: the second one is told, and nothing is written."""
    changed = Entry.objects.filter(replaces=last).exists()
    if changed:
        messages.error(
            request,
            _("Somebody changed this before you. Nothing was saved. Look at it again."),
        )
    return changed


def say(request, entry, sentence=""):
    """Say what was understood, with "Undo" beside it, and go back to the first screen."""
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
    return done(
        request, reverse("old" if entry.kind == "old" and not sentence else "owed")
    )


def buttons(undo, entry):
    """What the yellow line offers, for base.html: the address of "Undo", then the customers who get a new statement.

    Only for a payment: written, corrected or undone, it makes the statement in the phone of the customer wrong.
    When it has moved from one customer to another, both get one: everybody it was ever written for.
    """
    versions = history(entry.id)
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
    if answer == "message":  # it stays on its page, and shows what we say here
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
        "paid": show_amount(entry.paid, entry.paid_currency),
        "worth": show_worth(entry.amount, entry.currency, entry.rate)
        if entry.rate
        else "",
    }


def written(entry):
    """The customer first: this is what a hurried person must check."""
    if entry.kind == "sale" and not entry.paid:
        text = _("Sale written: %(name)s, %(amount)s, on credit")
    elif entry.kind == "sale" and (entry.paid, entry.paid_currency) == (
        entry.amount,
        entry.currency,
    ):
        text = _("Sale written: %(name)s, %(amount)s, paid")
    elif entry.kind == "sale":
        text = _("Sale written: %(name)s, %(amount)s, %(paid)s paid now")
    elif entry.kind == "payment" and entry.rate:
        text = _("Payment written: %(name)s, %(amount)s, worth %(worth)s")
    elif entry.kind == "return" and entry.rate:
        text = _("Goods brought back: %(name)s, %(amount)s, worth %(worth)s")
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
            "background_color": "#d3e5c9",
            "theme_color": "#d3e5c9",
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
