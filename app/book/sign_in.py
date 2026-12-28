"""The sign-in form, and the count of wrong passwords that makes a name wait."""

from hashlib import sha256
from ipaddress import IPv6Network, ip_address

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils.translation import gettext_lazy as _

# One address for everybody whose own is missing or cannot be read: nobody escapes a count by address.
NO_ADDRESS = "unknown"


def address_of(request):
    """The address of a person, as text: two requests with the same text count as one address.

    Behind the Unix socket of the service, gunicorn gives an empty REMOTE_ADDR. The address is then the last one of
    X-Forwarded-For, the one that Caddy writes. On a direct connection anybody can write this header: it is ignored.
    """
    text = (
        request.META.get("REMOTE_ADDR")
        or request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1]
    )
    try:
        address = ip_address(text.strip())
    except ValueError:
        return NO_ADDRESS
    if address.version == 4:
        return str(address)
    # An IPv4 address written as IPv6 (::ffff:192.0.2.1). All of them are in one block of 64 bits: it would count
    # everybody on IPv4 as one person.
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    # One connection usually has all the addresses of a block of 64 bits.
    return str(IPv6Network((int(address), 64), strict=False))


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
