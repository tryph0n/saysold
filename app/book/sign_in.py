"""The sign-in form, and the count of wrong passwords that makes a name wait."""

from hashlib import sha256

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils.translation import gettext_lazy as _


class SignInForm(AuthenticationForm):
    """Ten wrong passwords for a name, and this name waits a quarter of an hour."""

    error_messages = AuthenticationForm.error_messages | {
        "invalid_login": _("The name or the password is wrong.")
    }

    def clean_username(
        self,
    ):  # the keyboard of a phone likes to start with a capital letter
        typed = self.cleaned_data["username"]
        return (
            User.objects.filter(username__iexact=typed)
            .values_list("username", flat=True)
            .first()
            or typed
        )

    def clean(self):
        name = self.cleaned_data.get("username", "").lower()
        key = "wrong-" + sha256(name.encode()).hexdigest()
        cache.add(key, 0, timeout=15 * 60)
        if cache.get(key, 0) >= 10:
            raise forms.ValidationError(
                _("Too many wrong passwords. Try again in 15 minutes.")
            )
        try:
            return super().clean()
        except forms.ValidationError:
            cache.incr(key)
            raise
