from django.conf import settings
from django.utils import timezone

POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; "
    "manifest-src 'self'; worker-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)


# For an answer that says nothing about it. "no-cache" would let the browser keep the accounts (RFC 9111, 5.2.2.4).
NOT_KEPT = "private, no-store"


def strict_headers(get_response):
    """Nothing from outside may run in the pages, and the browser's own cache keeps no answer of the app.

    The app itself keeps copies of its pages in the phone, for use without network: queue.js writes them in the
    Cache API, which is not that cache, and deletes them when somebody signs out. Only the pages of offline.html stay
    there, written by sw.js: they hold nothing of the accounts.
    """

    def middleware(request):
        response = get_response(request)
        response.headers["Content-Security-Policy"] = POLICY
        response.headers.setdefault("Cache-Control", NOT_KEPT)
        return response

    return middleware


def business(request):
    """For the templates: the name shown at the top, and the clock.

    Not {% now %}: it reads the clock by itself, and a test
    that replaces timezone.now() would pass on one day only.
    """
    return {
        "business": settings.SAYSOLD_NAME,
        "now": timezone.localtime(),
        "today": timezone.localdate(),
    }
