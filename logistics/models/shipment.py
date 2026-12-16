from decimal import Decimal
from django.conf import settings
from django.contrib.gis.db import models
from django.contrib.gis.geos import Point
from django.contrib.postgres.indexes import GinIndex
from django.utils import timezone
from logistics.utils.decimal_utils import q2
from .base import TenantScopedModel
from .sequence import Sequence


class Shipment(TenantScopedModel):
    """Core parcel/shipment entity with Zoom-style volumetric weight, SPE insurance, COD, PostGIS geometry & PoD."""

    STATUS_CHOICES = [
        ('created', 'Registrado en Taquilla'),
        ('assigned', 'Asignado a Ruta'),
        ('in_transit', 'En Tránsito Nacional'),
        ('at_relay_branch', 'En Sucursal de Relevo (Temporal)'),
        ('at_destination_branch', 'Disponible para Retiro en Oficina'),
        ('out_for_delivery', 'En Ruta a Oficina Destino'),
        ('delivered', 'Entregado'),
        ('damaged_return', 'En Devolución por Daño'),
        ('returned_to_origin', 'Devuelto a Origen (Dañado)'),
        ('failed', 'Entrega Fallida'),
        ('cancelled', 'Cancelado'),
    ]

    SERVICE_LEVEL_CHOICES = [
        ('standard', 'Estándar'),
        ('express', 'Express'),
        ('same_day', 'Mismo Día'),
    ]

    SHIPPING_SCOPE_CHOICES = [
        ('national', 'Envío Nacional'),
        ('international', 'Envío Internacional (Próximamente)'),
    ]

    PAYMENT_MODALITY_CHOICES = [
        ('prepaid', 'Prepagado (Flete Pagado en Origen)'),
        ('cod', 'COD (Cobro en Destino)'),
    ]

    DELIVERY_MODALITY_CHOICES = [
        ('door_to_door', 'Puerta a Puerta (Dirección Física)'),
        ('pickup_office', 'Retiro en Oficina / Taquilla'),
    ]

    PACKAGE_TYPE_CHOICES = [
        ('document', 'Documento / Sobre'),
        ('merchandise', 'Mercancía / Paquete'),
    ]

    tracking_code = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        verbose_name="Código de Guía",
    )
    external_reference = models.CharField(
        max_length=80,
        blank=True,
        default='',
        db_index=True,
        verbose_name="Referencia Comercial / Pedido",
    )
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='created',
        db_index=True,
        verbose_name="Estado del Envío",
    )
    shipping_scope = models.CharField(
        max_length=20,
        choices=SHIPPING_SCOPE_CHOICES,
        default='national',
        verbose_name="Alcance",
    )
    payment_modality = models.CharField(
        max_length=20,
        choices=PAYMENT_MODALITY_CHOICES,
        default='prepaid',
        verbose_name="Modalidad de Pago",
    )
    delivery_modality = models.CharField(
        max_length=20,
        choices=DELIVERY_MODALITY_CHOICES,
        default='door_to_door',
        verbose_name="Modalidad de Entrega",
    )
    package_type = models.CharField(
        max_length=20,
        choices=PACKAGE_TYPE_CHOICES,
        default='merchandise',
        verbose_name="Tipo de Envío",
    )
    service_level = models.CharField(
        max_length=20,
        choices=SERVICE_LEVEL_CHOICES,
        default='standard',
        verbose_name="Tipo de Servicio",
    )

    # Sender & Recipient
    sender_name = models.CharField(max_length=180, verbose_name="Remitente")
    sender_phone = models.CharField(max_length=50, verbose_name="Teléfono Remitente")
    sender_document = models.CharField(max_length=50, blank=True, default='', db_index=True, verbose_name="Cédula/RIF Remitente")

    recipient_name = models.CharField(max_length=180, verbose_name="Destinatario")
    recipient_phone = models.CharField(max_length=50, verbose_name="Teléfono Destinatario")
    recipient_document = models.CharField(max_length=50, blank=True, default='', db_index=True, verbose_name="Cédula/RIF Destinatario")
    recipient_email = models.EmailField(blank=True, default='', verbose_name="Correo Destinatario")

    # Origin & Destination (Offices + PostGIS Coordinates)
    origin_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='origin_shipments',
        verbose_name="Oficina de Origen",
    )
    origin_address = models.CharField(max_length=300, verbose_name="Dirección de Origen")
    origin_location = models.PointField(srid=4326, geography=True, verbose_name="Coordenadas Origen")

    destination_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='destination_shipments',
        verbose_name="Oficina de Retiro Destino",
    )
    current_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='current_shipments',
        verbose_name="Sucursal Actual en Custodia",
    )
    target_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inbound_transit_shipments',
        verbose_name="Sucursal Destino del Tramo Actual",
    )
    destination_address = models.CharField(max_length=300, verbose_name="Dirección de Destino")
    destination_location = models.PointField(srid=4326, geography=True, verbose_name="Coordenadas Destino")

    # Package Dimensions & Zoom-Style Weight Logic (Real vs Volumetric -> Chargeable)
    description = models.CharField(max_length=255, verbose_name="Contenido / Descripción")
    pieces_count = models.PositiveIntegerField(default=1, verbose_name="Cantidad de Piezas")
    weight_kg = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1.00'), verbose_name="Peso Real (kg)")
    length_cm = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Largo (cm)")
    width_cm = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Ancho (cm)")
    height_cm = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Alto (cm)")
    volumetric_weight_kg = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Peso Volumétrico (kg)")
    chargeable_weight_kg = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1.00'), verbose_name="Peso Facturable (kg)")
    cubic_feet = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Pies Cúbicos (ft³)")

    # Pricing & Protection (Strict 2-Decimal Precision)
    declared_value = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Valor Declarado")
    insurance_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Protección SPE / Seguro")
    cod_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Recargo COD")
    tariff_rule = models.ForeignKey(
        'logistics.TariffRule',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='shipments',
        verbose_name="Tarifa Aplicada",
    )
    quoted_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Total del Envío (USD)")
    exchange_rate = models.ForeignKey(
        'logistics.ExchangeRate',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='shipments',
        verbose_name="Tasa BCV Aplicada",
    )
    exchange_rate_value = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        default=Decimal('0.0000'),
        verbose_name="Valor Tasa (Bs./$)",
    )
    quoted_price_bs = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Total del Envío (Bs.)",
    )

    # Routing & Live Tracking (OSRM + PostGIS)
    distance_km = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Distancia (km)")
    estimated_duration_min = models.PositiveIntegerField(default=0, verbose_name="Duración Estimada (min)")
    remaining_distance_km = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), verbose_name="Distancia Restante (km)")
    remaining_eta_min = models.PositiveIntegerField(default=0, verbose_name="ETA Restante (min)")
    eta_timestamp = models.DateTimeField(null=True, blank=True, verbose_name="Hora Estimada de Llegada (ETA)")
    route_geometry = models.LineStringField(srid=4326, null=True, blank=True, verbose_name="Geometría de Ruta (OSRM)")
    current_location = models.PointField(srid=4326, geography=True, null=True, blank=True, verbose_name="Ubicación Actual del Paquete")

    # Operational Assignment
    assigned_driver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_shipments',
        verbose_name="Conductor Asignado",
    )
    assigned_vehicle = models.ForeignKey(
        'logistics.Vehicle',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='shipments',
        verbose_name="Vehículo Asignado",
    )

    # Recipient arrival notification
    recipient_notified_at = models.DateTimeField(null=True, blank=True, verbose_name="Fecha Notificación al Receptor")
    recipient_notified_by = models.ForeignKey(
        'logistics.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notified_shipments',
        verbose_name="Notificado por",
    )
    recipient_notification_note = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Detalle Notificación Receptor",
    )

    # Proof of Delivery (PoD)
    delivered_at = models.DateTimeField(null=True, blank=True, verbose_name="Fecha y Hora de Entrega")
    delivered_by = models.ForeignKey(
        'logistics.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivered_shipments',
        verbose_name="Entregado / Procesado por",
    )
    received_by_name = models.CharField(max_length=150, blank=True, default='', verbose_name="Recibido por")
    third_party_pickup = models.BooleanField(default=False, verbose_name="Retiro por Tercero Autorizado")
    authorized_person_document = models.CharField(
        max_length=50,
        blank=True,
        default='',
        verbose_name="Cédula/RIF Tercero Autorizado",
    )
    authorization_photo = models.ImageField(
        upload_to='deliveries/authorizations/',
        null=True,
        blank=True,
        verbose_name="Foto Autorización + Fotocopia C.I.",
    )
    delivery_notes = models.TextField(blank=True, default='', verbose_name="Observaciones de Entrega")
    proof_photo = models.ImageField(upload_to='deliveries/photos/', null=True, blank=True, verbose_name="Foto de Entrega")
    signature_data = models.TextField(blank=True, default='', verbose_name="Firma Digital (Base64 PNG)")

    history_log = models.TextField(blank=True, default='', verbose_name="Bitácora de Auditoría")

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Envío / Guía"
        verbose_name_plural = "Envíos / Guías"
        ordering = ['-create_date']
        indexes = [
            models.Index(fields=['tenant', 'status', '-create_date']),
            GinIndex(fields=['tracking_code'], name='idx_shipment_code_trgm', opclasses=['gin_trgm_ops']),
            GinIndex(fields=['recipient_name'], name='idx_shipment_recip_trgm', opclasses=['gin_trgm_ops']),
        ]

    @property
    def is_editable(self):
        """
        Strict operational rule: a package can ONLY be modified while still in its initial phase
        ('created' = Registrado en Taquilla, inside the origin office).
        Once assigned, dispatched, in transit, at relay, out for delivery, or delivered, it is LOCKED.
        """
        return self.status == 'created'

    @property
    def active_leg(self):
        """Return the currently open transport leg awaiting warehouse reception, if any."""
        legs = list(self.legs.all())
        for leg in reversed(legs):
            if leg.status in ('in_transit', 'driver_arrived'):
                return leg
        return None

    @property
    def active_invoice(self):
        """Return the latest non-cancelled invoice for this shipment, or the most recent invoice if all cancelled."""
        invs = list(self.invoices.all())
        for inv in invs:
            if inv.state != 'cancel':
                return inv
        return invs[0] if invs else None

    @property
    def origin_lat(self):
        return self.origin_location.y if self.origin_location else None

    @property
    def origin_lng(self):
        return self.origin_location.x if self.origin_location else None

    @property
    def destination_lat(self):
        return self.destination_location.y if self.destination_location else None

    @property
    def destination_lng(self):
        return self.destination_location.x if self.destination_location else None

    @property
    def current_lat(self):
        loc = self.current_location or self.origin_location
        return loc.y if loc else None

    @property
    def current_lng(self):
        loc = self.current_location or self.origin_location
        return loc.x if loc else None

    @property
    def progress_percentage(self):
        mapping = {
            'created': 15,
            'assigned': 30,
            'in_transit': 60,
            'at_relay_branch': 55,
            'at_destination_branch': 85,
            'out_for_delivery': 85,
            'delivered': 100,
            'failed': 85,
            'cancelled': 0,
        }
        if self.status in ('in_transit', 'out_for_delivery') and self.distance_km > 0:
            traveled = max(Decimal('0.00'), self.distance_km - self.remaining_distance_km)
            ratio = float(traveled / self.distance_km)
            return min(98, max(35, int(35 + ratio * 60)))
        return mapping.get(self.status, 0)

    def get_route_coords_latlng(self):
        if self.route_geometry:
            return [[coord[1], coord[0]] for coord in self.route_geometry.coords]
        if self.origin_location and self.destination_location:
            return [
                [self.origin_location.y, self.origin_location.x],
                [self.destination_location.y, self.destination_location.x],
            ]
        return []

    def save(self, *args, **kwargs):
        self.weight_kg = q2(self.weight_kg)
        self.length_cm = q2(self.length_cm)
        self.width_cm = q2(self.width_cm)
        self.height_cm = q2(self.height_cm)
        self.volumetric_weight_kg = q2(self.volumetric_weight_kg)
        self.chargeable_weight_kg = max(self.weight_kg, self.volumetric_weight_kg) if (self.weight_kg > 0 or self.volumetric_weight_kg > 0) else Decimal('0.10')
        self.cubic_feet = q2(self.cubic_feet)
        self.declared_value = q2(self.declared_value)
        self.insurance_fee = q2(self.insurance_fee)
        self.cod_fee = q2(self.cod_fee)
        self.quoted_price = q2(self.quoted_price)
        if not self.exchange_rate_value or self.exchange_rate_value <= 0:
            if self.exchange_rate_id and self.exchange_rate and self.exchange_rate.rate:
                self.exchange_rate_value = Decimal(str(self.exchange_rate.rate)).quantize(Decimal('0.0001'))
            else:
                try:
                    from logistics.services.currency import get_current_usd_rate
                    rate_obj = get_current_usd_rate(auto_sync=False)
                    if rate_obj and rate_obj.rate > 0:
                        self.exchange_rate = rate_obj
                        self.exchange_rate_value = Decimal(str(rate_obj.rate)).quantize(Decimal('0.0001'))
                except Exception:
                    pass
        if self.exchange_rate_value and self.exchange_rate_value > 0:
            self.quoted_price_bs = q2(self.quoted_price * Decimal(str(self.exchange_rate_value)))
        else:
            self.quoted_price_bs = q2(self.quoted_price_bs)
        self.distance_km = q2(self.distance_km)
        self.remaining_distance_km = q2(self.remaining_distance_km)

        if not self.tracking_code and self.tenant_id:
            self.tracking_code = Sequence.allocate_next(
                tenant=self.tenant,
                code='shipment',
                default_prefix=self.tenant.code_prefix or 'EXP',
                include_year=False,
                padding=5,
                name=f"Guías de Envío ({self.tenant.code_prefix})",
            )

        if not self.current_location and self.origin_location:
            self.current_location = Point(self.origin_location.x, self.origin_location.y, srid=4326)

        if not self.current_branch_id and self.status == 'created' and self.origin_branch_id:
            self.current_branch_id = self.origin_branch_id
        elif self.status == 'at_destination_branch' and self.destination_branch_id:
            self.current_branch_id = self.destination_branch_id
        elif self.status == 'delivered':
            self.current_branch_id = None

        if self.status == 'delivered' and not self.delivered_at:
            self.delivered_at = timezone.now()
            self.remaining_distance_km = Decimal('0.00')
            self.remaining_eta_min = 0

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.tracking_code} - {self.recipient_name} ({self.get_status_display()})"
