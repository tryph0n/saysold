from contextlib import suppress
from functools import cached_property
from uuid import UUID

from django import forms
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .amounts import (
    LARGEST,
    plain_amount,
    read_amount,
    read_phone,
    show_amount,
    show_day,
    show_worth,
    without_marks,
)
from .ledger import (
    CURRENCIES,
    line_of,
    most_to_bring_back,
    needs_rate,
    places_in_day,
    return_needs_rate,
    without_line,
)
from .models import Customer, Entry
from .names import plain
from .store import customer_of

# Under LBP 100,000, about one dollar, a sum was meant in dollars: nobody sells clothes to a shop for less. Over
# $100,000 it was meant in pounds. A question too many costs one tap, a missing one costs a debt.
LEAST_POUNDS, MOST_CENTS = 100_000, 100_000 * 100

# A phone can stay without network for some days or weeks: a question on such an entry must stay rare.
LONGEST_WAIT = 30


def is_doubtful(amount, currency):
    return 0 < amount < LEAST_POUNDS if currency == "LBP" else amount > MOST_CENTS


def in_the_other(amount, currency):
    """The same digits, read in the other currency: 180 pounds, 180 dollars."""
    return (amount * 100, "USD") if currency == "LBP" else (amount // 100, "LBP")


def goods_back(root, data, sale):
    """A return as the rules of the ledger read it, before it is saved. Its day may be refused: then it is today."""
    return Entry(
        id=root,
        kind=Entry.Kind.RETURN,
        amount=data["amount"],
        currency=data.get("currency"),
        sale=sale,
        day=data.get("day") or timezone.localdate(),
    )


def same_for_goods(account, day, roots, sale=None):
    """The currencies in which no return of that day needs a rate: style.css then hides the field.

    The page cannot know the sum, so take the largest return: it meets the most debts. The place in the day counts too:
    at one place a return takes a debt, at another one a payment of that day has covered it, and the return is still
    there for what a later line gives back. `roots` are the ids to try: the one of a corrected return, or one for each
    place that a new return can have (see places_in_day).
    """
    return [
        c
        for c in CURRENCIES
        if not any(
            return_needs_rate(
                account,
                goods_back(root, {"amount": LARGEST, "currency": c, "day": day}, sale),
            )
            for root in roots
        )
    ]


def tidy(name):
    return " ".join(without_marks(name).split())


def customers_called(name):
    """Who has this name already, however it is written.

    First the one who has it letter for letter: a book may hold
    both Elie and Élie, from before this rule.
    """
    same = [
        customer
        for customer in Customer.objects.all()
        if plain(customer.name) == plain(name)
    ]
    return sorted(same, key=lambda customer: customer.name != name)


def refusals(form):
    """What is wrong in a form, in words: its errors, without the questions. The form to sign in asks none."""
    questions = getattr(form, "questions", [])
    return [
        words
        for errors in form.errors.values()
        for words in errors
        if words not in questions
    ]


class SecondLook:
    """The form comes back with a question instead of being saved.

    The checks that follow go on with what the page will
    show, so that one page says it all.
    """

    @cached_property
    def asked(self):
        """The questions of this page, in their order: the field that each one is about, and its words."""
        return []

    @property
    def questions(self):
        return [question for _field, question in self.asked]

    @property
    def answers(self):
        """What "Yes, save" sends back: the earlier answers, then the questions of this page.

        A page that comes back with a new question keeps the earlier answers, else two questions take turns for
        ever. An answer is the words of its question, so it covers that sum, rate or day and no other.
        """
        return list(dict.fromkeys([*self.data.getlist("sure"), *self.questions]))

    def ask(self, question, field):
        """True when it must be asked. A "yes" holds for the same words only: another sum is another question.

        For Django it is an error of the field, so that nothing is saved. For the person it is not one: question.html
        shows it beside the field, and the field keeps its value for the checks that follow.
        """
        if question in self.data.getlist("sure"):
            return False
        self.asked.append((field, question))
        value = self.cleaned_data[field]
        self.add_error(field, question)
        self.cleaned_data[field] = value
        return True


class CustomerForm(SecondLook, forms.ModelForm):
    phone = forms.CharField(
        required=False
    )  # no length here: what is typed is longer than the number

    class Meta:
        model = Customer
        fields = ["name", "phone"]

    def clean_name(self):
        name = tidy(self.cleaned_data["name"])
        if not plain(name):
            raise forms.ValidationError(_("Type a name."))
        if name != self.instance.name and set(customers_called(name)) - {self.instance}:
            raise forms.ValidationError(_("Another customer already has this name."))
        return name

    def clean_phone(self):
        typed = without_marks(self.cleaned_data["phone"]).strip()
        old = self.instance.phone
        if old and typed in (old, f"+{old}"):
            return old  # the form shows it with a +: this is not a change, and the new rules may read it otherwise
        try:
            return read_phone(typed, settings.SAYSOLD_COUNTRY_CODE)
        except ValueError:
            raise forms.ValidationError(_("This is not a complete number.")) from None

    def clean(self):
        """One wrong digit, and the account of somebody goes to somebody else. But two people may share a phone."""
        data = super().clean()
        phone = data.get("phone")
        if phone and phone != self.instance.phone:
            other = (
                Customer.objects.filter(phone=phone)
                .exclude(pk=self.instance.pk)
                .first()
            )
            if other:
                self.ask(
                    _("%(name)s already has this number. Is it right for both?")
                    % {"name": f"\u2068{other}\u2069"},
                    "phone",
                )
        return data


class EntryForm(SecondLook, forms.ModelForm):
    """What every line has: a sum, its currency, a day. Enough for a discount.

    Sums stay as they were typed until clean(): how to read them depends on the currency.
    """

    sums = {"amount": "currency"}  # each sum, and the field that says its currency
    amount = forms.CharField(required=False)
    day = forms.DateField(
        required=False
    )  # sent by the phone, which knows better than the server what day it is

    class Meta:
        model = Entry
        fields = ["amount", "currency", "day"]

    def __init__(self, *args, account=None, last_rate=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.account, self.last_rate = account, last_rate
        for (
            name,
            currency,
        ) in (
            self.sums.items()
        ):  # when correcting: the sums, as somebody would type them
            amount = self.initial.get(name)
            self.initial[name] = (
                plain_amount(amount, self.initial[currency]) if amount else ""
            )

    def clean_day(self):
        day, today = (
            self.cleaned_data["day"] or timezone.localdate(),
            timezone.localdate(),
        )
        if (
            day.year < 2000 or (day - today).days > 1
        ):  # one day more: the phone may be ahead of the server
            raise forms.ValidationError(_("Check the date: %(day)s.") % {"day": day})
        return day

    def clean(self):
        data = super().clean()
        for name, currency in self.sums.items():
            typed, amount = data.get(name), None if name == "pack_price" else 0
            if typed:
                try:
                    amount = read_amount(typed, data.get(currency))
                except ValueError:
                    advice = _(
                        "“%(typed)s” is not clear. Write it like 1500 or 1,500.50."
                    )
                    if data.get(currency) == "LBP":
                        advice = _(
                            "“%(typed)s” is not clear. In LBP, write it like 1,500,000."
                        )
                    self.add_error(name, advice % {"typed": typed})
            data[name] = amount
        sale = self.named_sale(data)
        if sale and data.get("currency") not in (None, sale.record.currency):
            self.add_error(
                "currency",
                _(
                    "Write the goods brought back in %(currency)s, the currency of their sale."
                )
                % {"currency": sale.record.currency},
            )
        self.question_the_day(data)
        if not data["amount"] and "amount" not in self.errors:
            data["amount"] = self.missing_amount(data)
        if self.instance.kind in (
            Entry.Kind.SALE,
            Entry.Kind.OLD,
            Entry.Kind.PAYMENT,
            Entry.Kind.RETURN,
        ) and self.is_new("amount", data):
            self.question_the_amount(data, sale)
        return data

    def named_sale(self, data):
        """The line of the sale that a return names. None when it names none, or when that sale is cancelled."""
        return None

    def missing_amount(self, data):
        self.add_error("amount", _("The sum is missing."))
        return 0

    def question_the_day(self, data):
        """A day long past: a phone with a wrong clock, or a slip. The words name the day, so a "yes" covers it only.

        An old debt is dated by hand. A correction that keeps its day is not asked again.
        """
        day = data.get("day")  # refused: nothing to ask
        if (
            not day
            or self.instance.kind == Entry.Kind.OLD
            or (timezone.localdate() - day).days <= LONGEST_WAIT
            or not self.is_new("day", data)
        ):
            return
        self.ask(_("The date is %(day)s. Is it right?") % {"day": show_day(day)}, "day")

    def is_new(self, name, data):
        """Only a correction has something old: what was already in the book is not questioned again."""
        return True

    def moved(self, data):
        """Only a correction can give the line to another customer."""
        return False

    def customer_for(self, data):
        """The customer that a return or a refund will have."""
        return self.instance.customer

    def question_the_value(self, data, account):
        """More goods than were taken, or more money than the advance: a slip of a digit, or a wrong customer.

        It comes last in clean(), because the rate decides what a return is worth. `account` is the one of that
        customer, without this line. The words name the customer and the currency, or the day of the sale that is
        named, and the rate that was used: a "yes" holds for these words only.
        """
        amount, currency, rate = data["amount"], data.get("currency"), data.get("rate")
        if (
            not amount
            or not currency  # refused: nobody knows what to compare with
            or ("rate" in self.errors and not rate)  # refused: nor what it is worth
            or not (
                self.is_new("amount", data)
                or self.is_new("rate", data)
                or self.moved(data)
            )
        ):
            return
        words = {
            "typed": show_amount(amount, currency),
            "name": f"\u2068{self.customer_for(data)}\u2069",
            "currency": currency,
        }
        if self.instance.kind == Entry.Kind.REFUND:
            limit = account.advance[currency]
            question = _(
                "Money given back: %(typed)s is more than the advance of %(name)s in %(currency)s (%(limit)s). Right?"
            )
        else:
            sale = data.get("sale") or self.instance.sale
            most = most_to_bring_back(account, currency, sale, rate)
            if not most:
                return
            limit = most[0]  # in `currency`: a sale in the other one is refused
            question = _(
                "Goods brought back: %(typed)s is more than %(name)s took in %(currency)s (%(limit)s). Right?"
            )
            if rate:
                words["rate"] = plain_amount(rate, "LBP")
                question = _(
                    "Goods brought back: %(typed)s is more than %(name)s took in all (%(limit)s at %(rate)s). Right?"
                )
            if sale:
                words["day"] = show_day(line_of(account, sale).record.day)
                question = _(
                    "Goods brought back: %(typed)s is more than can still come back from the sale of %(day)s (%(limit)s). Right?"
                )
        if amount > limit:
            words["limit"] = show_amount(max(limit, 0), currency)
            self.ask(question % words, "amount")

    def tick(self, data, name, amount, currency):
        """Show this sum in the other currency: "Yes, save" saves what the screen shows."""
        field = self.sums[name]
        self.data = self.data.copy()
        self.data[field] = data[field] = currency
        data[name] = amount

    def question_the_amount(self, data, sale):
        """180 while LBP is ticked, 25,000,000 while $ is: the other one was probably meant.

        Goods of a `sale` can only be in its currency, so no other sum is proposed. In dollars nothing is asked here:
        question_the_value compares them with the sale.
        """
        amount, currency = data["amount"], data.get("currency")
        if not currency or not is_doubtful(amount, currency):
            return
        if sale:
            if currency == "LBP":
                self.ask(
                    _("Goods brought back: %(typed)s is worth almost nothing. Right?")
                    % {"typed": show_amount(amount, currency)},
                    "amount",
                )
            return
        other = in_the_other(amount, currency)
        question = _("%(typed)s is a lot of money. Is it %(other)s?")
        if currency == "LBP":
            question = _("%(typed)s is worth almost nothing. Is it %(other)s?")
        if self.ask(
            question
            % {"typed": show_amount(amount, currency), "other": show_amount(*other)},
            "amount",
        ):
            self.tick(data, "amount", *other)


class RateMixin:
    """The rate counts only when the money and the debt are not in the same currency."""

    def check_rate(self, data, needed):
        typed, data["rate"] = data.get("rate"), None
        if not needed:
            return
        try:
            rate = data["rate"] = read_amount(typed or "", "LBP")
        except ValueError:
            self.add_error("rate", _("How many LBP for $1 today? Type it like 89,500."))
            return
        if not self.is_new("rate", data):
            return
        amount, currency = data["amount"], data.get("currency")
        if self.last_rate and abs(rate - self.last_rate) * 10 > self.last_rate:
            self.ask(
                _("$1 = %(rate)s? The last time it was %(last)s.")
                % {
                    "rate": show_amount(rate, "LBP"),
                    "last": show_amount(self.last_rate, "LBP"),
                },
                "rate",
            )
        elif (
            not self.last_rate and amount
        ):  # nothing to compare it with: show what it makes of the sum
            self.ask(
                _("%(amount)s at %(rate)s is worth %(worth)s. Right?")
                % {
                    "amount": show_amount(amount, currency),
                    "rate": plain_amount(rate, "LBP"),
                    "worth": show_worth(amount, currency, rate),
                },
                "rate",
            )


class DetailsForm(RateMixin, EntryForm):
    """A sale, with what was paid at once and what was sold."""

    sums = {"amount": "currency", "paid": "currency", "pack_price": "currency"}
    paid = forms.CharField(required=False)
    pack_price = forms.CharField(required=False)
    rate = forms.CharField(required=False)

    class Meta(EntryForm.Meta):
        fields = [
            "amount",
            "currency",
            "day",
            "paid",
            "rate",
            "model",
            "packs",
            "pack_price",
        ]
        error_messages = {
            "packs": {"invalid": _("Write the packs with digits only, like 1000.")}
        }

    def clean_packs(self):
        typed = self.data.get("packs", "").strip()
        if typed and not typed.isdecimal():  # Django reads "1.000" as 1
            raise forms.ValidationError(self.fields["packs"].error_messages["invalid"])
        return self.cleaned_data["packs"]

    def missing_amount(self, data):
        if data.get("packs") and data["pack_price"]:
            total = data["packs"] * data["pack_price"]
            if (
                total > LARGEST
            ):  # refused as a typed sum is: "Yes, save" does not pass it
                self.add_error(
                    "amount",
                    _("The packs and their price give too large a sum. Check them."),
                )
                return 0
            return total
        return super().missing_amount(data)

    def clean_paid(self):
        """The digits of the part paid, which are read in the currency of the sale.

        A page from before this rule sends a currency of its own for them. Another one than the currency of the sale is
        refused, and not converted: only the two people know which sum they agreed on. It is compared here, before a
        question on the total can change the currency of the sale.
        """
        typed, sent = self.cleaned_data["paid"], self.data.get("paid_currency")
        currency = self.cleaned_data.get("currency")
        if not typed or not sent or not currency or sent == currency:
            return typed
        meant = f"{sent} {typed}"
        if sent in CURRENCIES:
            with suppress(ValueError):  # not clear: as it was typed
                meant = show_amount(read_amount(typed, sent), sent)
        raise forms.ValidationError(
            _(
                "The part paid now was typed as %(typed)s. Write it in %(currency)s, the currency of this sale."
            )
            % {"typed": meant, "currency": currency}
        )

    def question_the_amount(self, data, sale):
        """Not beside a refused part paid: it must be typed again, in the currency that this question would change."""
        if "paid" not in self.errors:
            super().question_the_amount(data, sale)

    def tick(self, data, name, amount, currency):
        """The part paid moves with the total: it has no currency of its own."""
        if data.get("paid"):
            data["paid"] = in_the_other(data["paid"], data["currency"])[0]
        super().tick(data, name, amount, currency)

    def question_the_paid(self, data):
        """A part paid now that is worth almost nothing, or that is more than the sale."""
        paid, total, currency = data["paid"], data["amount"], data.get("currency")
        if not paid or not currency:
            return
        if currency == "LBP" and is_doubtful(paid, currency):
            question = _("Paid now: %(typed)s is worth almost nothing. Right?")
        elif not total and is_doubtful(paid, currency):
            # The total is refused: there is nothing to compare with.
            question = _("Paid now: %(typed)s is a lot of money. Right?")
        elif 0 < total < paid:
            question = _("Paid now: %(typed)s is more than the sale. Right?")
        else:
            return
        self.ask(question % {"typed": show_amount(paid, currency)}, "paid")

    def save(self):
        if self.instance.kind == Entry.Kind.SALE:
            self.instance.paid_currency = self.instance.currency
        return super().save()


class NewCustomerMixin(forms.Form):
    """The customer is chosen in the list, or the name is typed and the customer is new."""

    customer = forms.ModelChoiceField(
        Customer.objects.all(),
        required=False,
        error_messages={
            "invalid_choice": _(
                "This customer is not in the book any more. Choose again, or type the name."
            )
        },
    )
    name = forms.CharField(required=False, max_length=80)

    def clean(self):
        data = super().clean()
        name = tidy(data.get("name", ""))
        if not data.get("customer") and not self.errors.get("customer"):
            if plain(
                name
            ):  # two phones may write to the same new customer: the second one joins the first
                data["customer"] = next(iter(customers_called(name)), None) or Customer(
                    name=name
                )
            else:
                self.add_error("customer", _("Choose a customer, or type a name."))
        return data

    def save(self):
        self.instance.customer = self.cleaned_data["customer"]
        self.instance.customer.save()  # may be new
        return super().save()


class SaleForm(NewCustomerMixin, DetailsForm):
    pay = forms.ChoiceField(
        choices=[("credit", ""), ("all", "")], required=False
    )  # the button that was tapped

    def clean_paid(self):
        """The button "Paid" counts, whatever was typed before in "Paid now"."""
        return "" if self.data.get("pay") == "all" else super().clean_paid()

    def clean(self):
        data = super().clean()
        if data.get("pay") == "all":
            data["paid"] = data["amount"]
        else:
            self.question_the_paid(data)
        self.check_rate(data, needed=False)  # an older page may send one
        return data


class OldDebtForm(NewCustomerMixin, EntryForm):
    day = forms.DateField(
        error_messages={"required": _("Since when? Choose the date.")}
    )


class PaymentForm(RateMixin, NewCustomerMixin, EntryForm):
    """The customer may be a new name: somebody who bought without network an hour ago, and pays a part now."""

    rate = forms.CharField(required=False)

    class Meta(EntryForm.Meta):
        fields = ["amount", "currency", "day", "rate"]

    def __init__(self, *args, accounts, **kwargs):
        super().__init__(*args, **kwargs)
        self.accounts = accounts

    def clean(self):
        data = super().clean()
        customer = data.get("customer")
        account = self.accounts.get(customer.pk) if customer else None
        self.check_rate(
            data, needed=account and needs_rate(account, data.get("currency"))
        )
        return data


class SaleSelect(forms.Select):
    """Each sale says its currency: queue.js ticks it for the goods that come back."""

    currencies = {}

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        if value in self.currencies:
            option["attrs"]["data-currency"] = self.currencies[value]
        return option


class ReturnForm(RateMixin, EntryForm):
    sale = forms.TypedChoiceField(
        coerce=UUID,
        required=False,
        empty_value=None,
        label=_("From which sale?"),
        widget=SaleSelect,
    )
    rate = forms.CharField(required=False)

    class Meta(EntryForm.Meta):
        fields = ["amount", "currency", "day", "sale", "rate"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sales = [line for line in self.account.lines if line.record.kind == "sale"]
        self.fields["sale"].choices = [("", _("I do not know"))] + [
            (
                line.root,
                f"{show_amount(line.record.amount, line.record.currency)}, {show_day(line.record.day)} {line.record.model}",
            )
            for line in sales
        ]
        self.fields["sale"].widget.currencies = {
            line.root: line.record.currency for line in sales
        }

    @cached_property
    def same(self):
        """The currencies in which this return needs no rate."""
        data = self.cleaned_data if self.is_bound else {}
        day = data.get("day") or timezone.localdate()
        return same_for_goods(self.account, day, places_in_day(self.account, day))

    def named_sale(self, data):
        return line_of(self.account, data["sale"]) if data.get("sale") else None

    def clean(self):
        data = super().clean()
        back = goods_back(self.instance.id, data, data.get("sale"))
        self.check_rate(
            data,
            needed=data.get("currency") and return_needs_rate(self.account, back),
        )
        self.question_the_value(data, self.account)
        return data


class RefundForm(EntryForm):
    """Money given back, from the advance of the customer."""

    def clean(self):
        data = super().clean()
        self.question_the_value(data, self.account)
        return data


class CorrectionForm(DetailsForm):
    """Any line, once written. Each kind keeps only its own fields."""

    kept = {
        "sale": [
            "customer",
            "paid",
            "rate",
            "model",
            "packs",
            "pack_price",
        ],
        "old": ["customer"],
        "payment": ["customer", "rate"],
        "return": ["customer", "rate"],
    }

    class Meta(DetailsForm.Meta):
        fields = [*DetailsForm.Meta.fields, "customer"]

    def __init__(self, *args, accounts, root, **kwargs):
        super().__init__(*args, **kwargs)
        self.accounts, self.root = accounts, root  # the id of its first version
        self.was = self.initial | {
            "amount": self.instance.amount,
            "paid": self.instance.paid,
            "paid_currency": self.instance.paid_currency,
        }
        if self.instance.paid:  # an older sale may hold it in another currency: its digits stay as they were typed
            self.initial["paid"] = plain_amount(
                self.instance.paid, self.instance.paid_currency
            )
        for name in set(self.kept["sale"]) - set(self.kept.get(self.instance.kind, [])):
            del self.fields[name]
        if self.instance.sale:
            del self.fields["customer"]  # a return follows its sale
        elif self.instance.kind == "return":
            # for style.css: the debts of another customer are not on the page, so the rate then shows
            self.fields["customer"].widget.attrs["data-debts"] = ""
        self.sums = {
            name: currency
            for name, currency in self.sums.items()
            if name in self.fields
        }

    def clean_day(self):
        return super().clean_day() if self.data.get("day") else self.was["day"]

    def is_new(self, name, data):
        return any(
            data.get(field) != self.was[field]
            for field in (name, self.sums.get(name, name))
        )

    def moved(self, data):
        customer = data.get("customer")
        return bool(customer) and customer.pk != self.instance.customer_id

    def customer_for(self, data):
        """The customer that the line will have: a return follows its sale."""
        return data.get("customer") or customer_of(self.instance)

    def named_sale(self, data):
        account = self.instance.sale and self.accounts.get(self.customer_for(data).pk)
        return line_of(account, self.instance.sale) if account else None

    def account_for(self, data):
        """The one of that customer, without this line: it does not count against itself."""
        return without_line(
            self.accounts, self.customer_for(data).pk, self.instance.replaces
        )

    @property
    def same(self):
        """The currencies in which this line needs no rate: style.css then hides the field."""
        if self.was["rate"]:
            return []
        if self.instance.kind != "return":
            return [self.was["currency"]]
        account = self.account_for(self.cleaned_data if self.is_bound else {})
        return same_for_goods(account, self.was["day"], [self.root], self.instance.sale)

    def clean(self):
        data, was = super().clean(), self.was
        account = None  # only for the lines that are compared with it: it is long
        if self.instance.kind in ("return", "refund"):
            account = self.account_for(data)
        if self.instance.kind == "sale":
            self.question_the_correction(data)
        if "rate" in self.fields:
            needed = data.get("currency") != was["currency"]
            if self.instance.kind == "return":
                back = goods_back(self.root, data, self.instance.sale)
                needed = data.get("currency") and return_needs_rate(account, back)
            self.check_rate(data, needed=needed or was["rate"])
        if account:
            self.question_the_value(data, account)
        return data

    def question_the_returns(self):
        """The goods of this sale that came back do not follow it to another currency: each return is an entry of its own."""
        currency = self.was["currency"]
        back = sum(
            line.record.amount
            for line in self.accounts[self.instance.customer_id].lines
            if line.record.sale == self.root and line.record.currency == currency
        )
        if back:
            self.ask(
                _(
                    "Goods of this sale came back for %(sum)s. They stay in %(currency)s until you correct them too. Right?"
                )
                % {"sum": show_amount(back, currency), "currency": currency},
                "amount",
            )

    def question_the_correction(self, data):
        """What a new total, or a new currency, says about the part paid of a sale, and about its returns.

        The digits of the part paid are never read in another currency in silence. These questions come after the one
        that proposes another currency for the total, and not beside it: one "Yes, save" would answer both.
        """
        currency = data.get("currency")
        if not currency or any(field == "amount" for field, _question in self.asked):
            return
        if currency != self.was["currency"]:
            self.question_the_returns()
        total, paid = (data["amount"], currency), (data["paid"], currency)
        old_total = (self.was["amount"], self.was["currency"])
        old_paid = (self.was["paid"], self.was["paid_currency"])
        if data["paid"] and paid == in_the_other(*old_paid):
            self.ask(
                _("The part paid was %(old)s. Is it now %(new)s?")
                % {"old": show_amount(*old_paid), "new": show_amount(*paid)},
                "paid",
            )
        elif paid == old_paid == old_total != total:
            self.ask(
                _("The total has changed. Was %(paid)s really paid?")
                % {"paid": show_amount(*paid)},
                "paid",
            )
        elif (total, paid) != (old_total, old_paid):
            self.question_the_paid(data)
