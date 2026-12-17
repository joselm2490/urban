from datetime import date
from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from logistics.models import Invoice, InvoiceAuditLog, InvoicePayment
from logistics.services.pricing import quote_shipment
from logistics.utils.decimal_utils import q2


FIELD_LABELS = {
    'client_name': 'Titular Facturado',
    'client_document': 'Cédula / RIF',
    'client_phone': 'Teléfono',
    'client_address': 'Dirección Fiscal',
    'payment_method': 'Método de Pago',
    'payment_modality': 'Modalidad de Pago',
    'notes': 'Observaciones',
    'weight_kg': 'Peso (kg)',
    'subtotal_usd': 'Base Imponible (USD)',
    'iva_usd': 'IVA 16% (USD)',
    'postal_stamp_usd': 'Franqueo Postal (USD)',
    'igtf_usd': 'IGTF 3% (USD)',
    'total_usd': 'Total Factura (USD)',
    'total_bs': 'Total Factura (Bs.)',
    'state': 'Estado',
}


def _actor_label(user):
    if user and getattr(user, 'is_authenticated', False):
        return user.display_name if hasattr(user, 'display_name') else user.username
    return 'Sistema'


def _fmt_val(field, val):
    if field == 'payment_method':
        return dict(Invoice.PAYMENT_METHOD_CHOICES).get(val, str(val or ''))
    if field == 'state':
        return dict(Invoice.STATE_CHOICES).get(val, str(val or ''))
    if field == 'payment_modality':
        return 'Cobro en Destino (COD)' if val == 'cod' else 'Prepagado (Contado)'
    if isinstance(val, Decimal):
        return f"{val:.2f}"
    return str(val or '—')


def _compute_quote_for_shipment(shipment):
    return quote_shipment(
        tenant=shipment.tenant,
        origin_lat=shipment.origin_lat or 10.4806,
        origin_lng=shipment.origin_lng or -66.9036,
        dest_lat=shipment.destination_lat or 10.4806,
        dest_lng=shipment.destination_lng or -66.9036,
        weight_kg=shipment.weight_kg,
        service_level=shipment.service_level,
        pieces_count=shipment.pieces_count,
        package_type=shipment.package_type,
        declared_value=shipment.declared_value,
        payment_modality=shipment.payment_modality,
        delivery_modality=shipment.delivery_modality,
        shipping_scope=shipment.shipping_scope,
        origin_branch=shipment.origin_branch,
        dest_branch=shipment.destination_branch,
    )


def _client_snapshot_from_shipment(shipment):
    if shipment.payment_modality == 'cod':
        return {
            'client_name': shipment.recipient_name,
            'client_document': shipment.recipient_document or '',
            'client_phone': shipment.recipient_phone or '',
            'client_address': shipment.destination_address or '',
        }
    return {
        'client_name': shipment.sender_name,
        'client_document': shipment.sender_document or '',
        'client_phone': shipment.sender_phone or '',
        'client_address': shipment.origin_address or '',
    }


@transaction.atomic
def create_invoice_for_shipment(
    shipment,
    quote=None,
    user=None,
    payment_method='pago_movil',
    affected_invoice=None,
    reason='',
    force_draft=False,
):
    """
    Create a sequential Venezuelan Fiscal Invoice for a Shipment and record its initial audit log.
    - Prepaid shipments emit as 'paid' (facturado al remitente).
    - COD shipments emit as 'draft' (Pendiente de Pago, facturado al destinatario) unless already delivered.
    """
    if quote is None:
        quote = _compute_quote_for_shipment(shipment)

    valid_methods = {code for code, _ in Invoice.PAYMENT_METHOD_CHOICES}
    if payment_method not in valid_methods:
        payment_method = 'pago_movil'

    snap = _client_snapshot_from_shipment(shipment)
    if force_draft:
        initial_state = 'draft'
    else:
        initial_state = 'paid' if (shipment.payment_modality == 'prepaid' or shipment.status == 'delivered') else 'draft'

    branch = shipment.origin_branch or (getattr(user, 'branch', None) if user else None)
    rate_obj = quote.get('exchange_rate_obj') or shipment.exchange_rate
    rate_val = Decimal(str(quote.get('exchange_rate_value') or shipment.exchange_rate_value or Decimal('1.0000')))
    rate_date = quote.get('exchange_rate_date') or (
        rate_obj.rate_date.strftime('%d/%m/%Y') if rate_obj else ''
    )

    invoice = Invoice(
        tenant=shipment.tenant,
        shipment=shipment,
        branch=branch,
        affected_invoice=affected_invoice,
        state=initial_state,
        client_name=snap['client_name'],
        client_document=snap['client_document'],
        client_phone=snap['client_phone'],
        client_address=snap['client_address'],
        payment_modality=shipment.payment_modality,
        payment_method=payment_method,
        weight_kg=q2(quote.get('weight_kg', shipment.weight_kg)),
        zone_label=quote.get('zone_label', ''),
        weight_bracket_label=quote.get('weight_bracket_label', ''),
        exchange_rate=rate_obj,
        exchange_rate_value=rate_val.quantize(Decimal('0.0001')),
        exchange_rate_date=rate_date,
        freight_usd=q2(quote.get('freight_total', Decimal('0.00'))),
        freight_bs=q2(quote.get('freight_total_bs', Decimal('0.00'))),
        insurance_usd=q2(quote.get('insurance_fee', Decimal('0.00'))),
        insurance_bs=q2(quote.get('insurance_fee_bs', Decimal('0.00'))),
        subtotal_usd=q2(quote.get('subtotal', Decimal('0.00'))),
        subtotal_bs=q2(quote.get('subtotal_bs', Decimal('0.00'))),
        iva_rate_pct=q2(quote.get('iva_rate_pct', Decimal('16.00'))),
        iva_usd=q2(quote.get('iva_fee', Decimal('0.00'))),
        iva_bs=q2(quote.get('iva_fee_bs', Decimal('0.00'))),
        postal_stamp_rate_pct=q2(quote.get('postal_stamp_rate_pct', Decimal('0.00'))),
        postal_stamp_usd=q2(quote.get('postal_stamp_fee', Decimal('0.00'))),
        postal_stamp_bs=q2(quote.get('postal_stamp_fee_bs', Decimal('0.00'))),
        create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        write_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )
    invoice.recalculate_igtf_and_totals()

    action_code = 'reissued' if affected_invoice else 'created'
    verb = 'Reemisión de Factura Fiscal' if affected_invoice else 'Emisión de Factura Fiscal'
    details = [
        f"Guía asociada: {shipment.tracking_code}",
        f"Titular facturado: {invoice.client_name} ({invoice.client_document or 'Sin C.I./RIF'})",
        f"Estado inicial: {invoice.get_state_display()} • Método: {invoice.get_payment_method_display()}",
        f"Total facturado: ${invoice.total_usd:.2f} (Bs. {invoice.total_bs:.2f})",
    ]
    if affected_invoice:
        details.insert(0, f"Reemplaza a factura anulada: {affected_invoice.invoice_number}")
    if reason:
        details.append(f"Motivo: {reason.strip()}")

    invoice.append_history(verb, user, details)
    invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=invoice.tenant,
        invoice=invoice,
        action=action_code,
        actor=user if (user and getattr(user, 'is_authenticated', False)) else None,
        actor_name=_actor_label(user),
        reason=reason.strip() or (
            f"Reemisión de factura tras anulación de {affected_invoice.invoice_number}"
            if affected_invoice
            else f"Generación automática al registrar guía {shipment.tracking_code}"
        ),
        changes_json={
            'invoice_number': {'old': None, 'new': invoice.invoice_number},
            'control_number': {'old': None, 'new': invoice.control_number},
            'state': {'old': None, 'new': invoice.get_state_display()},
            'total_usd': {'old': None, 'new': f"${invoice.total_usd:.2f}"},
            'total_bs': {'old': None, 'new': f"Bs. {invoice.total_bs:.2f}"},
        },
        summary=" | ".join(details),
        create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        write_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )
    return invoice


@transaction.atomic
def update_invoice_with_audit(invoice, data, user, reason):
    """
    Edit fiscal client data, payment method (with dynamic 3% IGTF), or notes on an active invoice.
    Requires a mandatory reason and records exact before/after field diffs in InvoiceAuditLog + history_invoice.
    """
    if invoice.is_cancelled:
        raise ValueError("No se puede modificar una factura que ya fue anulada.")
    if invoice.is_locked_by_route:
        raise ValueError("No se puede modificar una factura pagada en origen una vez que la guía fue asignada a una ruta.")
    clean_reason = (reason or '').strip()
    if not clean_reason:
        raise ValueError("Debes indicar el motivo de la modificación para mantener la trazabilidad fiscal.")

    editable_fields = ['client_name', 'client_document', 'client_phone', 'client_address', 'payment_method', 'notes']
    changes = {}
    detail_lines = []

    old_igtf = invoice.igtf_usd
    old_total_usd = invoice.total_usd
    old_total_bs = invoice.total_bs

    for field in editable_fields:
        if field not in data:
            continue
        new_val = (data.get(field) or '').strip()
        if field == 'client_name' and not new_val:
            raise ValueError("El nombre o titular facturado es obligatorio.")
        if field == 'payment_method' and new_val not in dict(Invoice.PAYMENT_METHOD_CHOICES):
            continue
        old_val = getattr(invoice, field) or ''
        if new_val != old_val:
            label = FIELD_LABELS.get(field, field)
            old_disp = _fmt_val(field, old_val)
            new_disp = _fmt_val(field, new_val)
            changes[field] = {'label': label, 'old': old_disp, 'new': new_disp}
            detail_lines.append(f"{label}: '{old_disp}' → '{new_disp}'")
            setattr(invoice, field, new_val)

    invoice.recalculate_igtf_and_totals()

    if invoice.igtf_usd != old_igtf:
        changes['igtf_usd'] = {'label': FIELD_LABELS['igtf_usd'], 'old': f"${old_igtf:.2f}", 'new': f"${invoice.igtf_usd:.2f}"}
        detail_lines.append(f"IGTF 3%: ${old_igtf:.2f} → ${invoice.igtf_usd:.2f}")
    if invoice.total_usd != old_total_usd:
        changes['total_usd'] = {'label': FIELD_LABELS['total_usd'], 'old': f"${old_total_usd:.2f}", 'new': f"${invoice.total_usd:.2f}"}
        detail_lines.append(f"Total Factura USD: ${old_total_usd:.2f} → ${invoice.total_usd:.2f}")
    if invoice.total_bs != old_total_bs:
        changes['total_bs'] = {'label': FIELD_LABELS['total_bs'], 'old': f"Bs. {old_total_bs:.2f}", 'new': f"Bs. {invoice.total_bs:.2f}"}

    if not changes:
        return invoice, False

    detail_lines.append(f"Motivo: {clean_reason}")
    invoice.append_history('Modificación de Factura', user, detail_lines)
    if user and getattr(user, 'is_authenticated', False):
        invoice.write_by = user
    invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=invoice.tenant,
        invoice=invoice,
        action='edited',
        actor=user if (user and getattr(user, 'is_authenticated', False)) else None,
        actor_name=_actor_label(user),
        reason=clean_reason,
        changes_json=changes,
        summary=" | ".join(detail_lines),
        create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        write_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )
    return invoice, True


@transaction.atomic
def sync_invoice_from_shipment(shipment, quote, user, reason=''):
    """
    Synchronize the active (non-cancelled) invoice when a shipment in 'created' status is modified.
    Records an explicit 'synced_shipment' audit trail entry with exact before/after diffs.
    """
    invoice = shipment.invoices.exclude(state='cancel').order_by('-create_date').first()
    if not invoice:
        return create_invoice_for_shipment(shipment, quote=quote, user=user, reason=reason)

    snap = _client_snapshot_from_shipment(shipment)
    old_values = {
        'client_name': invoice.client_name,
        'client_document': invoice.client_document,
        'client_phone': invoice.client_phone,
        'client_address': invoice.client_address,
        'payment_modality': invoice.payment_modality,
        'weight_kg': invoice.weight_kg,
        'subtotal_usd': invoice.subtotal_usd,
        'iva_usd': invoice.iva_usd,
        'postal_stamp_usd': invoice.postal_stamp_usd,
        'total_usd': invoice.total_usd,
        'total_bs': invoice.total_bs,
        'state': invoice.state,
    }

    invoice.client_name = snap['client_name']
    invoice.client_document = snap['client_document']
    invoice.client_phone = snap['client_phone']
    invoice.client_address = snap['client_address']
    invoice.payment_modality = shipment.payment_modality
    if shipment.payment_modality == 'cod' and shipment.status != 'delivered':
        invoice.state = 'draft'
    elif shipment.payment_modality == 'prepaid' and invoice.state == 'draft':
        invoice.state = 'paid'

    invoice.weight_kg = q2(quote.get('weight_kg', shipment.weight_kg))
    invoice.zone_label = quote.get('zone_label', invoice.zone_label)
    invoice.weight_bracket_label = quote.get('weight_bracket_label', invoice.weight_bracket_label)
    rate_obj = quote.get('exchange_rate_obj') or invoice.exchange_rate
    if rate_obj:
        invoice.exchange_rate = rate_obj
        invoice.exchange_rate_value = Decimal(str(rate_obj.rate)).quantize(Decimal('0.0001'))
        invoice.exchange_rate_date = rate_obj.rate_date.strftime('%d/%m/%Y')
    invoice.freight_usd = q2(quote.get('freight_total', Decimal('0.00')))
    invoice.freight_bs = q2(quote.get('freight_total_bs', Decimal('0.00')))
    invoice.insurance_usd = q2(quote.get('insurance_fee', Decimal('0.00')))
    invoice.insurance_bs = q2(quote.get('insurance_fee_bs', Decimal('0.00')))
    invoice.subtotal_usd = q2(quote.get('subtotal', Decimal('0.00')))
    invoice.subtotal_bs = q2(quote.get('subtotal_bs', Decimal('0.00')))
    invoice.iva_rate_pct = q2(quote.get('iva_rate_pct', Decimal('16.00')))
    invoice.iva_usd = q2(quote.get('iva_fee', Decimal('0.00')))
    invoice.iva_bs = q2(quote.get('iva_fee_bs', Decimal('0.00')))
    invoice.postal_stamp_rate_pct = q2(quote.get('postal_stamp_rate_pct', Decimal('0.00')))
    invoice.postal_stamp_usd = q2(quote.get('postal_stamp_fee', Decimal('0.00')))
    invoice.postal_stamp_bs = q2(quote.get('postal_stamp_fee_bs', Decimal('0.00')))
    invoice.recalculate_igtf_and_totals()

    changes = {}
    detail_lines = []
    for field, old_val in old_values.items():
        new_val = getattr(invoice, field)
        if new_val != old_val:
            label = FIELD_LABELS.get(field, field)
            old_disp = _fmt_val(field, old_val)
            new_disp = _fmt_val(field, new_val)
            changes[field] = {'label': label, 'old': old_disp, 'new': new_disp}
            detail_lines.append(f"{label}: '{old_disp}' → '{new_disp}'")

    if not changes:
        return invoice

    clean_reason = (reason or '').strip() or f"Sincronización automática por edición de guía {shipment.tracking_code}"
    detail_lines.append(f"Motivo: {clean_reason}")
    invoice.append_history(f"Actualización desde Paquete ({shipment.tracking_code})", user, detail_lines)
    if user and getattr(user, 'is_authenticated', False):
        invoice.write_by = user
    invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=invoice.tenant,
        invoice=invoice,
        action='synced_shipment',
        actor=user if (user and getattr(user, 'is_authenticated', False)) else None,
        actor_name=_actor_label(user),
        reason=clean_reason,
        changes_json=changes,
        summary=" | ".join(detail_lines),
        create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        write_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )
    return invoice


@transaction.atomic
def process_invoice_payments(invoice, user, payments_data, note=''):
    """
    Process one or more payment lines (full payment, split multi-method, or partial abono)
    for a draft Invoice, mirroring municipal-management's Procesar Pago logic.
    """
    invoice = Invoice.all_objects.select_for_update().get(pk=invoice.pk)
    if invoice.is_cancelled:
        raise ValueError("No se puede registrar pago sobre una factura anulada.")
    if invoice.state == 'paid':
        raise ValueError("Esta factura ya se encuentra pagada.")
    if not payments_data or not isinstance(payments_data, list):
        raise ValueError("Debe ingresar al menos un pago válido.")

    valid_methods = dict(Invoice.PAYMENT_METHOD_CHOICES)
    has_existing_payments = invoice.payments.exists()
    parsed_items = []
    seen_refs = set()

    for idx, raw in enumerate(payments_data, start=1):
        method = (raw.get('payment_method') or '').strip()
        if method not in valid_methods:
            raise ValueError(f"Línea #{idx}: método de pago inválido.")

        bank_name = (raw.get('bank_name') or '').strip()
        if InvoicePayment.method_requires_bank(method) and not bank_name:
            raise ValueError(f"Línea #{idx}: debe seleccionar el banco destino para {valid_methods[method]}.")
        if not InvoicePayment.method_requires_bank(method):
            bank_name = ''

        ref = InvoicePayment.validate_reference_format(method, raw.get('reference'))
        if ref:
            ref_key = ref.upper()
            if ref_key in seen_refs:
                raise ValueError(f"La referencia '{ref}' está duplicada dentro del mismo pago.")
            seen_refs.add(ref_key)
            if InvoicePayment.objects.filter(reference__iexact=ref).exclude(invoice__state='cancel').exists():
                raise ValueError(f"La referencia '{ref}' ya fue registrada en otro pago.")

        raw_date = (raw.get('payment_date') or '').strip()
        if raw_date:
            try:
                pay_date = date.fromisoformat(raw_date)
            except ValueError as exc:
                raise ValueError(f"Línea #{idx}: fecha de pago inválida.") from exc
        else:
            pay_date = timezone.localdate()

        try:
            amount_bs = q2(Decimal(str(raw.get('amount_bs', '0'))))
        except Exception as exc:
            raise ValueError(f"Línea #{idx}: monto inválido.") from exc
        if amount_bs <= Decimal('0.00'):
            raise ValueError(f"Línea #{idx}: el monto a cobrar debe ser mayor a Bs. 0,00.")

        parsed_items.append({
            'payment_method': method,
            'bank_name': bank_name,
            'reference': ref,
            'payment_date': pay_date,
            'amount_bs': amount_bs,
        })

    old_method = invoice.payment_method
    old_total_usd = invoice.total_usd
    old_total_bs = invoice.total_bs
    changes = {}
    details = []

    # If no prior payments exist and all lines use a single method, sync invoice.payment_method (and 3% IGTF)
    batch_methods = {item['payment_method'] for item in parsed_items}
    if not has_existing_payments and len(batch_methods) == 1:
        single_method = parsed_items[0]['payment_method']
        if single_method != old_method:
            invoice.payment_method = single_method
            invoice.recalculate_igtf_and_totals()
            changes['payment_method'] = {
                'label': 'Método de Pago',
                'old': _fmt_val('payment_method', old_method),
                'new': _fmt_val('payment_method', single_method),
            }
            details.append(
                f"Método de Pago: '{_fmt_val('payment_method', old_method)}' → '{_fmt_val('payment_method', single_method)}'"
            )
            if invoice.total_usd != old_total_usd:
                changes['total_usd'] = {
                    'label': 'Total Factura (USD)',
                    'old': f"${old_total_usd:.2f}",
                    'new': f"${invoice.total_usd:.2f}",
                }
                details.append(f"Total actualizado (IGTF): Bs. {old_total_bs:.2f} → Bs. {invoice.total_bs:.2f}")

    residual_before = invoice.residual_bs
    batch_total_bs = q2(sum((item['amount_bs'] for item in parsed_items), Decimal('0.00')))
    if batch_total_bs > residual_before + Decimal('0.01'):
        raise ValueError(
            f"El monto total ingresado (Bs. {batch_total_bs:.2f}) excede el saldo pendiente (Bs. {residual_before:.2f})."
        )

    rate = invoice.exchange_rate_value if (invoice.exchange_rate_value and invoice.exchange_rate_value > 0) else Decimal('1.0000')
    actor_user = user if (user and getattr(user, 'is_authenticated', False)) else None
    clean_note = (note or '').strip()

    for idx, item in enumerate(parsed_items):
        amt_bs = item['amount_bs']
        # Absorb 0.01 rounding tolerance on the final line if settling full residual
        if idx == len(parsed_items) - 1 and abs(batch_total_bs - residual_before) <= Decimal('0.01') and batch_total_bs > residual_before:
            amt_bs = q2(amt_bs - (batch_total_bs - residual_before))
        amt_usd = q2(amt_bs / rate)
        InvoicePayment.all_objects.create(
            tenant=invoice.tenant,
            invoice=invoice,
            payment_method=item['payment_method'],
            bank_name=item['bank_name'],
            reference=item['reference'],
            payment_date=item['payment_date'],
            amount_bs=amt_bs,
            amount_usd=amt_usd,
            notes=clean_note,
            create_by=actor_user,
            write_by=actor_user,
        )
        ref_txt = f" | Ref: {item['reference']}" if item['reference'] else ""
        bank_txt = f" | Banco: {item['bank_name']}" if item['bank_name'] else ""
        details.append(
            f"Pago: {valid_methods[item['payment_method']]} — Bs. {amt_bs:.2f} (${amt_usd:.2f}){bank_txt}{ref_txt} ({item['payment_date'].strftime('%d/%m/%Y')})"
        )

    residual_after = invoice.residual_bs
    paid_after = invoice.paid_amount_bs
    is_fully_paid = residual_after <= Decimal('0.01')

    if is_fully_paid:
        invoice.state = 'paid'
        invoice.paid_at = timezone.now()
        action_code = 'paid'
        verb = 'Registro de Pago Confirmado'
        changes['state'] = {'label': 'Estado', 'old': 'Pendiente', 'new': 'Pagada'}
        details.insert(0, "Estado: 'Pendiente' → 'Pagada'")
    else:
        action_code = 'partial_payment'
        verb = 'Abono / Pago Parcial Registrado'
        changes['residual_bs'] = {
            'label': 'Saldo Pendiente (Bs.)',
            'old': f"Bs. {residual_before:.2f}",
            'new': f"Bs. {residual_after:.2f}",
        }
        details.insert(0, f"Abono registrado: Bs. {batch_total_bs:.2f} • Saldo restante: Bs. {residual_after:.2f}")

    reason_text = clean_note or (
        f"Cobro confirmado en taquilla (Bs. {paid_after:.2f})"
        if is_fully_paid
        else f"Abono parcial (Bs. {batch_total_bs:.2f}); resta Bs. {residual_after:.2f}"
    )
    if clean_note:
        details.append(f"Observación: {clean_note}")

    invoice.append_history(verb, user, details)
    if actor_user:
        invoice.write_by = actor_user
    invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=invoice.tenant,
        invoice=invoice,
        action=action_code,
        actor=actor_user,
        actor_name=_actor_label(user),
        reason=reason_text,
        changes_json=changes,
        summary=" | ".join(details),
        create_by=actor_user,
        write_by=actor_user,
    )
    return invoice


@transaction.atomic
def mark_invoice_paid(invoice, user, payment_method=None, note=''):
    """Mark a draft (COD pending) invoice as paid with full audit trail."""
    if invoice.is_cancelled:
        raise ValueError("No se puede registrar pago sobre una factura anulada.")
    if invoice.state == 'paid':
        return invoice

    changes = {'state': {'label': 'Estado', 'old': invoice.get_state_display(), 'new': 'Pagada'}}
    details = ["Estado: 'Pendiente' → 'Pagada'"]

    old_method = invoice.payment_method
    old_total_usd = invoice.total_usd
    if payment_method and payment_method in dict(Invoice.PAYMENT_METHOD_CHOICES) and payment_method != old_method:
        invoice.payment_method = payment_method
        changes['payment_method'] = {
            'label': 'Método de Pago',
            'old': _fmt_val('payment_method', old_method),
            'new': _fmt_val('payment_method', payment_method),
        }
        details.append(f"Método de Pago: '{_fmt_val('payment_method', old_method)}' → '{_fmt_val('payment_method', payment_method)}'")

    invoice.state = 'paid'
    invoice.paid_at = timezone.now()
    invoice.recalculate_igtf_and_totals()

    if invoice.total_usd != old_total_usd:
        changes['total_usd'] = {'label': 'Total Factura (USD)', 'old': f"${old_total_usd:.2f}", 'new': f"${invoice.total_usd:.2f}"}
        details.append(f"Total actualizado (IGTF): ${old_total_usd:.2f} → ${invoice.total_usd:.2f}")

    clean_note = (note or '').strip() or "Cobro confirmado en taquilla"
    details.append(f"Observación: {clean_note}")

    actor_user = user if (user and getattr(user, 'is_authenticated', False)) else None
    remaining_bs = invoice.residual_bs
    if remaining_bs > Decimal('0.00'):
        rate = invoice.exchange_rate_value if (invoice.exchange_rate_value and invoice.exchange_rate_value > 0) else Decimal('1.0000')
        InvoicePayment.all_objects.create(
            tenant=invoice.tenant,
            invoice=invoice,
            payment_method=invoice.payment_method,
            bank_name='',
            reference='',
            payment_date=timezone.localdate(),
            amount_bs=remaining_bs,
            amount_usd=q2(remaining_bs / rate),
            notes=clean_note,
            create_by=actor_user,
            write_by=actor_user,
        )

    invoice.append_history('Registro de Pago Confirmado', user, details)
    if actor_user:
        invoice.write_by = actor_user
    invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=invoice.tenant,
        invoice=invoice,
        action='paid',
        actor=actor_user,
        actor_name=_actor_label(user),
        reason=clean_note,
        changes_json=changes,
        summary=" | ".join(details),
        create_by=actor_user,
        write_by=actor_user,
    )
    return invoice


@transaction.atomic
def cancel_invoice_with_audit(invoice, user, reason):
    """
    Annul an invoice (NEVER delete). Requires mandatory cancellation reason.
    Preserves the invoice permanently with state='cancel', cancelled_by, cancelled_at, and audit log.
    """
    if invoice.is_cancelled:
        raise ValueError("Esta factura ya se encuentra anulada.")
    if invoice.is_locked_by_route:
        raise ValueError("No se puede anular una factura pagada en origen una vez que la guía fue asignada a una ruta.")
    clean_reason = (reason or '').strip()
    if not clean_reason:
        raise ValueError("Debes ingresar un motivo obligatorio para anular la factura.")

    old_state = invoice.get_state_display()
    invoice.state = 'cancel'
    invoice.cancelled_at = timezone.now()
    invoice.cancelled_by = user if (user and getattr(user, 'is_authenticated', False)) else None
    invoice.cancellation_reason = clean_reason

    details = [
        f"Estado: '{old_state}' → 'Anulada'",
        f"Motivo de anulación: {clean_reason}",
    ]
    invoice.append_history('Anulación de Factura Fiscal', user, details)
    if user and getattr(user, 'is_authenticated', False):
        invoice.write_by = user
    invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=invoice.tenant,
        invoice=invoice,
        action='cancelled',
        actor=user if (user and getattr(user, 'is_authenticated', False)) else None,
        actor_name=_actor_label(user),
        reason=clean_reason,
        changes_json={
            'state': {'label': 'Estado', 'old': old_state, 'new': 'Anulada'},
            'cancellation_reason': {'label': 'Motivo de Anulación', 'old': '—', 'new': clean_reason},
        },
        summary=" | ".join(details),
        create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        write_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )

    ship = getattr(invoice, 'shipment', None)
    if ship and ship.status not in ('cancelled', 'delivered'):
        from logistics.models import ShipmentEvent
        ship.status = 'cancelled'
        if user and getattr(user, 'is_authenticated', False):
            ship.write_by = user
        ship.save()
        ShipmentEvent.objects.create(
            tenant=ship.tenant,
            shipment=ship,
            status='cancelled',
            title=f"Envío anulado por anulación de factura {invoice.invoice_number}",
            description=f"Motivo: {clean_reason}",
            location=ship.current_branch.location if ship.current_branch else ship.origin_location,
            location_label=ship.current_branch.name if ship.current_branch else ship.origin_address,
            create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        )

    return invoice


@transaction.atomic
def reissue_invoice_from_cancelled(cancelled_invoice, user, payment_method=None, reason=''):
    """Issue a new sequential replacement invoice linked to a cancelled invoice."""
    if not cancelled_invoice.is_cancelled:
        raise ValueError("Solo se puede reemitir a partir de una factura previamente anulada.")
    if cancelled_invoice.shipment.invoices.exclude(state='cancel').exists():
        raise ValueError("Esta guía ya posee una factura fiscal vigente activa.")

    clean_reason = (reason or '').strip() or f"Reemisión solicitada tras anulación de {cancelled_invoice.invoice_number}"
    new_invoice = create_invoice_for_shipment(
        shipment=cancelled_invoice.shipment,
        quote=None,
        user=user,
        payment_method=payment_method or cancelled_invoice.payment_method,
        affected_invoice=cancelled_invoice,
        reason=clean_reason,
    )

    # Also cross-reference on the cancelled invoice's history & audit log
    cross_details = [
        f"Se emitió factura de reemplazo: {new_invoice.invoice_number} (Control {new_invoice.control_number})",
        f"Motivo: {clean_reason}",
    ]
    cancelled_invoice.append_history('Reemisión Generada', user, cross_details)
    if user and getattr(user, 'is_authenticated', False):
        cancelled_invoice.write_by = user
    cancelled_invoice.save()

    InvoiceAuditLog.all_objects.create(
        tenant=cancelled_invoice.tenant,
        invoice=cancelled_invoice,
        action='reissued',
        actor=user if (user and getattr(user, 'is_authenticated', False)) else None,
        actor_name=_actor_label(user),
        reason=clean_reason,
        changes_json={
            'replacement_invoice': {'label': 'Factura de Reemplazo', 'old': '—', 'new': new_invoice.invoice_number},
        },
        summary=" | ".join(cross_details),
        create_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
        write_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )
    return new_invoice
