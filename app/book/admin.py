"""For the owner of the server: the notebook to read. Entries are written on the phones only."""

from django.contrib import admin

from .models import Customer, Entry


class ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Customer)
class CustomerAdmin(ReadOnly):
    list_display = ["name", "phone"]
    search_fields = ["name", "phone"]


@admin.register(Entry)
class EntryAdmin(ReadOnly):
    list_display = [
        "number",
        "day",
        "customer",
        "kind",
        "amount",
        "currency",
        "author",
        "written_at",
    ]
    list_filter = ["kind", "currency", "author"]
    search_fields = ["customer__name"]
    list_select_related = ["customer", "author"]
