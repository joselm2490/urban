from django.core.management.base import BaseCommand
from logistics.services.data_hygiene import repair_routes_and_phones


class Command(BaseCommand):
    help = 'Repair shipments with identical origin/destination and normalize Venezuelan phone numbers across all models.'

    def handle(self, *args, **options):
        stats = repair_routes_and_phones()
        self.stdout.write(self.style.SUCCESS(f"Reparación completada: {stats}"))
