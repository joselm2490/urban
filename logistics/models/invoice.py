import re
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone
from logistics.utils.decimal_utils import q2
from .base import TenantManager, TenantScopedModel
from .sequence import Sequence


class NoDeleteInvoiceQuerySet(models.QuerySet):
    """Fiscal safeguard: invoices can NEVER be bulk-deleted; they must be annulled."""

    def delete(self):
        raise PermissionDenied(
            "Las facturas fiscales no pueden eliminarse. Debes anularlas para conservar la trazabilidad."
        )


class NoDeleteInvoiceManager(TenantManager):
    def get_queryset(self):
        qs = NoDeleteInvoiceQuerySet(self.model, using=self._db)
        from logistics.middleware import get_current_tenant
        tenant = get_current_tenant()
        if tenant is not None:
            return qs.filter(tenant=tenant)
        return qs


class NoDeleteAllInvoiceManager(models.Manager):
    def get_queryset(self):
        return NoDeleteInvoiceQuerySet(self.model, using=self._db)


class Invoice(TenantScopedModel):
    """
    Venezuelan Fiscal Invoice linked to a Shipment.
    - Sequential invoice_number (FAC-000001) and control_number (00-000001) per tenant.
    - CANNOT be deleted (hard-blocked at model & queryset level); can ONLY be annulled ('cancel') with mandatory reason.
    - Every creation, edit, payment, annulment, and reissue is recorded in InvoiceAuditLog + history_invoice.
    """

    STATE_CHOICES = [
        ('draft', 'Pendiente de Pago'),
        ('paid', 'Pagada'),
        ('cancel', 'Anulada'),
    ]

    DOCUMENT_TYPE_CHOICES = [
        ('invoice', 'Factura Fiscal'),
        ('credit_note', 'Nota de Crédito'),
    ]

    PAYMENT_METHOD_CHOICES = [
        ('bolivares_transfer', 'Transferencia Bancaria (Bs.)'),
        ('pago_movil', 'Pago Móvil (Bs.)'),
        ('punto_venta', 'Punto de Venta (Bs.)'),
        ('bolivares_cash', 'Efectivo Bolívares (Bs.)'),
        ('usd_cash', 'Divisas en Efectivo (USD$ — Aplica IGTF 3%)'),
    ]

    IGTF_RATE_PCT = Decimal('3.00')

    document_type = models.CharField(
        max_length=20,
        choices=DOCUMENT_TYPE_CHOICES,
        default='invoice',
        verbose_name="Tipo de Documento",
    )
    invoice_number = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        verbose_name="Número de Factura",
    )
    control_number = models.CharField(
        max_length=50,
        blank=True,
        default='',
        db_index=True,
        verbose_name="Número de Control",
    )
    state = models.CharField(
        max_length=20,
        choices=STATE_CHOICES,
        default='paid',
        db_index=True,
        verbose_name="Estado de la Factura",
    )
    shipment = models.ForeignKey(
        'logistics.Shipment',
        on_delete=models.PROTECT,
        related_name='invoices',
        verbose_name="Envío / Guía Asociada",
    )
    branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoices',
        verbose_name="Sucursal Emisora",
    )
    affected_invoice = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='replacement_invoices',
        verbose_name="Factura Afectada / Anulada",
    )

    # Fiscal Client Snapshot (editable with full audit trail)
    client_name = models.CharField(max_length=180, verbose_name="Nombre / Titular Facturado")
    client_document = models.CharField(max_length=50, blank=True, default='', db_index=True, verbose_name="Cédula / RIF")
    client_phone = models.CharField(max_length=50, blank=True, default='', verbose_name="Teléfono")
    client_address = models.CharField(max_length=300, blank=True, default='', verbose_name="Dirección Fiscal")

    payment_modality = models.CharField(max_length=20, default='prepaid', verbose_name="Modalidad")
    payment_method = models.CharField(
        max_length=30,
        choices=PAYMENT_METHOD_CHOICES,
        default='pago_movil',
        verbose_name="Método de Pago",
    )

    # Weight & Zone Snapshot
    weight_kg = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1.00'), verbose_name="Peso (kg)")
    zone_label = models.CharField(max_length=120, blank=True, default='', verbose_name="Zona Tarifaria")
    weight_bracket_label = models.CharField(max_length=80, blank=True, default='', verbose_name="Franja de Peso")

    # Exact Fiscal Breakdown (USD + Bs. at BCV rate)
    exchange_rate = models.ForeignKey(
        'logistics.ExchangeRate',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoices',
        verbose_name="Tasa BCV",
    )
    exchange_rate_value = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal('1.0000'), verbose_name="Tasa BCV (Bs./$)")
    exchange_rate_date = models.CharField(max_length=20, blank=True, default='', verbose_name="Fecha Tasa BCV")

    freight_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Flete (USD)")
    freight_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="Flete (Bs.)")

    insurance_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Protección (USD)")
    insurance_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="Protección (Bs.)")

    subtotal_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Base Imponible / Subtotal (USD)")
    subtotal_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="Base Imponible / Subtotal (Bs.)")

    iva_rate_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('16.00'), verbose_name="Alícuota IVA (%)")
    iva_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="IVA 16% (USD)")
    iva_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="IVA 16% (Bs.)")

    postal_stamp_rate_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('8.00'), verbose_name="Alícuota FPO (%)")
    postal_stamp_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Franqueo Postal (USD)")
    postal_stamp_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="Franqueo Postal (Bs.)")

    igtf_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="IGTF 3% (USD)")
    igtf_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="IGTF 3% (Bs.)")

    total_usd = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Total Factura (USD)")
    total_bs = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'), verbose_name="Total Factura (Bs.)")

    # Payment & Annulment Audit Fields
    paid_at = models.DateTimeField(null=True, blank=True, verbose_name="Fecha y Hora de Pago")
    cancelled_at = models.DateTimeField(null=True, blank=True, verbose_name="Fecha y Hora de Anulación")
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cancelled_invoices',
        verbose_name="Anulada por",
    )
    cancellation_reason = models.TextField(blank=True, default='', verbose_name="Motivo de Anulación")
    notes = models.TextField(blank=True, default='', verbose_name="Observaciones")
    history_invoice = models.TextField(blank=True, default='', verbose_name="Historial de Trazabilidad")

    objects = NoDeleteInvoiceManager()
    all_objects = NoDeleteAllInvoiceManager()

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Factura Fiscal"
        verbose_name_plural = "Facturas Fiscales"
        ordering = ['-create_date']
        indexes = [
            models.Index(fields=['tenant', 'state', '-create_date']),
            models.Index(fields=['tenant', 'branch', '-create_date']),
        ]

    @property
    def is_cancelled(self):
        return self.state == 'cancel'

    @property
    def is_locked_by_route(self):
        """Paid/prepaid invoices cannot be edited or annulled once the shipment leaves 'created'."""
        return bool(
            self.shipment_id
            and self.shipment.status != 'created'
            and (self.state == 'paid' or self.shipment.payment_modality == 'prepaid')
        )

    @property
    def can_edit(self):
        return self.state != 'cancel' and not self.is_locked_by_route

    @property
    def can_cancel(self):
        return self.state != 'cancel' and not self.is_locked_by_route

    @property
    def paid_amount_bs(self):
        """Total amount paid in Bs. across recorded InvoicePayment rows (or full total for legacy paid invoices)."""
        if hasattr(self, '_prefetched_objects_cache') and 'payments' in self._prefetched_objects_cache:
            total = sum((p.amount_bs for p in self._prefetched_objects_cache['payments']), Decimal('0.00'))
        else:
            total = self.payments.aggregate(total=models.Sum('amount_bs'))['total'] or Decimal('0.00')
        if total == Decimal('0.00') and self.state == 'paid':
            return q2(self.total_bs)
        return q2(total)

    @property
    def paid_amount_usd(self):
        """Total amount paid in USD across recorded InvoicePayment rows (or full total for legacy paid invoices)."""
        if hasattr(self, '_prefetched_objects_cache') and 'payments' in self._prefetched_objects_cache:
            total = sum((p.amount_usd for p in self._prefetched_objects_cache['payments']), Decimal('0.00'))
        else:
            total = self.payments.aggregate(total=models.Sum('amount_usd'))['total'] or Decimal('0.00')
        if total == Decimal('0.00') and self.state == 'paid':
            return q2(self.total_usd)
        return q2(total)

    @property
    def residual_bs(self):
        """Remaining unpaid balance in Bs."""
        if self.state == 'cancel':
            return Decimal('0.00')
        rem = q2(self.total_bs - self.paid_amount_bs)
        return rem if rem > Decimal('0.00') else Decimal('0.00')

    @property
    def residual_usd(self):
        """Remaining unpaid balance in USD."""
        if self.state == 'cancel':
            return Decimal('0.00')
        rem = q2(self.total_usd - self.paid_amount_usd)
        return rem if rem > Decimal('0.00') else Decimal('0.00')

    def recalculate_igtf_and_totals(self):
        """Recompute IGTF (3% for foreign-currency cash) and final USD/Bs. totals."""
        base_total_usd = q2(self.subtotal_usd + self.iva_usd + self.postal_stamp_usd)
        base_total_bs = q2(self.subtotal_bs + self.iva_bs + self.postal_stamp_bs)
        if self.payment_method == 'usd_cash':
            self.igtf_usd = q2(base_total_usd * (self.IGTF_RATE_PCT / Decimal('100.00')))
            self.igtf_bs = q2(base_total_bs * (self.IGTF_RATE_PCT / Decimal('100.00')))
        else:
            self.igtf_usd = Decimal('0.00')
            self.igtf_bs = Decimal('0.00')
        self.total_usd = q2(base_total_usd + self.igtf_usd)
        self.total_bs = q2(base_total_bs + self.igtf_bs)

    def append_history(self, action_verb, user, details=None):
        """Append standardized timestamped traceability line (matching municipal-management format)."""
        ts = timezone.localtime().strftime('%d/%m/%Y %H:%M')
        if user and getattr(user, 'is_authenticated', False):
            who = user.display_name if hasattr(user, 'display_name') else user.username
        else:
            who = 'Sistema'
        lines = [f"[{ts}] {action_verb} por {who}"]
        if details:
            for item in details:
                lines.append(f"  • {item}")
        entry = "\n".join(lines)
        if (self.history_invoice or '').strip():
            self.history_invoice = f"{self.history_invoice.strip()}\n\n{entry}"
        else:
            self.history_invoice = entry

    def delete(self, *args, **kwargs):
        raise PermissionDenied(
            "Las facturas fiscales no pueden eliminarse. Debes anularlas para conservar la trazabilidad."
        )

    def save(self, *args, **kwargs):
        if not self.invoice_number and self.tenant_id:
            seq_code = 'credit_note' if self.document_type == 'credit_note' else 'invoice'
            default_prefix = 'NC' if seq_code == 'credit_note' else 'FAC'
            self.invoice_number = Sequence.allocate_next(
                tenant=self.tenant,
                code=seq_code,
                default_prefix=default_prefix,
                include_year=False,
                padding=6,
                name=f"Facturas Fiscales ({self.tenant.code_prefix})",
            )
        if not self.control_number and self.tenant_id:
            self.control_number = Sequence.allocate_next(
                tenant=self.tenant,
                code='invoice_control',
                default_prefix='00',
                include_year=False,
                padding=6,
                name=f"Números de Control ({self.tenant.code_prefix})",
            )

        if self.state == 'paid' and not self.paid_at:
            self.paid_at = timezone.now()

        self.recalculate_igtf_and_totals()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.invoice_number} — {self.client_name} ({self.get_state_display()})"


class InvoiceAuditLog(TenantScopedModel):
    """Immutable per-action audit log tracking every creation, edit, payment, annulment, and reissue."""

    ACTION_CHOICES = [
        ('created', 'Emisión de Factura'),
        ('edited', 'Modificación de Datos'),
        ('synced_shipment', 'Actualización desde Paquete'),
        ('partial_payment', 'Abono / Pago Parcial'),
        ('paid', 'Registro de Pago'),
        ('cancelled', 'Anulación de Factura'),
        ('reissued', 'Reemisión por Anulación'),
    ]

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='audit_logs',
        verbose_name="Factura",
    )
    action = models.CharField(max_length=30, choices=ACTION_CHOICES, db_index=True, verbose_name="Acción")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoice_audit_logs',
        verbose_name="Usuario Responsable",
    )
    actor_name = models.CharField(max_length=150, default='Sistema', verbose_name="Nombre Responsable")
    reason = models.TextField(blank=True, default='', verbose_name="Motivo / Justificación")
    changes_json = models.JSONField(default=dict, blank=True, verbose_name="Detalle de Cambios (Antes / Después)")
    summary = models.TextField(blank=True, default='', verbose_name="Resumen")

    objects = NoDeleteInvoiceManager()
    all_objects = NoDeleteAllInvoiceManager()

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Registro de Trazabilidad de Factura"
        verbose_name_plural = "Trazabilidad de Facturas"
        ordering = ['create_date', 'id']

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Los registros de trazabilidad fiscal son inmutables y no pueden eliminarse.")

    def __str__(self):
        return f"{self.invoice.invoice_number} • {self.get_action_display()} ({self.actor_name})"


class InvoicePayment(TenantScopedModel):
    """
    Individual payment line (abono or full settlement) applied to an Invoice.
    Supports split/multi-method payments and partial payments (abonos) with reference validation.
    """

    ELECTRONIC_METHODS = ('bolivares_transfer', 'pago_movil', 'punto_venta')
    CASH_METHODS = ('bolivares_cash', 'usd_cash')

    BANK_CHOICES = [
        'Banesco',
        'Banco de Venezuela',
        'Banco Mercantil',
        'BBVA Provincial',
        'Banco Nacional de Crédito (BNC)',
        'Bancamiga',
        'Banco Exterior',
        'Banco Fondo Común (BFC)',
        'Banplus',
        'Banco Plaza',
        'Banco Activo',
        'Banco del Tesoro',
        'Banco Bicentenario',
        '100% Banco',
        'Mi Banco',
    ]

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='payments',
        verbose_name="Factura",
    )
    payment_method = models.CharField(
        max_length=30,
        choices=Invoice.PAYMENT_METHOD_CHOICES,
        verbose_name="Método de Pago",
    )
    bank_name = models.CharField(
        max_length=120,
        blank=True,
        default='',
        verbose_name="Banco Destino",
    )
    reference = models.CharField(
        max_length=30,
        blank=True,
        default='',
        db_index=True,
        verbose_name="Referencia / Nro. Operación",
    )
    payment_date = models.DateField(
        default=timezone.localdate,
        verbose_name="Fecha de Pago",
    )
    amount_bs = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Monto Cobrado (Bs.)",
    )
    amount_usd = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Equivalente (USD)",
    )
    notes = models.TextField(blank=True, default='', verbose_name="Observación")

    objects = NoDeleteInvoiceManager()
    all_objects = NoDeleteAllInvoiceManager()

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Pago / Abono de Factura"
        verbose_name_plural = "Pagos y Abonos de Facturas"
        ordering = ['payment_date', 'id']
        indexes = [
            models.Index(fields=['tenant', 'reference']),
            models.Index(fields=['invoice', 'id']),
        ]

    @classmethod
    def method_requires_bank(cls, payment_method):
        return payment_method in cls.ELECTRONIC_METHODS

    @classmethod
    def validate_reference_format(cls, payment_method, reference):
        """
        Validate reference format matching municipal-management rules:
        - Cash methods: mandatory, 1-16 alphanumeric chars (letters and/or numbers).
        - Electronic methods: mandatory, 6-20 numeric digits.
        """
        ref = (reference or '').strip()
        if payment_method in cls.CASH_METHODS:
            if not ref or not re.match(r'^[a-zA-Z0-9]{1,16}$', ref):
                raise ValueError(
                    "Para pagos en efectivo, la referencia debe ser alfanumérica y de hasta 16 caracteres."
                )
            return ref
        if not ref or not re.match(r'^\d{6,20}$', ref):
            raise ValueError(
                "La referencia bancaria debe ser numérica y tener entre 6 y 20 dígitos."
            )
        return ref

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Los registros de pago fiscales son inmutables y no pueden eliminarse.")

    def __str__(self):
        return f"{self.invoice.invoice_number} • {self.get_payment_method_display()} • Bs. {self.amount_bs:.2f}"
