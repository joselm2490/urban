from django.contrib.gis.db import models
from django.contrib.gis.geos import Point
from .base import TenantScopedModel


class Branch(TenantScopedModel):
    """Agency / Office with PostGIS PointField, state/city hierarchy, schedule, and service capabilities."""

    name = models.CharField(max_length=150, verbose_name="Nombre de la Oficina / Sucursal")
    code = models.CharField(max_length=30, verbose_name="Código de Agencia")
    state = models.CharField(max_length=100, default='Distrito Capital', db_index=True, verbose_name="Estado")
    city = models.CharField(max_length=100, default='Caracas', db_index=True, verbose_name="Ciudad / Municipio")
    address = models.TextField(verbose_name="Dirección")
    phone = models.CharField(max_length=50, blank=True, default='', verbose_name="Teléfono")
    schedule_hours = models.CharField(
        max_length=160,
        default='Lun a Vie 8:00 am - 5:00 pm | Sáb 8:30 am - 1:00 pm',
        verbose_name="Horario de Atención",
    )
    location = models.PointField(
        srid=4326,
        geography=True,
        verbose_name="Ubicación Geográfica (PostGIS)",
        help_text="Coordenadas (longitud, latitud) en WGS84",
    )
    is_hub = models.BooleanField(default=False, verbose_name="Centro de Distribución Principal")
    supports_national = models.BooleanField(default=True, verbose_name="Envíos Nacionales")
    supports_pickup = models.BooleanField(default=True, verbose_name="Retiro en Oficina")
    supports_cod = models.BooleanField(default=True, verbose_name="Cobro en Destino (COD)")
    supports_door_to_door = models.BooleanField(default=True, verbose_name="Puerta a Puerta")
    supports_international = models.BooleanField(default=False, verbose_name="Envíos Internacionales (Próximamente)")
    active = models.BooleanField(default=True, verbose_name="Activa")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Oficina / Sucursal"
        verbose_name_plural = "Oficinas / Sucursales"
        ordering = ['-is_hub', 'state', 'city', 'name']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'code'], name='unique_branch_code_per_tenant')
        ]

    @property
    def latitude(self):
        return self.location.y if self.location else None

    @property
    def longitude(self):
        return self.location.x if self.location else None

    @property
    def services_list(self):
        items = []
        if self.supports_national:
            items.append('Envío Nacional')
        if self.supports_pickup:
            items.append('Retiro en Oficina')
        if self.supports_cod:
            items.append('Cobro en Destino (COD)')
        return items

    def set_coordinates(self, lat, lng):
        self.location = Point(float(lng), float(lat), srid=4326)

    def __str__(self):
        return f"{self.name} ({self.city} - {self.code})"
