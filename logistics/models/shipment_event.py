from django.db import models
from logistics.utils.geo import GeoPointField
from .base import TenantScopedModel


class ShipmentEvent(TenantScopedModel):
    """Immutable tracking checkpoint recorded during a shipment's lifecycle (drives live SSE timeline)."""

    shipment = models.ForeignKey(
        'logistics.Shipment',
        on_delete=models.CASCADE,
        related_name='events',
        verbose_name="Envío",
    )
    status = models.CharField(max_length=25, verbose_name="Estado")
    title = models.CharField(max_length=150, verbose_name="Evento")
    description = models.TextField(blank=True, default='', verbose_name="Detalle")
    location = GeoPointField(null=True, blank=True, verbose_name="Coordenadas")
    location_label = models.CharField(max_length=200, blank=True, default='', verbose_name="Ubicación")
    vehicle = models.ForeignKey(
        'logistics.Vehicle',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='shipment_events',
        verbose_name="Vehículo",
    )

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Evento de Rastreo"
        verbose_name_plural = "Eventos de Rastreo"
        ordering = ['create_date', 'id']

    @property
    def latitude(self):
        return self.location.y if self.location else None

    @property
    def longitude(self):
        return self.location.x if self.location else None

    @property
    def actor_function_label(self):
        """Return operational function label for the event instead of generic user role."""
        t = (self.title or '').lower()
        if 'taquilla' in t or self.status == 'created':
            return 'Taquilla'
        if t.startswith('incluido en ruta') or 'relevo organizado' in t:
            return 'Organización Rutas - Depósito'
        if 'salió a reparto' in t or 'salio a reparto' in t or 'vehículo de relevo salió' in t:
            return 'Confirmación conductor'
        if self.status == 'at_relay_branch' or 'centro de relevo' in t:
            return 'Relevo - Depósito'
        if self.status == 'at_destination_branch':
            return 'Depositario / Depósito'
        if self.status in ('in_transit', 'out_for_delivery'):
            return 'Conductor / Repartidor'
        if self.status == 'delivered':
            return 'Operador / Despachador'
        if self.create_by_id:
            return self.create_by.role_display
        return 'Sistema'

    def __str__(self):
        return f"{self.shipment.tracking_code} - {self.title}"
