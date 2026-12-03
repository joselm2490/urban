from django.conf import settings
from django.db import models
from .base import TenantScopedModel
from .sequence import Sequence


class DispatchManifest(TenantScopedModel):
    """
    Batch cargo manifest (Manifiesto de Carga / Relevo) grouping multiple client shipments
    dispatched together from `from_branch` to `to_branch` with a single driver & vehicle.

    Strict 4-stage custody lifecycle:
    1. `pending_driver_check`: Depositario organized the cargo list; driver MUST verify every
       package is physically loaded inside the vehicle before starting the trip.
    2. `in_transit`: Driver confirmed all packages are loaded and started the trip.
    3. `driver_arrived`: Driver arrived at `to_branch` dock and handed over the list; still
       NOT released until `to_branch` Depositario verifies every package.
    4. `completed` / `completed_with_issues`: Receiving Depositario verified and signed the list;
       driver's obligation for this leg is officially fulfilled.
    """

    STATUS_CHOICES = [
        ('pending_driver_check', 'Pendiente Revisión del Conductor'),
        ('in_transit', 'En Viaje (Carga Confirmada)'),
        ('driver_arrived', 'En Andén (Pendiente Firma Depósito)'),
        ('completed', 'Recibido Conforme (Cumplido)'),
        ('completed_with_issues', 'Recibido con Novedades / Faltantes'),
    ]

    code = models.CharField(max_length=40, unique=True, blank=True, verbose_name="Código de Manifiesto")
    from_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.PROTECT,
        related_name='outgoing_manifests',
        verbose_name="Sucursal de Salida",
    )
    to_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.PROTECT,
        related_name='incoming_manifests',
        verbose_name="Sucursal Destino del Relevo",
    )
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='driver_manifests',
        verbose_name="Conductor Asignado",
    )
    vehicle = models.ForeignKey(
        'logistics.Vehicle',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='manifests',
        verbose_name="Vehículo",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_manifests',
        verbose_name="Organizado por (Depositario)",
    )
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending_driver_check',
        db_index=True,
        verbose_name="Estado del Manifiesto",
    )
    notes = models.CharField(max_length=255, blank=True, default='', verbose_name="Observación de Despacho")

    # Driver pre-trip load confirmation
    driver_confirmed_at = models.DateTimeField(null=True, blank=True, verbose_name="Carga Confirmada por Conductor")
    driver_notes = models.CharField(max_length=255, blank=True, default='', verbose_name="Nota del Conductor")
    driver_arrived_at = models.DateTimeField(null=True, blank=True, verbose_name="Llegada a Andén Reportada")

    # Receiving Depositario sign-off
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_manifests',
        verbose_name="Recibido por (Depositario Destino)",
    )
    received_at = models.DateTimeField(null=True, blank=True, verbose_name="Fecha/Hora Recepción en Depósito")
    receiving_notes = models.TextField(blank=True, default='', verbose_name="Acta de Recepción de Manifiesto")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Manifiesto de Carga / Relevo"
        verbose_name_plural = "Manifiestos de Carga / Relevos"
        ordering = ['-create_date', '-id']
        indexes = [
            models.Index(fields=['tenant', 'from_branch', 'status']),
            models.Index(fields=['tenant', 'to_branch', 'status']),
            models.Index(fields=['tenant', 'driver', 'status']),
        ]

    def save(self, *args, **kwargs):
        if not self.code and self.tenant_id:
            self.code = Sequence.allocate_next(
                tenant=self.tenant,
                code='manifest',
                default_prefix='MAN',
                include_year=False,
                padding=5,
                name=f"Manifiestos de Carga ({self.tenant.code_prefix})",
            )
        super().save(*args, **kwargs)

    @property
    def is_driver_fulfilled(self) -> bool:
        return self.status in ('completed', 'completed_with_issues')

    def __str__(self):
        return f"{self.code} ({self.from_branch.city} → {self.to_branch.city} • {self.get_status_display()})"
