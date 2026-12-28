from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """The person who signs in. It adds no field: an account behaves as the one of Django.

    Where a later need goes, so that nobody has to search:

    - Something that every person has: a field here, with a migration.
    - What a kind of person may do: a group with permissions. This model does not change.
    - Data that only one kind of person has, or that only one app needs: a profile, a model
      with a OneToOneField to settings.AUTH_USER_MODEL, in the app that needs it.

    There is one user model, because AUTH_USER_MODEL names only one. Other code gets it with
    get_user_model() or settings.AUTH_USER_MODEL, never by importing this class.
    """
