"""The sign-in form, and the counts of wrong passwords that make a person wait."""

import time
from hashlib import sha256
from ipaddress import IPv6Network, ip_address
from threading import Lock

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.utils.translation import gettext_lazy as _

# One address for everybody whose own is missing or cannot be read: nobody escapes a count by address.
NO_ADDRESS = "unknown"

WAIT = 15 * 60  # seconds, from the first wrong password of a count
# The threads of the one process read and write the three counts together.
COUNTING = Lock()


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


def key_of(kind, text):
    return f"wrong-{kind}-{sha256(text.encode()).hexdigest()}"


class Attempt:
    """One try of a password. It is counted before the password is checked, and given back when it is right.

    Tries sent at the same time can then not pass a limit together. The lock is not held while the password is checked:
    this is slow on purpose, and the other people would wait for it.

    Each count is kept with its end, so that a try is given back only to the count that it was added to, and not to a
    new one that began in between.
    """

    def __init__(self, name, address):
        self.here = key_of("here", f"{address} {name}")
        self.limits = {
            # A stranger elsewhere does not keep the right person out.
            self.here: 10,
            # Tries on many names. Higher, because a shop or the phones of one operator can share an address.
            key_of("address", address): 50,
            # Tries on one name from many addresses. One address alone stops at 10.
            key_of("name", name): 100,
        }
        self.ends = {}

    def reserve(self):
        """Add the try to the three counts, or to none of them when one is at its limit: the answer is then False."""
        with COUNTING:
            now = time.time()
            counts = {}
            for key, limit in self.limits.items():
                end, count = cache.get(key) or (0, 0)
                if end <= now:
                    end, count = now + WAIT, 0
                if count >= limit:
                    return False
                counts[key] = end, count + 1
            for key, (end, count) in counts.items():
                cache.set(key, (end, count), end - now)
        self.ends = {key: end for key, (end, _count) in counts.items()}
        return True

    def give_back(self):
        """Forget the errors of this name at this address, and take this one try out of the two other counts.

        These two keep their other errors: somebody with an account could else clear them between tries on other names.
        """
        with COUNTING:
            now = time.time()
            for key, reserved in self.ends.items():
                end, count = cache.get(key) or (0, 0)
                if end != reserved:
                    continue
                if count > 1:
                    cache.set(key, (end, count - 1), end - now)
                else:  # no error is left: the next one starts its own quarter of an hour
                    cache.delete(key)
            cache.delete(self.here)


class SignInForm(AuthenticationForm):
    """The name and the password, with a wait of a quarter of an hour after too many wrong ones."""

    error_messages = AuthenticationForm.error_messages | {
        "invalid_login": _("The name or the password is wrong.")
    }

    def clean_username(
        self,
    ):  # the keyboard of a phone likes to start with a capital letter
        typed = self.cleaned_data["username"]
        return (
            get_user_model()
            .objects.filter(username__iexact=typed)
            .values_list("username", flat=True)
            .first()
            or typed
        )

    def clean(self):
        name = self.cleaned_data.get("username")
        # Django accepts an empty password here without a check, because the field has its error already. Taken for a right
        # one, it would clear the errors of the name at this address, and the limit of 10 would never be reached.
        if not (name and self.cleaned_data.get("password")):
            return super().clean()
        attempt = Attempt(name.lower(), address_of(self.request))
        if not attempt.reserve():
            raise forms.ValidationError(
                _("Too many wrong passwords. Try again in 15 minutes."), code="wait"
            )
        # Any error from here leaves the try counted, one of the database too: it may come after the password was read.
        cleaned = super().clean()
        attempt.give_back()
        return cleaned
