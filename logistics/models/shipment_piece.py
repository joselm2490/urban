from decimal import Decimal
from django.conf import settings
from django.db import models
from logistics.utils.decimal_utils import q2
from .base import TenantScopedModel


class ShipmentPiece(TenantScopedModel):
    """
    Individual physical parcel/piece belonging to a Shipment (e.g. Piece #1: 1.00 kg, Piece #2: 3.00 kg).
    Enables summing individual piece weights for billing AND per-piece custody tracking so if one
    piece goes missing or arrives damaged at a warehouse, the exact piece & weight are identified.
    """

    STATUS_CHOICES = [
        ('registered', 'Registrado en Origen'),
        ('loaded', 'Cargado en Unidad'),
        ('in_transit', 'En Tránsito'),
        ('at_relay', 'En Centro de Relevo'),
        ('at_destination', 'En Oficina Destino'),
        ('received_ok', 'Recibido Conforme'),
        ('received_observation', 'Recibido con Observación'),
        ('missing', 'Extraviado / Faltante'),
        ('damaged_rejected', 'Rechazado por Daño'),
        ('delivered', 'Entregado al Titular'),
    ]

    PIECE_TYPE_CHOICES = [
        ('merchandise', 'Paquete / Mercancía'),
        ('document', 'Sobre / Documento'),
    ]

    shipment = models.ForeignKey(
        'logistics.Shipment',
        on_delete=models.CASCADE,
        related_name='pieces',
        verbose_name="Guía / Envío",
    )
    piece_number = models.PositiveIntegerField(default=1, verbose_name="N° de Pieza")
    piece_type = models.CharField(
        max_length=20,
        choices=PIECE_TYPE_CHOICES,
        default='merchandise',
        verbose_name="Tipo de Pieza",
    )
    piece_code = models.CharField(
        max_length=60,
        unique=True,
        blank=True,
        verbose_name="Código de Pieza",
    )
    weight_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('1.00'),
        verbose_name="Peso de la Pieza (kg)",
    )
    declared_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('10.00'),
        verbose_name="Valor Declarado (USD)",
    )
    description = models.CharField(
        max_length=180,
        blank=True,
        default='',
        verbose_name="Descripción / Etiqueta",
    )
    status = models.CharField(
        max_length=25,
        choices=STATUS_CHOICES,
        default='registered',
        db_index=True,
        verbose_name="Estado de la Pieza",
    )
    current_branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='custody_pieces',
        verbose_name="Sucursal Actual",
    )
    last_inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inspected_pieces',
        verbose_name="Último Depositario",
    )
    last_inspected_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Fecha Última Revisión",
    )
    inspection_notes = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Observación de Revisión",
    )

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Pieza / Bulto de Envío"
        verbose_name_plural = "Piezas / Bultos de Envío"
        ordering = ['piece_number', 'id']
        indexes = [
            models.Index(fields=['shipment', 'piece_number']),
            models.Index(fields=['tenant', 'status']),
        ]

    def save(self, *args, **kwargs):
        self.weight_kg = q2(self.weight_kg)
        if not self.piece_code and self.shipment_id and self.shipment.tracking_code:
            self.piece_code = f"{self.shipment.tracking_code}-P{self.piece_number}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.piece_code or f'P{self.piece_number}'} ({self.weight_kg} kg — {self.get_status_display()})"
