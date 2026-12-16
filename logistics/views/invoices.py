import json
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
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


def _invoice_allowed_for_user(user, invoice) -> bool:
    """
    Branch privacy enforcement for fiscal invoices:
    SuperAdmin sees all tenant invoices; branch-bound employees (Gerente / Taquilla)
    only see invoices where their branch is the issuing branch or involved in the shipment.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin or not user.branch_id:
        return True
    ship = invoice.shipment
    return user.branch_id in (
        invoice.branch_id,
        ship.origin_branch_id if ship else None,
        ship.destination_branch_id if ship else None,
        ship.current_branch_id if ship else None,
    )


@login_required
@tenant_required
@requires_functionality('view_invoices')
def invoice_list_view(request):
    qs = Invoice.objects.select_related(
        'shipment',
        'shipment__origin_branch',
        'shipment__destination_branch',
        'branch',
        'create_by',
        'cancelled_by',
        'affected_invoice',
    ).prefetch_related('payments')
    if not request.user.is_super_admin and request.user.branch_id:
        bid = request.user.branch_id
        qs = qs.filter(
            Q(branch_id=bid)
            | Q(shipment__origin_branch_id=bid)
            | Q(shipment__destination_branch_id=bid)
            | Q(shipment__current_branch_id=bid)
        )

    # Filter options scoped to user visibility
    branch_choices = Branch.objects.filter(is_active=True).order_by('city', 'name')
    if not request.user.is_super_admin and request.user.branch_id:
        branch_choices = branch_choices.filter(id=request.user.branch_id)
    operator_ids = qs.exclude(create_by_id__isnull=True).values_list('create_by_id', flat=True).distinct()
    operator_choices = User.objects.filter(id__in=operator_ids).order_by('first_name', 'last_name', 'username')

    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    payment_modality = request.GET.get('payment_modality', '').strip()
    branch_filter = request.GET.get('branch_id', '').strip()
    operator_filter = request.GET.get('operator_id', '').strip()
    state_filter = request.GET.get('state', '').strip()
    q = request.GET.get('q', '').strip()

    if date_from:
        qs = qs.filter(create_date__date__gte=date_from)
    if date_to:
        qs = qs.filter(create_date__date__lte=date_to)
    if payment_modality in ('prepaid', 'cod'):
        qs = qs.filter(shipment__payment_modality=payment_modality)
    if branch_filter.isdigit():
        qs = qs.filter(branch_id=int(branch_filter))
    if operator_filter.isdigit():
        qs = qs.filter(create_by_id=int(operator_filter))

    # Summary KPIs on filtered-before-state set
    kpi_base = qs
    total_count = kpi_base.count()
    paid_qs = kpi_base.filter(state='paid')
    draft_qs = kpi_base.filter(state='draft')
    paid_count = paid_qs.count()
    draft_count = draft_qs.count()
    cancel_count = kpi_base.filter(state='cancel').count()
    paid_agg = paid_qs.aggregate(usd=Sum('total_usd'), bs=Sum('total_bs'))
    paid_usd = paid_agg['usd'] or Decimal('0.00')
    paid_bs = paid_agg['bs'] or Decimal('0.00')
    draft_agg = draft_qs.aggregate(usd=Sum('total_usd'), bs=Sum('total_bs'))
    draft_usd = draft_agg['usd'] or Decimal('0.00')
    draft_bs = draft_agg['bs'] or Decimal('0.00')

    if state_filter:
        qs = qs.filter(state=state_filter)
    if q:
        qs = qs.filter(
            Q(invoice_number__icontains=q)
            | Q(control_number__icontains=q)
            | Q(shipment__tracking_code__icontains=q)
            | Q(client_name__icontains=q)
            | Q(client_document__icontains=q)
        )

    filtered_count = qs.count()

    return render(request, 'invoices/invoice_list.html', {
        'invoices': qs[:120],
        'filtered_count': filtered_count,
        'state_filter': state_filter,
        'q': q,
        'date_from': date_from,
        'date_to': date_to,
        'payment_modality': payment_modality,
        'branch_filter': branch_filter,
        'operator_filter': operator_filter,
        'state_choices': Invoice.STATE_CHOICES,
        'payment_modality_choices': Shipment.PAYMENT_MODALITY_CHOICES,
        'branch_choices': branch_choices,
        'operator_choices': operator_choices,
        'total_count': total_count,
        'paid_count': paid_count,
        'draft_count': draft_count,
        'cancel_count': cancel_count,
        'paid_usd': paid_usd,
        'paid_bs': paid_bs,
        'draft_usd': draft_usd,
        'draft_bs': draft_bs,
    })


@login_required
@tenant_required
@requires_functionality('view_invoices')
def invoice_detail_view(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related(
            'shipment',
            'shipment__origin_branch',
            'shipment__destination_branch',
            'branch',
            'cancelled_by',
            'affected_invoice',
            'create_by',
        ),
        pk=pk,
    )
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'Solo puedes consultar facturas donde esté involucrada tu sucursal.')
        return redirect('logistics:invoice_list')

    audit_logs = list(invoice.audit_logs.select_related('actor').all())
    payments = list(invoice.payments.select_related('create_by').all())
    replacement_invoices = list(invoice.replacement_invoices.all())
    has_active_replacement = invoice.shipment.invoices.exclude(state='cancel').exists()

    return render(request, 'invoices/invoice_detail.html', {
        'invoice': invoice,
        'shipment': invoice.shipment,
        'audit_logs': audit_logs,
        'payments': payments,
        'replacement_invoices': replacement_invoices,
        'has_active_replacement': has_active_replacement,
        'payment_method_choices': Invoice.PAYMENT_METHOD_CHOICES,
    })


@login_required
@tenant_required
@requires_functionality('edit_invoices')
def invoice_edit_view(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related('shipment', 'branch'),
        pk=pk,
    )
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'No tienes permisos para editar facturas de otras sucursales.')
        return redirect('logistics:invoice_list')

    if not invoice.can_edit:
        msg = (
            f"La factura {invoice.invoice_number} está bloqueada porque la guía ya fue asignada a una ruta."
            if invoice.is_locked_by_route
            else f"La factura {invoice.invoice_number} está anulada y no puede modificarse."
        )
        messages.error(request, msg)
        return redirect('logistics:invoice_detail', pk=invoice.pk)

    if request.method == 'POST':
        reason = (request.POST.get('edit_reason') or '').strip()
        try:
            _, changed = update_invoice_with_audit(
                invoice=invoice,
                data={
                    'client_name': request.POST.get('client_name', ''),
                    'client_document': request.POST.get('client_document', ''),
                    'client_phone': request.POST.get('client_phone', ''),
                    'client_address': request.POST.get('client_address', ''),
                    'payment_method': request.POST.get('payment_method', invoice.payment_method),
                    'notes': request.POST.get('notes', ''),
                },
                user=request.user,
                reason=reason,
            )
            if changed:
                messages.success(
                    request,
                    f"Factura {invoice.invoice_number} actualizada correctamente. Todos los cambios quedaron registrados en la trazabilidad.",
                )
            else:
                messages.info(request, "No se detectaron cambios en los datos de la factura.")
            return redirect('logistics:invoice_detail', pk=invoice.pk)
        except ValueError as exc:
            messages.error(request, str(exc))

    return render(request, 'invoices/invoice_edit.html', {
        'invoice': invoice,
        'shipment': invoice.shipment,
        'payment_method_choices': Invoice.PAYMENT_METHOD_CHOICES,
        'client_tp': {
            'radio_name': 'inv_taxpayer_type',
            'label_base': '',
            'doc_field': 'client_document',
            'doc_value': invoice.client_document,
            'name_field': 'client_name',
            'name_value': invoice.client_name,
            'phone_field': 'client_phone',
            'phone_value': invoice.client_phone,
            'required': True,
        },
    })


@login_required
@tenant_required
@requires_functionality('view_invoices')
def invoice_pdf_view(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related(
            'tenant',
            'branch',
            'shipment',
            'shipment__origin_branch',
            'shipment__destination_branch',
            'cancelled_by',
            'affected_invoice',
            'create_by',
        ),
        pk=pk,
    )
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'No tienes permisos para descargar facturas de otras sucursales.')
        return redirect('logistics:invoice_list')

    tracking_url = request.build_absolute_uri(
        reverse('logistics:public_tracking_detail', args=[invoice.shipment.tracking_code])
    )
    pdf_bytes = generate_invoice_pdf(invoice, tracking_url)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="factura-{invoice.invoice_number}.pdf"'
    return response


@login_required
@tenant_required
@requires_functionality('cancel_invoices')
def invoice_cancel_view(request, pk):
    """Annul an invoice with mandatory reason (invoices are NEVER deleted)."""
    invoice = get_object_or_404(Invoice.objects.select_related('shipment'), pk=pk)
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'No tienes permisos para anular facturas de otras sucursales.')
        return redirect('logistics:invoice_list')

    if request.method == 'POST':
        reason = (request.POST.get('cancellation_reason') or '').strip()
        try:
            cancel_invoice_with_audit(invoice, request.user, reason)
            messages.warning(
                request,
                f"Factura {invoice.invoice_number} anulada con trazabilidad registrada. El registro fiscal permanece inmutable y no fue eliminado.",
            )
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect('logistics:invoice_detail', pk=invoice.pk)


@login_required
@tenant_required
@requires_functionality('process_invoice_payments')
def invoice_pay_view(request, pk):
    """Mark a pending (COD) invoice as paid with audit trail."""
    invoice = get_object_or_404(Invoice.objects.select_related('shipment'), pk=pk)
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'No tienes permisos para registrar pagos en otras sucursales.')
        return redirect('logistics:invoice_list')

    if request.method == 'POST':
        payment_method = request.POST.get('payment_method', invoice.payment_method)
        note = (request.POST.get('payment_note') or '').strip()
        try:
            mark_invoice_paid(invoice, request.user, payment_method=payment_method, note=note)
            messages.success(request, f"Pago registrado para la factura {invoice.invoice_number}.")
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect('logistics:invoice_detail', pk=invoice.pk)


@login_required
@tenant_required
@requires_functionality('edit_invoices')
def invoice_reissue_view(request, pk):
    """Issue a new sequential invoice replacing a cancelled one."""
    invoice = get_object_or_404(Invoice.objects.select_related('shipment'), pk=pk)
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'No tienes permisos para reemitir facturas de otras sucursales.')
        return redirect('logistics:invoice_list')

    if request.method == 'POST':
        payment_method = request.POST.get('payment_method', invoice.payment_method)
        reason = (request.POST.get('reissue_reason') or '').strip()
        try:
            new_inv = reissue_invoice_from_cancelled(
                invoice,
                request.user,
                payment_method=payment_method,
                reason=reason,
            )
            messages.success(
                request,
                f"Factura de reemplazo {new_inv.invoice_number} (Control {new_inv.control_number}) emitida correctamente.",
            )
            return redirect('logistics:invoice_detail', pk=new_inv.pk)
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect('logistics:invoice_detail', pk=invoice.pk)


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
