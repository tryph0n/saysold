from django.core.management.base import BaseCommand

from book.export import write_xlsx


class Command(BaseCommand):
    help = "Writes the whole notebook in one Excel file."

    def add_arguments(self, parser):
        parser.add_argument("file")

    def handle(self, file, **options):
        write_xlsx(file)
        self.stdout.write(f"Written: {file}")
