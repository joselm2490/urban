from decimal import Decimal
from django.contrib.gis.db import models
from django.contrib.gis.geos import Point
from logistics.utils.decimal_utils import q2
from .base import TenantScopedModel


class Branch(TenantScopedModel):
    """
    Agency / Office with PostGIS PointField, Hub & Spoke operational hierarchy,
    Centro de Acopio flag, Venezuelan regional grouping, and service capabilities.

    Ownership modality (`branch_type`):
    - 'own': Sucursal Propia URBAN (company-owned).
    - 'franchise': Sucursal Afiliada (authorized partner connected to URBAN's traceability).

    Operational Hub & Spoke tier (`branch_level`):
    - 'principal': Principal (Hub Nacional / Centro de Acopio Matriz — Caracas).
    - 'primary': Primaria (Centro de Distribución / Centro de Acopio Regional — consolida y reparte a secundarias).
    - 'secondary': Secundaria (Oficina Pequeña / Atención directa al público, vinculada a su parent_hub).
    """

    BRANCH_TYPE_CHOICES = [
        ('own', 'Sucursal Propia'),
        ('franchise', 'Sucursal Afiliada (Agente / Franquicia)'),
    ]

    BRANCH_LEVEL_CHOICES = [
        ('principal', 'Principal'),
        ('primary', 'Primaria'),
        ('secondary', 'Secundaria'),
    ]

    REGION_CHOICES = [
        ('capital', 'Región Capital'),
        ('central', 'Región Central'),
        ('centro_occidental', 'Región Centro Occidental'),
        ('zuliana', 'Región Zuliana'),
        ('los_andes', 'Región Los Andes'),
        ('los_llanos', 'Región Los Llanos'),
        ('nor_oriental', 'Región Nor-Oriental'),
        ('guayana', 'Región Guayana'),
        ('insular', 'Región Insular'),
    ]

    name = models.CharField(max_length=150, verbose_name="Nombre de la Oficina / Sucursal")
    code = models.CharField(max_length=30, blank=True, verbose_name="Código de Agencia")
    branch_type = models.CharField(
        max_length=20,
        choices=BRANCH_TYPE_CHOICES,
        default='own',
        db_index=True,
        verbose_name="Modalidad de Sucursal",
    )
    branch_level = models.CharField(
        max_length=20,
        choices=BRANCH_LEVEL_CHOICES,
        default='secondary',
        db_index=True,
        verbose_name="Nivel Operativo (Hub & Spoke)",
    )
    is_collection_center = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Centro de Acopio",
        help_text="Marca si esta sede recibe, consolida y redistribuye carga troncal hacia otras oficinas.",
    )
    region = models.CharField(
        max_length=30,
        choices=REGION_CHOICES,
        default='capital',
        db_index=True,
        verbose_name="Región Logística",
    )
    parent_hub = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='child_branches',
        verbose_name="Centro de Distribución / Acopio Padre",
        help_text="Para oficinas secundarias: Centro de Distribución (Principal o Primaria) que la abastece.",
    )
    franchise_owner_name = models.CharField(
        max_length=150,
        blank=True,
        default='',
        verbose_name="Titular / Aliado Afiliado",
    )
    franchise_owner_document = models.CharField(
        max_length=50,
        blank=True,
        default='',
        verbose_name="Cédula / RIF del Aliado",
    )
    franchise_commission_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('15.00'),
        verbose_name="Comisión del Aliado (%)",
    )
    franchise_monthly_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Cuota Mensual de Afiliación (USD)",
    )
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

    @classmethod
    def generate_unique_branch_code(cls, tenant=None):
        prefix = (getattr(tenant, 'code_prefix', None) or 'URB').upper()
        base = f"{prefix}-OFC-"
        last_num = 0
        existing = cls.all_objects.filter(code__startswith=base).values_list('code', flat=True)
        for c in existing:
            tail = (c or '').replace(base, '', 1)
            if tail.isdigit():
                last_num = max(last_num, int(tail))
        seq = last_num + 1
        while True:
            candidate = f"{base}{seq:04d}"
            if not cls.all_objects.filter(tenant=tenant, code=candidate).exists():
                return candidate
            seq += 1

    def save(self, *args, **kwargs):
        if not (self.code or '').strip():
            self.code = self.generate_unique_branch_code(self.tenant)
        else:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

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

    @property
    def is_franchise(self):
        return self.branch_type == 'franchise'

    @property
    def is_principal(self):
        return self.branch_level == 'principal'

    @property
    def is_primary(self):
        return self.branch_level == 'primary'

    @property
    def is_secondary(self):
        return self.branch_level == 'secondary'

    @property
    def level_short_label(self):
        return {
            'principal': 'Principal',
            'primary': 'Distribuidor',
            'secondary': 'Secundaria',
        }.get(self.branch_level, 'Secundaria')

    @property
    def select_display(self):
        return f"{self.city} — {self.name} [{self.level_short_label}]"

    SECONDARY_DIRECT_MAX_KM = Decimal('60.00')
    DEST_HUB_NEARBY_MAX_KM = Decimal('50.00')

    def distance_to_branch_km(self, other_branch):
        """Compute geodesic distance in km between two branches using PostGIS geography."""
        if not other_branch or not self.location or not other_branch.location:
            return None
        if self.id and other_branch.id and self.id == other_branch.id:
            return Decimal('0.00')
        from django.contrib.gis.db.models.functions import Distance
        if other_branch.pk:
            row = (
                Branch.all_objects.filter(pk=other_branch.pk)
                .annotate(dist=Distance('location', self.location))
                .first()
            )
            if row and getattr(row, 'dist', None) is not None:
                return q2(Decimal(str(row.dist.km)))
        # Fallback: Haversine in km
        import math
        lat1, lon1 = math.radians(self.latitude), math.radians(self.longitude)
        lat2, lon2 = math.radians(other_branch.latitude), math.radians(other_branch.longitude)
        dlat, dlon = lat2 - lat1, lon2 - lon1
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        return q2(Decimal(str(6371.0 * 2 * math.asin(math.sqrt(a)))))

    def find_nearest_distribution_center(self, max_km=None, exclude_ids=None):
        """Find nearest active Centro de Acopio y Distribución (Principal or Primaria) via PostGIS."""
        if not self.location:
            return None, None
        from django.contrib.gis.db.models.functions import Distance
        qs = Branch.all_objects.filter(
            tenant_id=self.tenant_id,
            active=True,
            branch_level__in=['principal', 'primary'],
        )
        if exclude_ids:
            qs = qs.exclude(pk__in=exclude_ids)
        nearest = qs.annotate(dist=Distance('location', self.location)).order_by('dist').first()
        if not nearest or getattr(nearest, 'dist', None) is None:
            return None, None
        dist_km = q2(Decimal(str(nearest.dist.km)))
        if max_km is not None and dist_km > Decimal(str(max_km)):
            return None, dist_km
        return nearest, dist_km

    def evaluate_hub_and_spoke_route(self, destination_branch):
        """
        Hub & Spoke routing rules:
        1. Secundaria -> Secundaria:
           - ONLY allowed directly if BOTH are in the SAME state AND distance <= 60 km.
           - If same state AND distance > 60 km (e.g. Maracay -> San Casimiro): NOT viable direct;
             find the nearest Centro de Acopio (Principal/Primaria) within <= 50 km of the destination
             (falling back to origin's parent_hub / nearest Centro de Acopio).
           - If same state AND distance <= 60 km, STILL check if there is a Centro de Acopio
             strictly closer to the destination (<= 50 km and closer than direct) — if so, route via it.
           - If DIFFERENT state: NEVER direct; route to origin's parent_hub (or nearest Centro de Acopio).
        2. Principal / Primaria (Centro de Acopio y Distribución):
           - If destination is one of its child_branches -> direct (regional delivery).
           - If destination has a different parent_hub -> trunk hop to destination's parent_hub.
           - Otherwise direct (Hub-to-Hub trunk).
        """
        if not destination_branch or destination_branch.id == self.id:
            return {
                'next_hop': None,
                'is_direct': True,
                'direct_allowed': True,
                'distance_km': Decimal('0.00'),
                'reason': 'El paquete ya se encuentra en la oficina de destino.',
            }

        dist_km = self.distance_to_branch_km(destination_branch)

        if self.branch_level == 'secondary':
            # If destination itself is a Centro de Acopio (Principal / Primaria)
            if destination_branch.branch_level in ('principal', 'primary'):
                if destination_branch.id == self.parent_hub_id or (dist_km is not None and dist_km <= self.SECONDARY_DIRECT_MAX_KM):
                    return {
                        'next_hop': destination_branch,
                        'is_direct': True,
                        'direct_allowed': True,
                        'distance_km': dist_km,
                        'reason': f"Envío directo al Centro de Acopio {destination_branch.name}.",
                    }
                hub = self.parent_hub or self.find_nearest_distribution_center()[0] or destination_branch
                return {
                    'next_hop': hub,
                    'is_direct': hub.id == destination_branch.id,
                    'direct_allowed': hub.id == destination_branch.id,
                    'distance_km': dist_km,
                    'reason': f"Consolidar primero en Centro de Acopio {hub.name} hacia {destination_branch.name}.",
                }

            same_state = (self.state or '').strip().lower() == (destination_branch.state or '').strip().lower()
            if not same_state:
                hub = self.parent_hub or self.find_nearest_distribution_center()[0]
                return {
                    'next_hop': hub,
                    'is_direct': False,
                    'direct_allowed': False,
                    'distance_km': dist_km,
                    'reason': (
                        f"Destino en otro estado ({destination_branch.state}): "
                        f"las oficinas secundarias consolidan en {hub.name if hub else 'su Centro de Acopio'}."
                    ),
                }

            # Same state: check 60 km limit + nearby Centro de Acopio (<= 50 km of destination)
            dest_hub, dest_hub_km = destination_branch.find_nearest_distribution_center(
                max_km=self.DEST_HUB_NEARBY_MAX_KM
            )
            if dist_km is not None and dist_km > self.SECONDARY_DIRECT_MAX_KM:
                chosen_hub = dest_hub or self.parent_hub or self.find_nearest_distribution_center()[0]
                if dest_hub:
                    reason = (
                        f"Mismo estado pero distancia {dist_km} km (> 60 km): "
                        f"se envía al Centro de Acopio {dest_hub.name} (a {dest_hub_km} km del destino) para su distribución."
                    )
                else:
                    reason = (
                        f"Mismo estado pero distancia {dist_km} km (> 60 km): "
                        f"se consolida en Centro de Acopio {chosen_hub.name if chosen_hub else 'regional'}."
                    )
                return {
                    'next_hop': chosen_hub,
                    'is_direct': False,
                    'direct_allowed': False,
                    'distance_km': dist_km,
                    'reason': reason,
                }

            # Same state AND <= 60 km: if a Centro de Acopio is nearby (<= 50 km of destination & closer than direct), route via it
            if dest_hub and dist_km is not None and dest_hub_km is not None and dest_hub_km < dist_km:
                return {
                    'next_hop': dest_hub,
                    'is_direct': False,
                    'direct_allowed': True,
                    'distance_km': dist_km,
                    'reason': (
                        f"Centro de Acopio cercano ({dest_hub.name}, a {dest_hub_km} km del destino): "
                        f"se recomienda despachar allí para distribución final."
                    ),
                }

            return {
                'next_hop': destination_branch,
                'is_direct': True,
                'direct_allowed': True,
                'distance_km': dist_km,
                'reason': f"Envío directo permitido en el mismo estado ({dist_km} km ≤ 60 km).",
            }

        # Principal or Primaria (Centro de Acopio y Distribución)
        if destination_branch.parent_hub_id == self.id:
            return {
                'next_hop': destination_branch,
                'is_direct': True,
                'direct_allowed': True,
                'distance_km': dist_km,
                'reason': f"Distribución regional directa a oficina secundaria {destination_branch.name}.",
            }
        if destination_branch.parent_hub_id and destination_branch.parent_hub_id != self.id:
            return {
                'next_hop': destination_branch.parent_hub,
                'is_direct': False,
                'direct_allowed': True,
                'distance_km': dist_km,
                'reason': f"Ruta troncal hacia Centro de Acopio destino {destination_branch.parent_hub.name}.",
            }
        return {
            'next_hop': destination_branch,
            'is_direct': True,
            'direct_allowed': True,
            'distance_km': dist_km,
            'reason': f"Ruta troncal directa hacia {destination_branch.name}.",
        }

    def get_recommended_next_hop(self, destination_branch):
        """Return the optimal next-hop Branch under Hub & Spoke + 60km/50km rules."""
        return self.evaluate_hub_and_spoke_route(destination_branch)['next_hop']

    def validate_dispatch_target(self, target_branch):
        """
        Enforce dispatch rule for Secondary offices:
        A Secondary office may ONLY dispatch directly to:
        - A Centro de Acopio y Distribución (Principal or Primaria), OR
        - Another Secondary office in the SAME state within <= 60 km.
        """
        if not target_branch or self.branch_level != 'secondary':
            return True, None
        if target_branch.branch_level in ('principal', 'primary'):
            return True, None
        same_state = (self.state or '').strip().lower() == (target_branch.state or '').strip().lower()
        if not same_state:
            hub = self.parent_hub or self.find_nearest_distribution_center()[0]
            hub_lbl = f"{hub.name} ({hub.code})" if hub else "tu Centro de Acopio"
            return False, (
                f"Las oficinas secundarias solo pueden enviar directo dentro del mismo estado. "
                f"Despacha primero al Centro de Acopio {hub_lbl}."
            )
        dist_km = self.distance_to_branch_km(target_branch)
        if dist_km is not None and dist_km > self.SECONDARY_DIRECT_MAX_KM:
            dest_hub, dest_hub_km = target_branch.find_nearest_distribution_center(
                max_km=self.DEST_HUB_NEARBY_MAX_KM
            )
            chosen = dest_hub or self.parent_hub or self.find_nearest_distribution_center()[0]
            hub_lbl = f"{chosen.name} ({chosen.code})" if chosen else "un Centro de Acopio"
            extra = f" (a {dest_hub_km} km del destino)" if dest_hub else ""
            return False, (
                f"Envío directo no viable: {target_branch.name} está a {dist_km} km (> 60 km aunque es el mismo estado). "
                f"Despacha al Centro de Acopio {hub_lbl}{extra} para su distribución."
            )
        return True, None

    def set_coordinates(self, lat, lng):
        self.location = Point(float(lng), float(lat), srid=4326)

    def save(self, *args, **kwargs):
        self.franchise_commission_pct = q2(self.franchise_commission_pct)
        self.franchise_monthly_fee = q2(self.franchise_monthly_fee)
        if self.branch_level == 'principal':
            self.is_hub = True
            self.is_collection_center = True
            self.parent_hub = None
        elif self.branch_level == 'primary':
            self.is_hub = False
            self.is_collection_center = True
        else:
            self.branch_level = 'secondary'
            self.is_hub = False
            self.is_collection_center = False
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.city} - {self.code})"
