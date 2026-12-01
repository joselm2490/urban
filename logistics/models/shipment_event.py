from django.contrib.gis.db import models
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
    location = models.PointField(srid=4326, geography=True, null=True, blank=True, verbose_name="Coordenadas")
    location_label = models.CharField(max_length=200, blank=True, default='', verbose_name="Ubicación")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Evento de Rastreo"
        verbose_name_plural = "Eventos de Rastreo"
        ordering = ['-create_date', '-id']

    @property
    def latitude(self):
        return self.location.y if self.location else None

    @property
    def longitude(self):
        return self.location.x if self.location else None

    def __str__(self):
        return f"{self.shipment.tracking_code} - {self.title}"
