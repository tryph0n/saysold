"""One site per business, always the same code: what changes comes from the environment (SAYSOLD_...)."""

import os
import sys
from pathlib import Path

import phonenumbers

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("SAYSOLD_DEBUG", "0") == "1"


def required(name, in_debug):
    value = os.environ.get(name) or (in_debug if DEBUG else None)
    if not value:
        sys.exit(
            f"saysold cannot start: {name} is missing. On your own computer, set SAYSOLD_DEBUG=1 instead."
        )
    return value


SECRET_KEY = required("SAYSOLD_SECRET_KEY", in_debug="only for development")
HOST = required("SAYSOLD_HOST", in_debug="localhost")
DATA_DIR = Path(os.environ.get("SAYSOLD_DATA_DIR", BASE_DIR))
SAYSOLD_NAME = os.environ.get("SAYSOLD_NAME", "saysold")
SAYSOLD_COUNTRY_CODE = os.environ.get("SAYSOLD_COUNTRY_CODE", "961")
# A local number is read in the country of this calling code. Without a country, each one would be refused.
if not (
    SAYSOLD_COUNTRY_CODE.isascii()
    and SAYSOLD_COUNTRY_CODE.isdecimal()
    and phonenumbers.region_code_for_country_code(int(SAYSOLD_COUNTRY_CODE))
    not in (phonenumbers.UNKNOWN_REGION, "001")  # "001": a code of no country, like 800
):
    sys.exit(
        f"saysold cannot start: SAYSOLD_COUNTRY_CODE is {SAYSOLD_COUNTRY_CODE!r}. "
        "It must be the calling code of a country, digits only, for example 961."
    )

ALLOWED_HOSTS = [HOST, "localhost", "127.0.0.1"]
CSRF_TRUSTED_ORIGINS = [f"https://{HOST}"]
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_AGE = 90 * 24 * 3600
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "owed"
LOGOUT_REDIRECT_URL = "login"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "people",
    "book",
]
AUTH_USER_MODEL = "people.User"
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Before the others: some of them answer by themselves (a missing slash, a wrong host).
    "book.middleware.strict_headers",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "book.middleware.business",
            ]
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "book.sqlite3",
        # Two phones may write at the same moment: the second one waits for its turn instead of failing.
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
            "init_command": "PRAGMA journal_mode=WAL",
        },
        # A file, because the browser of test_offline.py is served from another thread.
        "TEST": {"NAME": DATA_DIR / "test.sqlite3"},
    }
}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        # The wrong passwords are counted here, up to three counts for a try. With room for 300 only, tries on other names
        # would push a count out. This memory is that of one process: a second gunicorn worker would double the limits.
        "OPTIONS": {"MAX_ENTRIES": 10_000},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en"  # stays so even when other languages come: a missing text then shows in English
LOCALE_PATHS = [BASE_DIR / "locale"]
# For "today" on a statement, in the name of the Excel file and in /admin/. The day written on a line is the one of the phone,
# and every moment is stored in UTC.
TIME_ZONE = os.environ.get("SAYSOLD_TIME_ZONE", "Asia/Beirut")

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
if (
    not DEBUG
):  # file names that change with their content, so that a phone can keep them for ever
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        },
    }

LOGGING = {  # without this, Django keeps quiet about errors when DEBUG is off
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler", "level": "ERROR"}},
    "root": {"handlers": ["console"]},
}
