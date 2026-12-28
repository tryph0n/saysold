from django.conf import settings
from django.utils import timezone

POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
    "manifest-src 'self'; worker-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)


def strict_headers(get_response):
    """Nothing from outside may run in the pages, and no page stays in the browser's own cache."""

    def middleware(request):
        response = get_response(request)
        response.headers["Content-Security-Policy"] = POLICY
        response.headers.setdefault("Cache-Control", "private, no-cache")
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
