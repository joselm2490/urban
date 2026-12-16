from django.conf import settings
from django.db import models
from django.utils import timezone
from .base import TenantScopedModel


class ShipmentLeg(TenantScopedModel):
    """
    Chain-of-custody transport leg (Tramo / Transbordo) between two branches.

    Operational guarantee:
    - Once dispatched with `driver`, the package remains under that driver's custody
      (`in_transit` / `driver_arrived`) even if the driver claims arrival.
    - ONLY when a branch Warehouse Custodian (`Depositario`) inspects physical condition
      and confirms reception (`received_by`, `received_at`, `condition_status`) does custody
      transfer to `to_branch` — or get rejected/returned if damaged (`rejected_damaged`).
    """

    STATUS_CHOICES = [
        ('planned', 'Planificado (En Espera)'),
        ('pending_driver_check', 'En Manifiesto (Por Revisar Conductor)'),
        ('in_transit', 'En Tránsito (Custodia Conductor)'),
        ('driver_arrived', 'En Andén (Pendiente Depósito)'),
        ('received_ok', 'Recibido Conforme en Depósito'),
        ('received_observation', 'Recibido con Observación'),
        ('rejected_damaged', 'Rechazado / Devuelto por Daño'),
    ]

    CONDITION_CHOICES = [
        ('pending', 'Pendiente de Revisión'),
        ('good', 'Buen Estado (Conforme)'),
        ('minor_issue', 'Con Observación Menor'),
        ('damaged', 'Dañado / Averiado (Devolver)'),
    ]

    shipment = models.ForeignKey(
        'logistics.Shipment',
        on_delete=models.CASCADE,
        related_name='legs',
        verbose_name="Guía / Envío",
    )
    trip_code = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Código de Viaje",
    )
    manifest = models.ForeignKey(
        'logistics.DispatchManifest',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legs',
        verbose_name="Manifiesto de Carga",
    )
    driver_loaded_confirmed = models.BooleanField(
        default=False,
        verbose_name="Carga Verificada en Vehículo por Conductor",
    )
    leg_number = models.PositiveIntegerField(
        default=1,
        verbose_name="N° de Tramo",
    )
    from_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.PROTECT,
        related_name='outgoing_legs',
        verbose_name="Sucursal de Salida",
    )
    to_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.PROTECT,
        related_name='incoming_legs',
        verbose_name="Sucursal Destino del Tramo",
    )
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transport_legs',
        verbose_name="Conductor Responsable",
    )
    vehicle = models.ForeignKey(
        'logistics.Vehicle',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transport_legs',
        verbose_name="Vehículo del Tramo",
    )
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dispatched_legs',
        verbose_name="Despachado por",
    )
    dispatched_at = models.DateTimeField(
        default=timezone.now,
        verbose_name="Fecha/Hora de Despacho",
    )
    dispatch_notes = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Nota de Despacho",
    )

    # Optional driver arrival report — NEVER closes custody without Depositario signature
    driver_reported_arrival_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Llegada Reportada por Conductor",
    )
    driver_arrival_notes = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Nota del Conductor en Andén",
    )

    # Mandatory Warehouse Custodian (Depositario) reception & physical inspection
    status = models.CharField(
        max_length=25,
        choices=STATUS_CHOICES,
        default='in_transit',
        db_index=True,
        verbose_name="Estado del Tramo",
    )
    condition_status = models.CharField(
        max_length=20,
        choices=CONDITION_CHOICES,
        default='pending',
        verbose_name="Estado Físico Revisado",
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_legs',
        verbose_name="Depositario Receptor",
    )
    received_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Fecha/Hora Recepción en Depósito",
    )
    inspection_notes = models.TextField(
        blank=True,
        default='',
        verbose_name="Acta / Observación de Revisión Física",
    )
    is_return_leg = models.BooleanField(
        default=False,
        verbose_name="Tramo de Devolución por Daño",
    )

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Tramo de Custodia / Transbordo"
        verbose_name_plural = "Tramos de Custodia / Transbordos"
        ordering = ['leg_number', 'id']
        indexes = [
            models.Index(fields=['tenant', 'to_branch', 'status']),
            models.Index(fields=['shipment', 'leg_number']),
        ]

    @classmethod
    def generate_unique_trip_code(cls, tenant=None):
        prefix = (getattr(tenant, 'code_prefix', None) or 'URB').upper()
        base = f"{prefix}-VJE-"
        last_num = 0
        existing = cls.all_objects.filter(trip_code__startswith=base).values_list('trip_code', flat=True)
        for code in existing:
            tail = (code or '').replace(base, '', 1)
            if tail.isdigit():
                last_num = max(last_num, int(tail))
        seq = last_num + 1
        while True:
            candidate = f"{base}{seq:04d}"
            if not cls.all_objects.filter(trip_code=candidate).exists():
                return candidate
            seq += 1

    def save(self, *args, **kwargs):
        if not self.trip_code:
            self.trip_code = self.generate_unique_trip_code(self.tenant)
        super().save(*args, **kwargs)

    @property
    def is_pending_warehouse_receipt(self) -> bool:
        return self.status in ('pending_driver_check', 'in_transit', 'driver_arrived')

    def __str__(self):
        return (
            f"{self.shipment.tracking_code} • Tramo #{self.leg_number}: "
            f"{self.from_branch.city} → {self.to_branch.city} ({self.get_status_display()})"
        )
