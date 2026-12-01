from django.db import models, transaction
from django.utils import timezone


class Sequence(models.Model):
    """
    Concurrency-safe per-tenant sequential code generator (e.g. EXP-000001, RUT-2026-000001).
    Uses row-level locking via select_for_update() inside transaction.atomic().
    """

    tenant = models.ForeignKey(
        'logistics.Organization',
        on_delete=models.CASCADE,
        related_name='sequences',
        verbose_name="Empresa",
    )
    code = models.CharField(max_length=50, verbose_name="Código Interno")
    name = models.CharField(max_length=100, verbose_name="Nombre")
    prefix = models.CharField(max_length=15, blank=True, default='', verbose_name="Prefijo")
    include_year = models.BooleanField(default=False, verbose_name="Incluir Año")
    padding = models.PositiveIntegerField(default=5, verbose_name="Relleno de Ceros")
    next_number = models.PositiveIntegerField(default=1, verbose_name="Próximo Número")

    class Meta:
        verbose_name = "Secuencia"
        verbose_name_plural = "Secuencias"
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'code'], name='unique_sequence_per_tenant_code')
        ]

    @classmethod
    def allocate_next(cls, tenant, code, default_prefix='', include_year=False, padding=5, name=None):
        """Atomically allocate and return the next correlative string for (tenant, code)."""
        with transaction.atomic():
            seq, _ = cls.objects.select_for_update().get_or_create(
                tenant=tenant,
                code=code,
                defaults={
                    'name': name or f"{code.title()} ({tenant.code_prefix})",
                    'prefix': default_prefix or tenant.code_prefix,
                    'include_year': include_year,
                    'padding': padding,
                    'next_number': 1,
                },
            )
            current = seq.next_number
            parts = []
            if seq.prefix:
                parts.append(seq.prefix)
            if seq.include_year:
                parts.append(str(timezone.now().year))
            parts.append(str(current).zfill(seq.padding))
            seq.next_number = current + 1
            seq.save(update_fields=['next_number'])
            return "-".join(parts)

    def __str__(self):
        return f"{self.tenant.code_prefix} - {self.name} ({self.prefix})"
