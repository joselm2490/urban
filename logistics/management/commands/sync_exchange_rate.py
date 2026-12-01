from django.core.management.base import BaseCommand
from logistics.services.currency import recalculate_pending_shipments_bs, sync_usd_rate


class Command(BaseCommand):
    help = 'Sincroniza la tasa oficial del dólar (BCV/DolarAPI) y recalcula los montos en Bs. de envíos abiertos.'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help='Fuerza actualización aunque ya exista tasa para hoy.')

    def handle(self, *args, **options):
        rate_obj, from_api = sync_usd_rate(force=options.get('force', False))
        updated_count = recalculate_pending_shipments_bs(rate_obj)
        origin = 'API externa en vivo' if from_api else 'registro local/vigente'
        self.stdout.write(self.style.SUCCESS(
            f"Tasa USD activa ({origin}): Bs. {rate_obj.rate_display} / $ ({rate_obj.rate_date}) — "
            f"Fuente: {rate_obj.source}. Envíos recalculados en Bs.: {updated_count}."
        ))
