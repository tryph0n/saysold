"""A debt stays in the currency in which it was agreed: no entry needs a rate, or a second currency.

The check and the removals are in one migration, so in one transaction, which holds the write lock of SQLite from its
start. With the check in a migration of its own, an older version could still write a rate between the two.
"""

from django.core.management.base import CommandError
from django.db import migrations, models

STOPPED = """This version cannot open this book, and nothing in the book was changed. The reason:
{reasons}
Without it, what the customers owe would change in silence. No command converts the book.
On your own computer, the book only holds invented customers. Delete book.sqlite3 and the files whose names start with \
it, then run the commands of "Try it" in the README again.
On a server, "saysold update" puts the business back on its old version, with its book as it was. If the book only holds \
test entries, make the business again to go on:
1. note its address and its title
2. systemctl disable --now saysold@<name>
3. remove its settings in /etc/saysold, its link in /opt/saysold/live and book.sqlite3* in /var/lib/saysold/<name>
4. saysold update
5. saysold add <name> <address> "<title>\""""


def refuse_a_second_currency(apps, schema_editor):
    """Stop when the two columns say something that the other columns do not.

    Every version of a line is read, also one that was corrected or cancelled: "Undo" makes it count again.
    A sale with nothing paid at once does not matter: the old column says $ there, whatever the currency of the sale.

    Raises:
        CommandError: `migrate` shows its words without a traceback, and the transaction is taken back.
    """
    entries = apps.get_model("book", "Entry").objects.using(
        schema_editor.connection.alias
    )
    reasons = []
    if entries.filter(rate__isnull=False).exists():
        reasons.append("- an entry holds a rate for the dollar")
    if entries.filter(paid__gt=0).exclude(paid_currency=models.F("currency")).exists():
        reasons.append("- a sale holds a part paid in another currency than its own")
    if reasons:
        raise CommandError(STOPPED.format(reasons="\n".join(reasons)))


def give_the_part_paid_its_currency(apps, schema_editor):
    """The way back. The column returns with $ in each entry, which is false for a sale in LBP.

    The rates need nothing: a book that holds one never came this way.
    """
    apps.get_model("book", "Entry").objects.using(
        schema_editor.connection.alias
    ).update(paid_currency=models.F("currency"))


class Migration(migrations.Migration):
    dependencies = [("book", "0001_initial")]

    operations = [
        migrations.RunPython(refuse_a_second_currency, give_the_part_paid_its_currency),
        migrations.RemoveField("entry", "paid_currency"),
        migrations.RemoveField("entry", "rate"),
    ]
