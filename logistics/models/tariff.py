from decimal import Decimal
from django.db import models
from logistics.utils.decimal_utils import q2
from .base import TenantScopedModel


class TariffRule(TenantScopedModel):
    """Per-tenant Zoom-inspired shipping rate configuration (chargeable weight, distance, SPE insurance, COD)."""

    SERVICE_LEVEL_CHOICES = [
        ('standard', 'Estándar Nacional'),
        ('express', 'Express Prioritario'),
        ('same_day', 'Mismo Día (Urgente)'),
    ]

    name = models.CharField(max_length=150, verbose_name="Nombre de la Tarifa")
    service_level = models.CharField(
        max_length=20,
        choices=SERVICE_LEVEL_CHOICES,
        default='standard',
        verbose_name="Nivel de Servicio",
    )
    base_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('3.50'),
        verbose_name="Flete Base",
    )
    price_per_km = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.35'),
        verbose_name="Costo por Kilómetro",
    )
    price_per_kg = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('1.20'),
        verbose_name="Costo por Kg Facturable",
    )
    volumetric_divisor = models.PositiveIntegerField(
        default=5000,
        verbose_name="Divisor Volumétrico (IATA)",
        help_text="Estándar courier/ZOOM: 5000 (Largo x Ancho x Alto / 5000)",
    )
    insurance_rate_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('2.00'),
        verbose_name="Protección / Seguro SPE (%)",
        help_text="Porcentaje aplicado al Valor Declarado para Mercancía",
    )
    cod_surcharge_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('5.00'),
        verbose_name="Recargo COD (%)",
        help_text="Recargo por modalidad Cobro en Destino",
    )
    door_to_door_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('1.50'),
        verbose_name="Recargo Puerta a Puerta",
    )
    min_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('4.00'),
        verbose_name="Tarifa Mínima",
    )
    express_multiplier = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal('1.00'),
        verbose_name="Multiplicador de Servicio",
    )
    is_default = models.BooleanField(default=False, verbose_name="Tarifa por Defecto")
    active = models.BooleanField(default=True, verbose_name="Activa")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Regla Tarifaria"
        verbose_name_plural = "Reglas Tarifarias"
        ordering = ['-is_default', 'service_level', 'name']

    def save(self, *args, **kwargs):
        self.base_price = q2(self.base_price)
        self.price_per_km = q2(self.price_per_km)
        self.price_per_kg = q2(self.price_per_kg)
        self.insurance_rate_pct = q2(self.insurance_rate_pct)
        self.cod_surcharge_pct = q2(self.cod_surcharge_pct)
        self.door_to_door_fee = q2(self.door_to_door_fee)
        self.min_price = q2(self.min_price)
        self.express_multiplier = q2(self.express_multiplier or Decimal('1.00'))
        super().save(*args, **kwargs)

    def calculate_cost(self, distance_km, chargeable_weight_kg) -> Decimal:
        dist = q2(distance_km)
        weight = q2(chargeable_weight_kg)
        subtotal = self.base_price + (dist * self.price_per_km) + (weight * self.price_per_kg)
        total = q2(subtotal * self.express_multiplier)
        return max(self.min_price, total)

    def __str__(self):
        return f"{self.name} ({self.get_service_level_display()})"
