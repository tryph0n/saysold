from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group

from .models import User

# The admin of Django shows only its own user model: this one must be registered.
admin.site.register(User, UserAdmin)
admin.site.unregister(Group)
