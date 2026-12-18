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
    branch_choices = Branch.objects.filter(active=True).order_by('city', 'name')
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
    from .pagination import paginate_queryset
    page_obj, per_page = paginate_queryset(request, qs)

    return render(request, 'invoices/invoice_list.html', {
        'invoices': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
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
        is_ajax = (
            request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or 'application/json' in (request.headers.get('Accept') or '')
        )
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
            msg = (
                f"Factura {invoice.invoice_number} actualizada correctamente. Todos los cambios quedaron registrados en la trazabilidad."
                if changed
                else "No se detectaron cambios en los datos de la factura."
            )
            if is_ajax:
                return JsonResponse({'success': True, 'changed': changed, 'message': msg})
            if changed:
                messages.success(request, msg)
            else:
                messages.info(request, msg)
            return redirect('logistics:invoice_detail', pk=invoice.pk)
        except ValueError as exc:
            if is_ajax:
                return JsonResponse({'success': False, 'error': str(exc)}, status=400)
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
    next_url = (request.POST.get('next') or '').strip()
    if next_url and next_url.startswith('/'):
        return redirect(next_url)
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
    next_url = (request.POST.get('next') or '').strip()
    if next_url and next_url.startswith('/'):
        return redirect(next_url)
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
    next_url = (request.POST.get('next') or '').strip()
    if next_url and next_url.startswith('/'):
        return redirect(next_url)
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
def payment_list_view(request):
    from django.core.paginator import Paginator

    qs = InvoicePayment.objects.select_related(
        'invoice',
        'invoice__shipment',
        'invoice__shipment__origin_branch',
        'invoice__shipment__destination_branch',
        'invoice__branch',
        'create_by',
    ).order_by('-payment_date', '-id')

    if not request.user.is_super_admin and request.user.branch_id:
        bid = request.user.branch_id
        qs = qs.filter(
            Q(invoice__branch_id=bid)
            | Q(invoice__shipment__origin_branch_id=bid)
            | Q(invoice__shipment__destination_branch_id=bid)
        )

    operator_ids = qs.exclude(create_by_id__isnull=True).values_list('create_by_id', flat=True).distinct()
    operator_choices = User.objects.filter(id__in=operator_ids).order_by('first_name', 'last_name', 'username')

    date_from = (request.GET.get('date_from') or '').strip()
    date_to = (request.GET.get('date_to') or '').strip()
    payment_method = (request.GET.get('payment_method') or '').strip()
    bank_filter = (request.GET.get('bank_name') or '').strip()
    operator_filter = (request.GET.get('operator_id') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()
    q = (request.GET.get('q') or '').strip()

    if date_from:
        qs = qs.filter(payment_date__gte=date_from)
    if date_to:
        qs = qs.filter(payment_date__lte=date_to)
    if payment_method:
        qs = qs.filter(payment_method=payment_method)
    if bank_filter:
        qs = qs.filter(bank_name=bank_filter)
    if operator_filter.isdigit():
        qs = qs.filter(create_by_id=int(operator_filter))

    kpi_base = qs
    total_count = kpi_base.count()
    approved_qs = kpi_base.exclude(invoice__state='cancel')
    cancelled_qs = kpi_base.filter(invoice__state='cancel')
    approved_count = approved_qs.count()
    cancelled_count = cancelled_qs.count()
    approved_bs = approved_qs.aggregate(bs=Sum('amount_bs'))['bs'] or Decimal('0.00')
    cancelled_bs = cancelled_qs.aggregate(bs=Sum('amount_bs'))['bs'] or Decimal('0.00')
    total_bs = kpi_base.aggregate(bs=Sum('amount_bs'))['bs'] or Decimal('0.00')

    if status_filter == 'approved':
        qs = qs.exclude(invoice__state='cancel')
    elif status_filter == 'cancelled':
        qs = qs.filter(invoice__state='cancel')

    if q:
        qs = qs.filter(
            Q(invoice__invoice_number__icontains=q)
            | Q(invoice__control_number__icontains=q)
            | Q(invoice__client_name__icontains=q)
            | Q(invoice__client_document__icontains=q)
            | Q(reference__icontains=q)
            | Q(bank_name__icontains=q)
            | Q(invoice__shipment__tracking_code__icontains=q)
        )

    per_page_raw = request.GET.get('per_page', '10')
    per_page = int(per_page_raw) if per_page_raw in ('10', '25', '50') else 10
    paginator = Paginator(qs, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    return render(request, 'invoices/payment_list.html', {
        'page_obj': page_obj,
        'payments': page_obj.object_list,
        'filtered_count': paginator.count,
        'per_page': per_page,
        'date_from': date_from,
        'date_to': date_to,
        'payment_method': payment_method,
        'bank_filter': bank_filter,
        'operator_filter': operator_filter,
        'status_filter': status_filter,
        'q': q,
        'payment_method_choices': Invoice.PAYMENT_METHOD_CHOICES,
        'bank_choices': InvoicePayment.BANK_CHOICES,
        'operator_choices': operator_choices,
        'total_count': total_count,
        'approved_count': approved_count,
        'cancelled_count': cancelled_count,
        'approved_bs': approved_bs,
        'cancelled_bs': cancelled_bs,
        'total_bs': total_bs,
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
