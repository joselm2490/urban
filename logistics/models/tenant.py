from decimal import Decimal
from django.db import models
from logistics.utils.decimal_utils import q2


class SubscriptionPlan(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name="Nombre del Plan")
    code = models.CharField(max_length=50, unique=True, verbose_name="Código")
    monthly_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Precio Mensual (USD)",
    )
    max_branches = models.PositiveIntegerField(default=5, verbose_name="Máx. Sucursales")
    max_vehicles = models.PositiveIntegerField(default=15, verbose_name="Máx. Vehículos")
    max_monthly_shipments = models.PositiveIntegerField(default=1000, verbose_name="Máx. Envíos/Mes")
    includes_tsp_optimization = models.BooleanField(default=True, verbose_name="Optimización de Rutas TSP")
    active = models.BooleanField(default=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Plan de Suscripción"
        verbose_name_plural = "Planes de Suscripción"
        ordering = ['monthly_price', 'name']

    def save(self, *args, **kwargs):
        self.monthly_price = q2(self.monthly_price)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} (${self.monthly_price}/mes)"


class Organization(models.Model):
    """
    Organization entity separating:
    - 'urban_network': URBAN's own national logistics network (own offices + affiliated franchise branches sharing traceability).
    - 'saas_rental': Independent external courier company renting the software white-label (100% isolated from URBAN).
    """

    ORGANIZATION_TYPE_CHOICES = [
        ('urban_network', 'Red Logística URBAN (Operación y Franquicias)'),
        ('saas_rental', 'Alquiler de Sistema (SaaS Independiente)'),
    ]

    name = models.CharField(max_length=200, unique=True, verbose_name="Nombre de la Empresa")
    slug = models.SlugField(max_length=100, unique=True, verbose_name="Identificador URL")
    organization_type = models.CharField(
        max_length=25,
        choices=ORGANIZATION_TYPE_CHOICES,
        default='saas_rental',
        db_index=True,
        verbose_name="Tipo de Cuenta",
    )
    code_prefix = models.CharField(
        max_length=10,
        unique=True,
        default='EXP',
        verbose_name="Prefijo de Guías",
        help_text="Ej: EXP, RAP, ZOM (genera guías como EXP-000001)",
    )
    rif = models.CharField(max_length=50, blank=True, default='', verbose_name="RIF / ID Fiscal")
    email = models.EmailField(verbose_name="Correo de Contacto")
    phone = models.CharField(max_length=50, blank=True, default='', verbose_name="Teléfono")
    address = models.TextField(blank=True, default='', verbose_name="Dirección Sede Principal")
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='organizations',
        verbose_name="Plan SaaS",
    )
    primary_color = models.CharField(max_length=7, default='#FF4D00', verbose_name="Color Primario (HEX)")
    secondary_color = models.CharField(max_length=7, default='#141517', verbose_name="Color Secundario (HEX)")
    logo = models.ImageField(upload_to='tenants/logos/', null=True, blank=True, verbose_name="Logotipo")
    currency_symbol = models.CharField(max_length=10, default='$', verbose_name="Símbolo de Moneda")
    active = models.BooleanField(default=True, verbose_name="Empresa Activa")
    create_date = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de Afiliación")
    write_date = models.DateTimeField(auto_now=True, verbose_name="Última Actualización")

    class Meta:
        verbose_name = "Empresa (Tenant)"
        verbose_name_plural = "Empresas (Tenants)"
        ordering = ['name']

    def save(self, *args, **kwargs):
        if self.code_prefix:
            self.code_prefix = self.code_prefix.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code_prefix})"


class SystemPaletteConfig(models.Model):
    """
    Global system color palette configuration (SuperAdmin only).
    Defaults follow the official UrbiKargo Brand Identity System:
    - Signal Orange: #FF4D00
    - Asphalt Carbon: #141517
    - Alabaster Stone: #F6F5F0
    - Emerald Check: #059669
    """

    DEFAULT_PALETTE = {
        'primary_color': '#FF4D00',
        'secondary_color': '#141517',
        'background_color': '#F6F5F0',
        'success_color': '#059669',
    }

    primary_color = models.CharField(max_length=7, default='#FF4D00', verbose_name="Signal Orange (Acento)")
    secondary_color = models.CharField(max_length=7, default='#141517', verbose_name="Asphalt Carbon (Oscuro)")
    background_color = models.CharField(max_length=7, default='#F6F5F0', verbose_name="Alabaster Stone (Fondo)")
    success_color = models.CharField(max_length=7, default='#059669', verbose_name="Emerald Check (Éxito)")
    write_date = models.DateTimeField(auto_now=True, verbose_name="Última Actualización")

    class Meta:
        verbose_name = "Configuración de Paleta del Sistema"
        verbose_name_plural = "Configuración de Paleta del Sistema"

    @classmethod
    def get_active(cls):
        obj, _ = cls.objects.get_or_create(pk=1, defaults=cls.DEFAULT_PALETTE)
        return obj

    def __str__(self):
        return f"Paleta UrbiKargo ({self.primary_color} / {self.secondary_color})"
