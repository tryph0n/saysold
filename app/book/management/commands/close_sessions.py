from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Signs a person out of every phone, for example when one is lost. The password stays the same."

    def add_arguments(self, parser):
        parser.add_argument("name")

    def handle(self, name, **options):
        person = User.objects.filter(username__iexact=name).first()
        if not person:
            raise CommandError(f"Nobody is called {name}.")
        own = [
            s.pk
            for s in Session.objects.all()
            if s.get_decoded().get("_auth_user_id") == str(person.pk)
        ]
        Session.objects.filter(pk__in=own).delete()
        self.stdout.write(f"{name}: {len(own)} phones or browsers signed out.")
