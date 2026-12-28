from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Creates the account of one person. For a new password later: manage.py changepassword <name>."

    def add_arguments(self, parser):
        parser.add_argument("name")

    def handle(self, name, **options):
        if get_user_model().objects.filter(username__iexact=name).exists():
            raise CommandError(f"{name} already has an account.")
        password = getpass(f"Password for {name}: ")
        if password != getpass("The same again: "):
            raise CommandError("The two are not the same. Nothing was created.")
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError(
                " ".join(error.messages) + " Nothing was created."
            ) from error
        get_user_model().objects.create_user(name, password=password)
        self.stdout.write(f"{name} can sign in.")
