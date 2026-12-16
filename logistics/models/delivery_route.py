from decimal import Decimal
from django.conf import settings
from django.db import models
from logistics.utils.geo import GeoLineStringField
from logistics.utils.decimal_utils import q2
from .base import TenantScopedModel
from .sequence import Sequence


class DeliveryRoute(TenantScopedModel):
    """Multi-stop delivery route optimized via OSRM Trip (TSP) and assigned to a driver/vehicle."""

    STATUS_CHOICES = [
        ('planned', 'Planificada'),
        ('optimized', 'Optimizada (TSP)'),
        ('in_progress', 'En Recorrido'),
        ('completed', 'Completada'),
        ('cancelled', 'Cancelada'),
    ]

    code = models.CharField(max_length=50, unique=True, blank=True, verbose_name="Código de Ruta")
    name = models.CharField(max_length=180, verbose_name="Nombre de la Ruta")
    route_date = models.DateField(verbose_name="Fecha de Reparto")
    origin_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivery_routes',
        verbose_name="Sucursal de Salida",
    )
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivery_routes',
        verbose_name="Conductor / Repartidor",
    )
    vehicle = models.ForeignKey(
        'logistics.Vehicle',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivery_routes',
        verbose_name="Vehículo",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='planned',
        db_index=True,
        verbose_name="Estado",
    )
    is_optimized = models.BooleanField(default=False, verbose_name="Optimizada con TSP")
    total_distance_km = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Distancia Total (km)")
    estimated_duration_min = models.PositiveIntegerField(default=0, verbose_name="Duración Estimada (min)")
    distance_saved_km = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Ahorro Estimado (km)")
    route_geometry = GeoLineStringField(null=True, blank=True, verbose_name="Polilínea Completa (OSRM)")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Ruta de Reparto"
        verbose_name_plural = "Rutas de Reparto"
        ordering = ['-route_date', '-create_date']

    def get_route_coords_latlng(self):
        if self.route_geometry:
            return [[c[1], c[0]] for c in self.route_geometry.coords]
        return []

    def save(self, *args, **kwargs):
        self.total_distance_km = q2(self.total_distance_km)
        self.distance_saved_km = q2(self.distance_saved_km)
        if not self.code and self.tenant_id:
            self.code = Sequence.allocate_next(
                tenant=self.tenant,
                code='delivery_route',
                default_prefix=f"RUT-{self.tenant.code_prefix}",
                include_year=False,
                padding=4,
                name=f"Rutas de Reparto ({self.tenant.code_prefix})",
            )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name} ({self.get_status_display()})"


class RouteStop(TenantScopedModel):
    """Ordered delivery stop linking a Shipment into a DeliveryRoute."""

    route = models.ForeignKey(
        DeliveryRoute,
        on_delete=models.CASCADE,
        related_name='stops',
        verbose_name="Ruta",
    )
    shipment = models.ForeignKey(
        'logistics.Shipment',
        on_delete=models.CASCADE,
        related_name='route_stops',
        verbose_name="Envío",
    )
    target_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='route_stops',
        verbose_name="Oficina Parada (Tramo)",
    )
    sequence_order = models.PositiveIntegerField(default=1, verbose_name="Orden de Parada")
    leg_distance_km = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Tramo (km)")
    leg_duration_min = models.PositiveIntegerField(default=0, verbose_name="Tiempo Tramo (min)")
    completed = models.BooleanField(default=False, verbose_name="Completada")
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="Hora de Entrega")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Parada de Ruta"
        verbose_name_plural = "Paradas de Ruta"
        ordering = ['sequence_order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['route', 'shipment'], name='unique_shipment_per_route')
        ]

    @property
    def stop_lat(self):
        if self.target_branch and self.target_branch.location:
            return self.target_branch.latitude
        return self.shipment.destination_lat

    @property
    def stop_lng(self):
        if self.target_branch and self.target_branch.location:
            return self.target_branch.longitude
        return self.shipment.destination_lng

    @property
    def is_relay_stop(self):
        return bool(
            self.target_branch_id
            and self.shipment.destination_branch_id
            and self.target_branch_id != self.shipment.destination_branch_id
        )

    @property
    def stop_label(self):
        if self.target_branch:
            if self.shipment.destination_branch_id and self.target_branch_id != self.shipment.destination_branch_id:
                return f"Acopio Intermedio: {self.target_branch.name} ({self.target_branch.address}) → Destino final: {self.shipment.destination_branch.name}"
            return f"Retiro en {self.target_branch.name} — {self.target_branch.address}"
        return self.shipment.destination_address

    def save(self, *args, **kwargs):
        self.leg_distance_km = q2(self.leg_distance_km)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"#{self.sequence_order} - {self.shipment.tracking_code}"
