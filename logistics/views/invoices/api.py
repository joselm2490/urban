import json
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, Invoice, InvoicePayment, Shipment, User
from logistics.services.invoicing import (
    cancel_invoice_with_audit,
    mark_invoice_paid,
    process_invoice_payments,
    reissue_invoice_from_cancelled,
    update_invoice_with_audit,
)
from logistics.services.pdf_invoice import generate_invoice_pdf
from .common import _invoice_allowed_for_user
@login_required
@tenant_required
@requires_functionality('process_invoice_payments')
def api_invoice_payment_info_view(request, pk):
    """Return full invoice + payment history + methods/banks metadata for the Procesar Pago modal."""
    invoice = get_object_or_404(
        Invoice.objects.select_related('shipment', 'branch').prefetch_related('payments'),
        pk=pk,
    )
    if not _invoice_allowed_for_user(request.user, invoice):
        return JsonResponse({'error': 'No tienes permisos para acceder a esta factura.'}, status=403)

    base_total_usd = (invoice.subtotal_usd + invoice.iva_usd + invoice.postal_stamp_usd).quantize(Decimal('0.01'))
    base_total_bs = (invoice.subtotal_bs + invoice.iva_bs + invoice.postal_stamp_bs).quantize(Decimal('0.01'))

    return JsonResponse({
        'id': invoice.pk,
        'invoice_number': invoice.invoice_number,
        'control_number': invoice.control_number,
        'client_name': invoice.client_name,
        'client_document': invoice.client_document,
        'state': invoice.state,
        'state_display': invoice.get_state_display(),
        'payment_method': invoice.payment_method,
        'exchange_rate_value': str(invoice.exchange_rate_value),
        'base_total_bs': str(base_total_bs),
        'base_total_usd': str(base_total_usd),
        'igtf_rate_pct': str(Invoice.IGTF_RATE_PCT),
        'igtf_bs': str(invoice.igtf_bs),
        'igtf_usd': str(invoice.igtf_usd),
        'total_bs': str(invoice.total_bs),
        'total_usd': str(invoice.total_usd),
        'paid_bs': str(invoice.paid_amount_bs),
        'paid_usd': str(invoice.paid_amount_usd),
        'residual_bs': str(invoice.residual_bs),
        'residual_usd': str(invoice.residual_usd),
        'allow_partial_payments': True,
        'payment_methods': [
            {
                'code': code,
                'label': label,
                'bank_required': InvoicePayment.method_requires_bank(code),
                'is_cash': code in InvoicePayment.CASH_METHODS,
                'applies_igtf': code == 'usd_cash',
            }
            for code, label in Invoice.PAYMENT_METHOD_CHOICES
        ],
        'banks': InvoicePayment.BANK_CHOICES,
        'existing_payments': [
            {
                'id': p.pk,
                'payment_method': p.payment_method,
                'payment_method_display': p.get_payment_method_display(),
                'bank_name': p.bank_name,
                'reference': p.reference,
                'payment_date': p.payment_date.strftime('%Y-%m-%d'),
                'amount_bs': str(p.amount_bs),
                'amount_usd': str(p.amount_usd),
            }
            for p in invoice.payments.all()
        ],
    })
@login_required
@tenant_required
@requires_functionality('process_invoice_payments')
def api_check_payment_reference_view(request):
    """Check if a payment reference already exists on any active invoice payment in the tenant."""
    ref = (request.GET.get('reference') or '').strip()
    if not ref:
        return JsonResponse({'exists': False})
    exists = InvoicePayment.objects.filter(reference__iexact=ref).exclude(invoice__state='cancel').exists()
    return JsonResponse({'exists': exists})
@login_required
@tenant_required
@requires_functionality('process_invoice_payments')
def api_process_invoice_payment_view(request, pk):
    """Process single, split, or partial payments from the Procesar Pago modal."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Método HTTP no permitido.'}, status=405)

    invoice = get_object_or_404(Invoice.objects.select_related('shipment'), pk=pk)
    if not _invoice_allowed_for_user(request.user, invoice):
        return JsonResponse({'error': 'No tienes permisos para registrar pagos en otras sucursales.'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Formato JSON inválido.'}, status=400)

    payments_data = payload.get('payments', [])
    note = (payload.get('note') or '').strip()

    try:
        updated = process_invoice_payments(invoice, request.user, payments_data, note=note)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({
        'success': True,
        'invoice_id': updated.pk,
        'invoice_number': updated.invoice_number,
        'state': updated.state,
        'state_display': updated.get_state_display(),
        'total_bs': str(updated.total_bs),
        'total_usd': str(updated.total_usd),
        'paid_bs': str(updated.paid_amount_bs),
        'paid_usd': str(updated.paid_amount_usd),
        'residual_bs': str(updated.residual_bs),
        'residual_usd': str(updated.residual_usd),
    })
@login_required
@tenant_required
@requires_functionality('view_invoices')
def api_invoice_detail_json(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related(
            'tenant',
            'shipment',
            'shipment__origin_branch',
            'shipment__destination_branch',
            'branch',
            'cancelled_by',
            'create_by',
        ),
        pk=pk,
    )
    if not _invoice_allowed_for_user(request.user, invoice):
        return JsonResponse({'success': False, 'error': 'Sin permiso para consultar esta factura.'}, status=403)

    sym = invoice.tenant.currency_symbol if invoice.tenant else '$'
    ship = invoice.shipment
    payments_qs = list(invoice.payments.select_related('create_by').order_by('payment_date', 'id'))
    paid_total_bs = sum((p.amount_bs for p in payments_qs), Decimal('0.00'))
    if invoice.state == 'paid' and paid_total_bs == Decimal('0.00'):
        paid_total_bs = invoice.total_bs
    remaining_bs = max(Decimal('0.00'), invoice.total_bs - paid_total_bs)

    audit_qs = list(invoice.audit_logs.select_related('actor').order_by('-create_date')[:15])

    can_edit = bool(
        invoice.can_edit
        and (request.user.is_super_admin or request.user.has_functionality('edit_invoices'))
    )
    can_pay = bool(
        invoice.state == 'draft'
        and (request.user.is_super_admin or request.user.has_functionality('process_invoice_payments'))
    )
    can_cancel = bool(
        invoice.can_cancel
        and (request.user.is_super_admin or request.user.has_functionality('cancel_invoices'))
    )

    return JsonResponse({
        'success': True,
        'invoice': {
            'id': invoice.pk,
            'invoice_number': invoice.invoice_number,
            'control_number': invoice.control_number,
            'state': invoice.state,
            'state_display': invoice.get_state_display(),
            'payment_method_display': invoice.get_payment_method_display(),
            'payment_method': invoice.payment_method,
            'payment_method_choices': [{'code': c, 'label': l} for c, l in Invoice.PAYMENT_METHOD_CHOICES],
            'notes': invoice.notes or '',
            'create_date': timezone.localtime(invoice.create_date).strftime('%d/%m/%Y %H:%M'),
            'client_name': invoice.client_name,
            'client_document': invoice.client_document or 'Sin C.I./RIF',
            'client_phone': invoice.client_phone or '—',
            'client_address': invoice.client_address or '—',
            'branch_name': invoice.branch.name if invoice.branch else 'Agencia Principal',
            'branch_code': invoice.branch.code if invoice.branch else '',
            'operator_name': invoice.create_by.display_name if invoice.create_by else 'Sistema',
            'exchange_rate': float(invoice.exchange_rate_value or 0),
            'zone_label': invoice.zone_label or 'Tarifa Nacional',
            'weight_kg': float(invoice.weight_kg or 0),
            'currency_symbol': sym,
            'freight_usd': float(invoice.freight_usd),
            'freight_bs': float(invoice.freight_bs),
            'insurance_usd': float(invoice.insurance_usd),
            'insurance_bs': float(invoice.insurance_bs),
            'subtotal_usd': float(invoice.subtotal_usd),
            'subtotal_bs': float(invoice.subtotal_bs),
            'iva_rate_pct': float(invoice.iva_rate_pct),
            'iva_usd': float(invoice.iva_usd),
            'iva_bs': float(invoice.iva_bs),
            'postal_stamp_rate_pct': float(invoice.postal_stamp_rate_pct),
            'postal_stamp_usd': float(invoice.postal_stamp_usd),
            'postal_stamp_bs': float(invoice.postal_stamp_bs),
            'igtf_usd': float(invoice.igtf_usd),
            'igtf_bs': float(invoice.igtf_bs),
            'total_usd': float(invoice.total_usd),
            'total_bs': float(invoice.total_bs),
            'paid_total_bs': float(paid_total_bs),
            'remaining_bs': float(remaining_bs),
            'shipment': {
                'id': ship.pk if ship else None,
                'tracking_code': ship.tracking_code if ship else '—',
                'description': ship.description if ship else 'Encomienda',
                'declared_value': float(ship.declared_value or 0) if ship else 0.0,
                'origin_city': ship.origin_branch.city if (ship and ship.origin_branch) else 'Origen',
                'dest_city': ship.destination_branch.city if (ship and ship.destination_branch) else 'Destino',
            },
            'payments': [
                {
                    'date': p.payment_date.strftime('%d/%m/%Y') if p.payment_date else '—',
                    'method': p.get_payment_method_display(),
                    'bank_name': p.bank_name or 'N/A',
                    'reference': p.reference or '—',
                    'amount_bs': float(p.amount_bs),
                    'amount_usd': float(p.amount_usd),
                }
                for p in payments_qs
            ],
            'audit_logs': [
                {
                    'timestamp': timezone.localtime(lg.create_date).strftime('%d/%m/%Y %H:%M'),
                    'actor_name': lg.actor.display_name if lg.actor else 'Sistema',
                    'action': lg.get_action_display(),
                    'reason': lg.reason or '',
                }
                for lg in audit_qs
            ],
            'can_edit': can_edit,
            'can_pay': can_pay,
            'can_cancel': can_cancel,
            'edit_url': reverse('logistics:invoice_edit', args=[invoice.pk]),
            'pdf_url': reverse('logistics:invoice_pdf', args=[invoice.pk]),
            'label_pdf_url': reverse('logistics:shipment_label_pdf', args=[ship.pk]) if ship else '',
            'detail_url': reverse('logistics:invoice_detail', args=[invoice.pk]),
            'cancel_url': reverse('logistics:invoice_cancel', args=[invoice.pk]),
            'shipment_url': reverse('logistics:shipment_detail', args=[ship.pk]) if ship else '#',
        },
    })
@login_required
@tenant_required
@requires_functionality('view_invoices')
def api_payment_detail_json(request, pk):
    payment = get_object_or_404(
        InvoicePayment.objects.select_related(
            'invoice',
            'invoice__tenant',
            'invoice__branch',
            'invoice__shipment',
            'invoice__shipment__origin_branch',
            'invoice__shipment__destination_branch',
            'create_by',
        ),
        pk=pk,
    )
    inv = payment.invoice
    if not _invoice_allowed_for_user(request.user, inv):
        return JsonResponse({'success': False, 'error': 'Sin permiso para consultar este pago.'}, status=403)

    ship = inv.shipment
    sym = inv.tenant.currency_symbol if inv.tenant else '$'
    is_cancelled = inv.state == 'cancel'

    return JsonResponse({
        'success': True,
        'payment': {
            'id': payment.pk,
            'code': f"PAY-{payment.pk:06d}",
            'status': 'cancelled' if is_cancelled else 'approved',
            'status_label': 'ANULADO' if is_cancelled else 'APROBADO',
            'payment_date': payment.payment_date.strftime('%d/%m/%Y') if payment.payment_date else '—',
            'create_date': timezone.localtime(payment.create_date).strftime('%d/%m/%Y %H:%M'),
            'method_display': payment.get_payment_method_display(),
            'bank_name': payment.bank_name or 'Efectivo / Caja',
            'reference': payment.reference or 'N/A',
            'amount_bs': float(payment.amount_bs),
            'amount_usd': float(payment.amount_usd),
            'notes': payment.notes or '',
            'operator_name': payment.create_by.display_name if payment.create_by else 'Sistema',
            'branch_name': inv.branch.name if inv.branch else 'Agencia Principal',
            'branch_code': inv.branch.code if inv.branch else '',
            'currency_symbol': sym,
            'invoice': {
                'id': inv.pk,
                'invoice_number': inv.invoice_number,
                'control_number': inv.control_number,
                'client_name': inv.client_name,
                'client_document': inv.client_document or 'Sin C.I./RIF',
                'total_bs': float(inv.total_bs),
                'total_usd': float(inv.total_usd),
                'tracking_code': ship.tracking_code if ship else '—',
                'route_label': (
                    f"{ship.origin_branch.city} → {ship.destination_branch.city}"
                    if (ship and ship.origin_branch and ship.destination_branch)
                    else 'Nacional'
                ),
                'pdf_url': reverse('logistics:invoice_pdf', args=[inv.pk]),
                'label_pdf_url': reverse('logistics:shipment_label_pdf', args=[ship.pk]) if ship else '',
                'detail_url': reverse('logistics:invoice_detail', args=[inv.pk]),
                'cancellation_reason': inv.cancellation_reason or '',
            },
        },
    })
