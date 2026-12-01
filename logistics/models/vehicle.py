from decimal import Decimal
from django.conf import settings
from django.contrib.gis.db import models
from django.contrib.gis.geos import Point
from logistics.utils.decimal_utils import q2
from .base import TenantScopedModel


class Vehicle(TenantScopedModel):
    """Fleet vehicle assigned to a branch/driver with live PostGIS coordinates."""

    VEHICLE_TYPE_CHOICES = [
        ('motorcycle', 'Motocicleta'),
        ('van', 'Camioneta / Van'),
        ('truck', 'Camión Ligero'),
        ('heavy_truck', 'Camión de Carga'),
    ]

    STATUS_CHOICES = [
        ('available', 'Disponible'),
        ('on_route', 'En Ruta'),
        ('maintenance', 'En Mantenimiento'),
    ]

    plate = models.CharField(max_length=30, verbose_name="Placa / Matrícula")
    brand_model = models.CharField(max_length=120, verbose_name="Marca y Modelo")
    vehicle_type = models.CharField(
        max_length=20,
        choices=VEHICLE_TYPE_CHOICES,
        default='van',
        verbose_name="Tipo de Vehículo",
    )
    max_capacity_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('500.00'),
        verbose_name="Capacidad Máxima (kg)",
    )
    home_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vehicles',
        verbose_name="Sucursal Base",
    )
    assigned_driver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_vehicles',
        verbose_name="Conductor Habitual",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='available',
        verbose_name="Estado",
    )
    current_location = models.PointField(
        srid=4326,
        geography=True,
        null=True,
        blank=True,
        verbose_name="Ubicación Actual",
    )
    active = models.BooleanField(default=True, verbose_name="Activo")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Vehículo"
        verbose_name_plural = "Flota de Vehículos"
        ordering = ['plate']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'plate'], name='unique_vehicle_plate_per_tenant')
        ]

    @property
    def latitude(self):
        return self.current_location.y if self.current_location else None

    @property
    def longitude(self):
        return self.current_location.x if self.current_location else None

    def update_location(self, lat, lng):
        self.current_location = Point(float(lng), float(lat), srid=4326)
        self.save(update_fields=['current_location', 'write_date'])

    def save(self, *args, **kwargs):
        if self.plate:
            self.plate = self.plate.strip().upper()
        self.max_capacity_kg = q2(self.max_capacity_kg)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.plate} - {self.brand_model} ({self.get_vehicle_type_display()})"
