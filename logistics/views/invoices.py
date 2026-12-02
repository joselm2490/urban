from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from logistics.decorators import requires_role, tenant_required
from logistics.models import Invoice
from logistics.services.invoicing import (
    cancel_invoice_with_audit,
    mark_invoice_paid,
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
@requires_role('company_admin', 'dispatcher')
def invoice_list_view(request):
    qs = Invoice.objects.select_related(
        'shipment',
        'shipment__origin_branch',
        'shipment__destination_branch',
        'branch',
        'cancelled_by',
        'affected_invoice',
    )
    if not request.user.is_super_admin and request.user.branch_id:
        bid = request.user.branch_id
        qs = qs.filter(
            Q(branch_id=bid)
            | Q(shipment__origin_branch_id=bid)
            | Q(shipment__destination_branch_id=bid)
            | Q(shipment__current_branch_id=bid)
        )

    # Summary KPIs on branch-scoped set (before state/search narrowing)
    kpi_base = qs
    total_count = kpi_base.count()
    paid_qs = kpi_base.filter(state='paid')
    paid_count = paid_qs.count()
    draft_count = kpi_base.filter(state='draft').count()
    cancel_count = kpi_base.filter(state='cancel').count()
    paid_agg = paid_qs.aggregate(usd=Sum('total_usd'), bs=Sum('total_bs'))
    paid_usd = paid_agg['usd'] or Decimal('0.00')
    paid_bs = paid_agg['bs'] or Decimal('0.00')

    state_filter = request.GET.get('state', '').strip()
    q = request.GET.get('q', '').strip()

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

    return render(request, 'invoices/invoice_list.html', {
        'invoices': qs[:120],
        'state_filter': state_filter,
        'q': q,
        'state_choices': Invoice.STATE_CHOICES,
        'total_count': total_count,
        'paid_count': paid_count,
        'draft_count': draft_count,
        'cancel_count': cancel_count,
        'paid_usd': paid_usd,
        'paid_bs': paid_bs,
    })


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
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
    replacement_invoices = list(invoice.replacement_invoices.all())
    has_active_replacement = invoice.shipment.invoices.exclude(state='cancel').exists()

    return render(request, 'invoices/invoice_detail.html', {
        'invoice': invoice,
        'shipment': invoice.shipment,
        'audit_logs': audit_logs,
        'replacement_invoices': replacement_invoices,
        'has_active_replacement': has_active_replacement,
        'payment_method_choices': Invoice.PAYMENT_METHOD_CHOICES,
    })


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def invoice_edit_view(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related('shipment', 'branch'),
        pk=pk,
    )
    if not _invoice_allowed_for_user(request.user, invoice):
        messages.error(request, 'No tienes permisos para editar facturas de otras sucursales.')
        return redirect('logistics:invoice_list')

    if not invoice.can_edit:
        messages.error(request, f"La factura {invoice.invoice_number} está anulada y no puede modificarse.")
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
@requires_role('company_admin', 'dispatcher')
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
@requires_role('company_admin', 'dispatcher')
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
@requires_role('company_admin', 'dispatcher')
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
@requires_role('company_admin', 'dispatcher')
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
