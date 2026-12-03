from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count
from logistics.models import User
from logistics.utils.name_utils import _key, next_unique_full_name


class Command(BaseCommand):
    help = "Rename users so that no two users share the same first name + last name (keeps the oldest of each group)."

    @transaction.atomic
    def handle(self, *args, **options):
        users = list(User.objects.order_by('id'))
        seen = set()
        to_rename = []
        for u in users:
            k = _key(u.first_name, u.last_name)
            if k == ('', '') or k in seen:
                to_rename.append(u)
            else:
                seen.add(k)

        renamed = 0
        for u in to_rename:
            # Users without any name (e.g. superadmin) only get a name if they are not staff root accounts
            if _key(u.first_name, u.last_name) == ('', '') and u.is_superuser:
                continue
            old = f"{u.first_name} {u.last_name}".strip() or '(sin nombre)'
            first, last = next_unique_full_name(seen, seed=u.id * 13)
            u.first_name, u.last_name = first, last
            u.save(update_fields=['first_name', 'last_name', 'write_date'])
            renamed += 1
            self.stdout.write(f"  {u.username}: {old} -> {first} {last}")

        remaining = (
            User.objects.exclude(first_name='', last_name='')
            .values('first_name', 'last_name').annotate(n=Count('id')).filter(n__gt=1).count()
        )
        self.stdout.write(self.style.SUCCESS(
            f"Usuarios renombrados: {renamed}. Grupos de nombres repetidos restantes: {remaining}."
        ))
