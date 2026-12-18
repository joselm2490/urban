import json
from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from logistics.utils.geo import GeoPoint as Point
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, Invoice, InvoicePayment, Shipment, ShipmentEvent, ShipmentPiece, TariffRule, User, Vehicle
from logistics.services.invoicing import create_invoice_for_shipment, process_invoice_payments, sync_invoice_from_shipment
from logistics.services.pdf_label import generate_shipping_label_pdf
from logistics.services.pricing import plan_multi_leg_hub_route, quote_shipment, validate_declared_value
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2


@login_required
@tenant_required
@requires_functionality('view_shipments')
def shipment_list_view(request):
    qs = Shipment.objects.select_related(
        'origin_branch', 'destination_branch', 'current_branch', 'assigned_driver', 'assigned_vehicle'
    ).prefetch_related('invoices')
    if not request.user.is_super_admin and request.user.role in ('company_admin', 'dispatcher') and request.user.branch_id:
        qs = qs.filter(
            Q(origin_branch_id=request.user.branch_id)
            | Q(destination_branch_id=request.user.branch_id)
            | Q(current_branch_id=request.user.branch_id)
        )

    branch_choices = Branch.objects.filter(active=True).order_by('city', 'name')
    if not request.user.is_super_admin and request.user.branch_id:
        branch_choices = branch_choices.filter(id=request.user.branch_id)

    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    payment_modality = request.GET.get('payment_modality', '').strip()
    origin_branch_filter = request.GET.get('origin_branch_id', '').strip()
    dest_branch_filter = request.GET.get('destination_branch_id', '').strip()
    group_filter = request.GET.get('group', '').strip()
    status_filter = request.GET.get('status', '').strip()
    q = request.GET.get('q', '').strip()

    if date_from:
        qs = qs.filter(create_date__date__gte=date_from)
    if date_to:
        qs = qs.filter(create_date__date__lte=date_to)
    if payment_modality in ('prepaid', 'cod'):
        qs = qs.filter(payment_modality=payment_modality)
    if origin_branch_filter.isdigit():
        qs = qs.filter(origin_branch_id=int(origin_branch_filter))
    if dest_branch_filter.isdigit():
        qs = qs.filter(destination_branch_id=int(dest_branch_filter))

    kpi_base = qs
    total_count = kpi_base.count()
    counts_by_status = {
        row['status']: row['c']
        for row in kpi_base.values('status').annotate(c=Count('id'))
    }

    # Taquilla-only core cards: Total + Registrados + Por Retirar + Entregados
    taquilla_status_meta = [
        ('created', 'En Taquilla', 'Registrado en Taquilla', 'receipt_long', 'var(--color-secondary)'),
        ('at_destination_branch', 'Por Retirar', 'Disponible para Retiro en Oficina', 'storefront', 'var(--color-primary)'),
        ('delivered', 'Entregados', 'Entregado', 'check_circle', 'var(--color-success)'),
    ]
    status_cards = [{
        'code': '',
        'label': 'Total Guías',
        'full_label': 'Todas las guías',
        'icon': 'inventory_2',
        'color': 'var(--color-primary)',
        'count': total_count,
    }]
    for code, short_label, full_label, icon, color in taquilla_status_meta:
        status_cards.append({
            'code': code,
            'label': short_label,
            'full_label': full_label,
            'icon': icon,
            'color': color,
            'count': counts_by_status.get(code, 0),
        })

    if status_filter == 'in_transit':
        qs = qs.filter(status__in=['in_transit', 'out_for_delivery'])
    elif status_filter == 'returned_to_origin':
        qs = qs.filter(status__in=['returned_to_origin', 'damaged_return'])
    elif status_filter:
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(tracking_code__icontains=q)
            | Q(external_reference__icontains=q)
            | Q(sender_name__icontains=q)
            | Q(sender_document__icontains=q)
            | Q(recipient_name__icontains=q)
            | Q(recipient_document__icontains=q)
            | Q(destination_address__icontains=q)
        )

    filtered_count = qs.count()
    from .pagination import paginate_queryset
    page_obj, per_page = paginate_queryset(request, qs)

    return render(request, 'shipments/shipment_list.html', {
        'shipments': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
        'filtered_count': filtered_count,
        'status_filter': status_filter,
        'q': q,
        'date_from': date_from,
        'date_to': date_to,
        'payment_modality': payment_modality,
        'origin_branch_filter': origin_branch_filter,
        'dest_branch_filter': dest_branch_filter,
        'status_choices': [(c, l) for c, l in Shipment.STATUS_CHOICES if c not in ('out_for_delivery', 'damaged_return')],
        'payment_modality_choices': Shipment.PAYMENT_MODALITY_CHOICES,
        'branch_choices': branch_choices,
        'status_cards': status_cards,
    })


@login_required
@tenant_required
@requires_functionality('create_shipment')
def shipment_create_view(request):
    branches = list(Branch.objects.filter(active=True))
    tariffs = list(TariffRule.objects.filter(active=True))
    user_branch_id = (
        request.user.branch_id
        if (not request.user.is_super_admin and request.user.role in ('company_admin', 'dispatcher') and request.user.branch_id)
        else None
    )

    if request.method == 'POST':
        try:
            shipping_scope = request.POST.get('shipping_scope', 'national')
            if shipping_scope == 'international':
                messages.warning(request, 'Envíos Internacionales estará disponible próximamente. Selecciona Envío Nacional.')
                return redirect('logistics:shipment_create')

            delivery_modality = request.POST.get('delivery_modality', 'pickup_office')
            origin_branch_id = request.POST.get('origin_branch') or None
            if user_branch_id:
                origin_branch = Branch.objects.filter(pk=user_branch_id).first()
            else:
                origin_branch = Branch.objects.filter(pk=origin_branch_id).first() if origin_branch_id else None

            dest_branch_id = request.POST.get('destination_branch') or None
            dest_branch = (
                Branch.objects.filter(pk=dest_branch_id).first()
                if (delivery_modality == 'pickup_office' and dest_branch_id)
                else None
            )
            if delivery_modality == 'pickup_office' and not dest_branch:
                messages.error(request, 'Debe seleccionar una Oficina de Retiro Destino.')
                return redirect('logistics:shipment_create')
            if origin_branch and dest_branch and origin_branch.id == dest_branch.id:
                messages.error(request, 'La Oficina de Retiro Destino debe ser distinta a la Oficina de Origen.')
                return redirect('logistics:shipment_create')

            origin_lat = origin_branch.latitude if (origin_branch and origin_branch.location) else float(request.POST.get('origin_lat') or 10.4910)
            origin_lng = origin_branch.longitude if (origin_branch and origin_branch.location) else float(request.POST.get('origin_lng') or -66.8535)
            dest_lat = dest_branch.latitude if (delivery_modality == 'pickup_office' and dest_branch and dest_branch.location) else float(request.POST.get('dest_lat'))
            dest_lng = dest_branch.longitude if (delivery_modality == 'pickup_office' and dest_branch and dest_branch.location) else float(request.POST.get('dest_lng'))

            raw_piece_weights = request.POST.getlist('piece_weight[]')
            raw_piece_descs = request.POST.getlist('piece_description[]')
            raw_piece_types = request.POST.getlist('piece_type[]')
            raw_piece_vals = request.POST.getlist('piece_declared_value[]')
            parsed_pieces = []
            if raw_piece_weights:
                for idx_p, raw_w in enumerate(raw_piece_weights):
                    pw = q2(raw_w or '0.00')
                    if pw <= 0:
                        pw = Decimal('0.10')
                    pdesc = (raw_piece_descs[idx_p] if idx_p < len(raw_piece_descs) else '').strip()
                    ptype = (raw_piece_types[idx_p] if idx_p < len(raw_piece_types) else 'merchandise').strip()
                    if ptype not in ('merchandise', 'document'):
                        ptype = 'merchandise'
                    if ptype == 'document' and pw > Decimal('0.25'):
                        messages.error(
                            request,
                            f"El Sobre #{idx_p + 1} no puede superar los 250 gramos (0.25 kg).",
                        )
                        return redirect('logistics:shipment_create')
                    if raw_piece_vals:
                        pval = q2(raw_piece_vals[idx_p] if idx_p < len(raw_piece_vals) else '0.00')
                    else:
                        fallback_dv = q2(request.POST.get('declared_value', '10.00'))
                        pval = fallback_dv if idx_p == 0 else Decimal('0.00')
                    parsed_pieces.append((pw, pdesc, ptype, pval))
                weight_kg = q2(sum((pw for pw, _, _, _ in parsed_pieces), Decimal('0.00')))
                pieces_count = len(parsed_pieces)
            else:
                weight_kg = q2(request.POST.get('weight_kg', '1.00'))
                pieces_count = max(1, int(request.POST.get('pieces_count', '1') or 1))
                per_piece_w = q2(weight_kg / Decimal(pieces_count)) if pieces_count > 1 else weight_kg
                rem_w = weight_kg
                default_ptype = request.POST.get('package_type', 'merchandise')
                if default_ptype not in ('merchandise', 'document'):
                    default_ptype = 'merchandise'
                fallback_dv = q2(request.POST.get('declared_value', '10.00'))
                for idx_p in range(pieces_count):
                    pw = rem_w if idx_p == pieces_count - 1 else per_piece_w
                    rem_w = q2(rem_w - pw)
                    pval = fallback_dv if idx_p == 0 else Decimal('0.00')
                    parsed_pieces.append((max(Decimal('0.05'), pw), '', default_ptype, pval))
            service_level = request.POST.get('service_level', 'standard')
            payment_modality = request.POST.get('payment_modality', 'prepaid')
            if parsed_pieces and all(pt == 'document' for _, _, pt, _ in parsed_pieces):
                package_type = 'document'
            else:
                package_type = request.POST.get('package_type', 'merchandise')
                if parsed_pieces and any(pt == 'merchandise' for _, _, pt, _ in parsed_pieces):
                    package_type = 'merchandise'
            if raw_piece_vals:
                declared_value = q2(sum((pv for _, _, _, pv in parsed_pieces), Decimal('0.00')))
            else:
                declared_value = q2(request.POST.get('declared_value', '0.00'))

            is_valid_val, val_err = validate_declared_value(declared_value, package_type=package_type)
            if not is_valid_val:
                messages.error(request, val_err)
                return redirect('logistics:shipment_create')

            quote = quote_shipment(
                tenant=request.tenant,
                origin_lat=origin_lat,
                origin_lng=origin_lng,
                dest_lat=dest_lat,
                dest_lng=dest_lng,
                weight_kg=weight_kg,
                service_level=service_level,
                pieces_count=pieces_count,
                package_type=package_type,
                declared_value=declared_value,
                payment_modality=payment_modality,
                delivery_modality=delivery_modality,
                shipping_scope='national',
                origin_branch=origin_branch,
                dest_branch=dest_branch,
            )

            if not origin_branch and quote['nearest_branch']:
                origin_branch = quote['nearest_branch']['branch']

            initial_status = 'created'
            eta_ts = timezone.now() + timedelta(minutes=quote['duration_min'])
            dest_addr = (
                f"Retiro en {dest_branch.name} — {dest_branch.address}"
                if (delivery_modality == 'pickup_office' and dest_branch)
                else (request.POST.get('destination_address', '').strip() or 'Destino seleccionado en mapa')
            )

            payment_method = (request.POST.get('payment_method') or 'pago_movil').strip()
            with transaction.atomic():
                shipment = Shipment.objects.create(
                    tenant=request.tenant,
                    external_reference=request.POST.get('external_reference', '').strip(),
                    status=initial_status,
                    shipping_scope='national',
                    payment_modality=payment_modality,
                    delivery_modality=delivery_modality,
                    package_type=package_type,
                    service_level=service_level,
                    sender_name=request.POST.get('sender_name', '').strip() or 'Cliente Taquilla',
                    sender_phone=request.POST.get('sender_phone', '').strip() or 'N/A',
                    sender_document=request.POST.get('sender_document', '').strip(),
                    recipient_name=request.POST.get('recipient_name', '').strip() or 'Destinatario',
                    recipient_phone=request.POST.get('recipient_phone', '').strip() or 'N/A',
                    recipient_document=request.POST.get('recipient_document', '').strip(),
                    recipient_email=request.POST.get('recipient_email', '').strip(),
                    origin_branch=origin_branch,
                    origin_address=request.POST.get('origin_address', '').strip() or (origin_branch.address if origin_branch else 'Origen en mapa'),
                    origin_location=Point(origin_lng, origin_lat, srid=4326),
                    destination_branch=dest_branch,
                    destination_address=dest_addr,
                    destination_location=Point(dest_lng, dest_lat, srid=4326),
                    current_location=Point(origin_lng, origin_lat, srid=4326),
                    description=request.POST.get('description', '').strip() or 'Encomienda Nacional',
                    pieces_count=pieces_count,
                    weight_kg=quote['weight_kg'],
                    length_cm=quote['length_cm'],
                    width_cm=quote['width_cm'],
                    height_cm=quote['height_cm'],
                    volumetric_weight_kg=quote['volumetric_weight_kg'],
                    chargeable_weight_kg=quote['chargeable_weight_kg'],
                    cubic_feet=quote['cubic_feet'],
                    declared_value=quote['declared_value'],
                    insurance_fee=quote['insurance_fee'],
                    cod_fee=quote['cod_fee'],
                    tariff_rule=quote['tariff_rule'],
                    quoted_price=quote['total_price'],
                    exchange_rate=quote['exchange_rate_obj'],
                    exchange_rate_value=quote['exchange_rate_value'],
                    quoted_price_bs=quote['total_price_bs'],
                    distance_km=quote['distance_km'],
                    estimated_duration_min=quote['duration_min'],
                    remaining_distance_km=quote['distance_km'],
                    remaining_eta_min=quote['duration_min'],
                    eta_timestamp=eta_ts,
                    route_geometry=quote['linestring'],
                    history_log=append_history_log('', 'Guía nacional creada y cotizada en taquilla', request.user),
                    create_by=request.user,
                )

                for p_idx, (pw, pdesc, ptype, pval) in enumerate(parsed_pieces, start=1):
                    label_default = f"Sobre #{p_idx}" if ptype == 'document' else f"Paquete #{p_idx}"
                    ShipmentPiece.objects.create(
                        tenant=request.tenant,
                        shipment=shipment,
                        piece_number=p_idx,
                        piece_type=ptype,
                        weight_kg=pw,
                        declared_value=pval,
                        description=pdesc or label_default,
                        status='registered',
                        current_branch=origin_branch,
                        create_by=request.user,
                    )

                from logistics.services.custody import initialize_shipment_legs
                initialize_shipment_legs(shipment, actor=request.user)

                pieces_summary = (
                    ' (' + ', '.join(
                        f"{'S' if pt == 'document' else 'P'}{i}: {pw} kg"
                        for i, (pw, _, pt, _) in enumerate(parsed_pieces, start=1)
                    ) + ')'
                    if len(parsed_pieces) > 1
                    else ''
                )
                ShipmentEvent.objects.create(
                    tenant=request.tenant,
                    shipment=shipment,
                    status='created',
                    title='Paquete recibido en taquilla',
                    description=(
                        f"Peso: {quote['weight_kg']} kg{pieces_summary} ({quote['weight_bracket_label']}) • "
                        f"{quote['zone_label']} • Total {quote['currency_symbol']}{quote['total_price']} "
                        f"({shipment.get_payment_modality_display()})."
                    ),
                    location=shipment.origin_location,
                    location_label=origin_branch.name if origin_branch else shipment.origin_address,
                    create_by=request.user,
                )

                raw_payments_json = (request.POST.get('payments_json') or '').strip()
                payment_note = (request.POST.get('payment_note') or '').strip()
                skip_payment = request.POST.get('skip_payment') == '1'
                payments_data = []
                if raw_payments_json and not skip_payment:
                    try:
                        payments_data = json.loads(raw_payments_json)
                    except (ValueError, UnicodeDecodeError) as exc:
                        raise ValueError("Formato de pagos inválido.") from exc

                invoice = create_invoice_for_shipment(
                    shipment=shipment,
                    quote=quote,
                    user=request.user,
                    payment_method=payment_method,
                    force_draft=bool(payments_data or skip_payment),
                )
                if payments_data:
                    invoice = process_invoice_payments(
                        invoice=invoice,
                        user=request.user,
                        payments_data=payments_data,
                        note=payment_note,
                    )

            messages.success(
                request,
                f"Envío {shipment.tracking_code} registrado y Factura Fiscal {invoice.invoice_number} emitida exitosamente.",
            )
            return redirect('logistics:shipment_detail', pk=shipment.pk)
        except Exception as exc:
            messages.error(request, f"No se pudo registrar el envío: {exc}")

    branches_json = [
        {
            'id': b.id, 'name': b.name, 'code': b.code, 'state': b.state,
            'city': b.city, 'address': b.address, 'lat': b.latitude, 'lng': b.longitude,
            'supports_pickup': b.supports_pickup,
            'branch_level': b.branch_level,
            'is_collection_center': b.is_collection_center,
            'level_label': 'Principal' if b.branch_level == 'principal' else ('Distribuidor' if b.branch_level == 'primary' else 'Sucursal'),
        }
        for b in branches if b.latitude and b.longitude
    ]

    preselected_origin_branch = (request.GET.get('origin_branch') or '').strip()
    resolved_pre_branch = (
        int(preselected_origin_branch)
        if preselected_origin_branch.isdigit()
        else user_branch_id
    )
    locked_origin_branch = Branch.objects.filter(pk=user_branch_id).first() if user_branch_id else None
    for b in branches:
        b.is_preselected = (b.id == resolved_pre_branch)
    payment_method_items = [
        {'code': code, 'label': label, 'selected': (code == 'pago_movil')}
        for code, label in Invoice.PAYMENT_METHOD_CHOICES
    ]
    payment_methods_meta = [
        {
            'code': code,
            'label': label,
            'bank_required': InvoicePayment.method_requires_bank(code),
            'is_cash': code in InvoicePayment.CASH_METHODS,
            'applies_igtf': code == 'usd_cash',
        }
        for code, label in Invoice.PAYMENT_METHOD_CHOICES
    ]
    return render(request, 'shipments/shipment_create.html', {
        'branches': branches,
        'branches_json': branches_json,
        'tariffs': tariffs,
        'preselected_origin_branch': resolved_pre_branch,
        'lock_origin_branch': bool(locked_origin_branch),
        'locked_origin_branch': locked_origin_branch,
        'payment_method_choices': Invoice.PAYMENT_METHOD_CHOICES,
        'payment_method_items': payment_method_items,
        'payment_methods_meta_json': payment_methods_meta,
        'banks_json': InvoicePayment.BANK_CHOICES,
        'sender_tp': {
            'radio_name': 'sender_taxpayer_type',
            'label_base': 'Remitente',
            'doc_field': 'sender_document',
            'name_field': 'sender_name',
            'phone_field': 'sender_phone',
            'required': True,
        },
        'recipient_tp': {
            'radio_name': 'recipient_taxpayer_type',
            'label_base': 'Destinatario',
            'doc_field': 'recipient_document',
            'name_field': 'recipient_name',
            'phone_field': 'recipient_phone',
            'required': True,
        },
    })


@login_required
@tenant_required
@requires_functionality('edit_shipments')
def shipment_edit_view(request, pk):
    """
    Edit a Shipment ONLY while it is still in its initial phase ('created' = Registrado en Taquilla).
    Once assigned, dispatched, in transit, at relay, out for delivery, or delivered, modifications are strictly BLOCKED.
    Every edit requires a mandatory reason, records full field-by-field traceability, and syncs the active Invoice.
    """
    shipment = get_object_or_404(
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'current_branch'),
        pk=pk,
    )
    if not _shipment_involves_user_branch(request.user, shipment):
        messages.error(request, 'No tienes permisos para modificar guías de otras sucursales.')
        return redirect('logistics:shipment_list')

    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if not request.user.is_super_admin and request.user.branch_id and shipment.origin_branch_id != request.user.branch_id:
        msg = 'Solo la sucursal de origen puede modificar los datos de un paquete en taquilla.'
        if is_ajax:
            return JsonResponse({'success': False, 'error': msg}, status=403)
        messages.error(request, msg)
        return redirect('logistics:shipment_detail', pk=shipment.pk)

    if not shipment.is_editable:
        msg = (
            f"Paquete bloqueado: la guía {shipment.tracking_code} ya pasó su fase inicial "
            f"(estado actual: {shipment.get_status_display()}) y está fuera de taquilla. No puede modificarse."
        )
        if is_ajax:
            return JsonResponse({'success': False, 'error': msg}, status=400)
        messages.error(request, msg)
        return redirect('logistics:shipment_detail', pk=shipment.pk)

    branches = list(Branch.objects.filter(active=True).order_by('-is_hub', 'name'))

    if request.method == 'POST':
        edit_reason = (request.POST.get('edit_reason') or '').strip()
        if not edit_reason:
            msg = 'Debes indicar el motivo de la modificación del paquete para la trazabilidad.'
            if is_ajax:
                return JsonResponse({'success': False, 'error': msg}, status=400)
            messages.error(request, msg)
            return render(request, 'shipments/shipment_edit.html', {'shipment': shipment, 'branches': branches})

        try:
            new_weight = q2(request.POST.get('weight_kg', str(shipment.weight_kg)))
            new_pieces = max(1, int(request.POST.get('pieces_count', shipment.pieces_count) or 1))
            new_declared = q2(request.POST.get('declared_value', str(shipment.declared_value)))
            new_payment_mod = request.POST.get('payment_modality', shipment.payment_modality)
            if new_payment_mod not in ('prepaid', 'cod'):
                new_payment_mod = shipment.payment_modality

            is_valid_val, val_err = validate_declared_value(new_declared, package_type=shipment.package_type)
            if not is_valid_val:
                if is_ajax:
                    return JsonResponse({'success': False, 'error': val_err}, status=400)
                messages.error(request, val_err)
                return render(request, 'shipments/shipment_edit.html', {'shipment': shipment, 'branches': branches})

            dest_branch_id = (request.POST.get('destination_branch') or '').strip()
            new_dest_branch = (
                Branch.objects.filter(pk=int(dest_branch_id)).first()
                if dest_branch_id.isdigit()
                else shipment.destination_branch
            )
            dest_lat = new_dest_branch.latitude if (new_dest_branch and new_dest_branch.location) else shipment.destination_lat
            dest_lng = new_dest_branch.longitude if (new_dest_branch and new_dest_branch.location) else shipment.destination_lng
            new_dest_addr = (
                f"Retiro en {new_dest_branch.name} — {new_dest_branch.address}"
                if new_dest_branch
                else shipment.destination_address
            )

            quote = quote_shipment(
                tenant=request.tenant,
                origin_lat=shipment.origin_lat or 10.4806,
                origin_lng=shipment.origin_lng or -66.9036,
                dest_lat=dest_lat or 10.4806,
                dest_lng=dest_lng or -66.9036,
                weight_kg=new_weight,
                service_level=shipment.service_level,
                pieces_count=new_pieces,
                package_type=shipment.package_type,
                declared_value=new_declared,
                payment_modality=new_payment_mod,
                delivery_modality=shipment.delivery_modality,
                shipping_scope=shipment.shipping_scope,
                origin_branch=shipment.origin_branch,
                dest_branch=new_dest_branch,
            )

            field_updates = [
                ('sender_name', 'Remitente', (request.POST.get('sender_name') or '').strip() or shipment.sender_name),
                ('sender_document', 'C.I. Remitente', (request.POST.get('sender_document') or '').strip()),
                ('sender_phone', 'Tel. Remitente', (request.POST.get('sender_phone') or '').strip() or shipment.sender_phone),
                ('recipient_name', 'Destinatario', (request.POST.get('recipient_name') or '').strip() or shipment.recipient_name),
                ('recipient_document', 'C.I. Destinatario', (request.POST.get('recipient_document') or '').strip()),
                ('recipient_phone', 'Tel. Destinatario', (request.POST.get('recipient_phone') or '').strip() or shipment.recipient_phone),
                ('recipient_email', 'Correo Destinatario', (request.POST.get('recipient_email') or '').strip()),
                ('description', 'Contenido', (request.POST.get('description') or '').strip() or shipment.description),
                ('external_reference', 'Referencia', (request.POST.get('external_reference') or '').strip()),
                ('pieces_count', 'Piezas', new_pieces),
                ('weight_kg', 'Peso (kg)', quote['weight_kg']),
                ('declared_value', 'Valor Declarado', quote['declared_value']),
                ('payment_modality', 'Modalidad', new_payment_mod),
            ]

            diffs = []
            for attr, label, new_val in field_updates:
                old_val = getattr(shipment, attr)
                if old_val != new_val:
                    diffs.append(f"{label}: '{old_val}' → '{new_val}'")
                    setattr(shipment, attr, new_val)

            if new_dest_branch and new_dest_branch.id != shipment.destination_branch_id:
                old_b_name = shipment.destination_branch.name if shipment.destination_branch else '—'
                diffs.append(f"Oficina Destino: '{old_b_name}' → '{new_dest_branch.name}'")
                shipment.destination_branch = new_dest_branch
                shipment.destination_address = new_dest_addr
                if new_dest_branch.location:
                    shipment.destination_location = Point(dest_lng, dest_lat, srid=4326)

            old_price = shipment.quoted_price
            shipment.chargeable_weight_kg = quote['chargeable_weight_kg']
            shipment.insurance_fee = quote['insurance_fee']
            shipment.cod_fee = quote['cod_fee']
            shipment.quoted_price = quote['total_price']
            shipment.exchange_rate = quote['exchange_rate_obj']
            shipment.exchange_rate_value = quote['exchange_rate_value']
            shipment.quoted_price_bs = quote['total_price_bs']
            shipment.distance_km = quote['distance_km']
            shipment.estimated_duration_min = quote['duration_min']
            shipment.remaining_distance_km = quote['distance_km']
            shipment.remaining_eta_min = quote['duration_min']
            shipment.route_geometry = quote['linestring']
            if shipment.quoted_price != old_price:
                diffs.append(f"Total USD: ${old_price:.2f} → ${shipment.quoted_price:.2f}")

            if not diffs:
                if is_ajax:
                    return JsonResponse({'success': True, 'no_changes': True, 'message': 'No se detectaron cambios en los datos del paquete.'})
                messages.info(request, "No se detectaron cambios en los datos del paquete.")
                return redirect('logistics:shipment_detail', pk=shipment.pk)

            diff_summary = " | ".join(diffs)
            with transaction.atomic():
                shipment.history_log = append_history_log(
                    shipment.history_log,
                    f"Paquete modificado en taquilla ({edit_reason}): {diff_summary}",
                    request.user,
                )
                shipment.save()

                ShipmentEvent.objects.create(
                    tenant=request.tenant,
                    shipment=shipment,
                    status='created',
                    title='Datos del paquete modificados en taquilla',
                    description=f"Motivo: {edit_reason} • Cambios: {diff_summary}",
                    location=shipment.origin_location,
                    location_label=shipment.origin_address,
                    create_by=request.user,
                )

                sync_invoice_from_shipment(shipment, quote, request.user, reason=edit_reason)

            if is_ajax:
                return JsonResponse({
                    'success': True,
                    'message': f"Paquete {shipment.tracking_code} actualizado y su factura fiscal sincronizada.",
                })
            messages.success(
                request,
                f"Paquete {shipment.tracking_code} actualizado y su factura fiscal sincronizada con trazabilidad completa.",
            )
            return redirect('logistics:shipment_detail', pk=shipment.pk)
        except Exception as exc:
            if is_ajax:
                return JsonResponse({'success': False, 'error': str(exc)}, status=400)
            messages.error(request, f"No se pudo modificar el paquete: {exc}")

    edit_ctx = {
        'shipment': shipment,
        'branches': branches,
        'sender_tp': {
            'radio_name': 'sender_taxpayer_type',
            'label_base': 'Remitente',
            'doc_field': 'sender_document',
            'doc_value': shipment.sender_document,
            'name_field': 'sender_name',
            'name_value': shipment.sender_name,
            'phone_field': 'sender_phone',
            'phone_value': shipment.sender_phone,
            'required': True,
        },
        'recipient_tp': {
            'radio_name': 'recipient_taxpayer_type',
            'label_base': 'Destinatario',
            'doc_field': 'recipient_document',
            'doc_value': shipment.recipient_document,
            'name_field': 'recipient_name',
            'name_value': shipment.recipient_name,
            'phone_field': 'recipient_phone',
            'phone_value': shipment.recipient_phone,
            'required': True,
        },
    }
    return render(request, 'shipments/shipment_edit.html', edit_ctx)


def _shipment_involves_user_branch(user, shipment) -> bool:
    """
    Branch privacy rule: a branch-bound employee (Gerente / Taquilla / Conductor) can ONLY access
    shipments where their branch is involved (origin, destination, or current relay custody),
    or assigned directly to them as driver.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin or not user.branch_id:
        return True
    if user.role == 'driver' and shipment.assigned_driver_id == user.id:
        return True
    return user.branch_id in (
        shipment.origin_branch_id,
        shipment.destination_branch_id,
        shipment.current_branch_id,
        shipment.target_branch_id,
    )


@login_required
@tenant_required
@requires_functionality('view_shipments')
def shipment_detail_view(request, pk):
    shipment = get_object_or_404(
        Shipment.objects.select_related(
            'origin_branch', 'destination_branch', 'current_branch',
            'assigned_driver', 'assigned_vehicle', 'tariff_rule',
            'create_by', 'recipient_notified_by', 'delivered_by',
        ),
        pk=pk,
    )
    if not _shipment_involves_user_branch(request.user, shipment):
        messages.error(request, 'Solo puedes consultar guías donde esté involucrada tu sucursal.')
        return redirect('logistics:shipment_list')

    events = (
        shipment.events
        .select_related('create_by', 'create_by__branch', 'vehicle')
        .exclude(location_label='En recorrido GPS')
        .order_by('create_date', 'id')
    )
    drivers = User.objects.filter(tenant=request.tenant, role='driver', is_active=True)
    vehicles = Vehicle.objects.filter(active=True)
    if not request.user.is_super_admin and request.user.branch_id:
        drivers = drivers.filter(branch_id=request.user.branch_id)
        vehicles = vehicles.filter(home_branch_id=request.user.branch_id)
    tracking_url = request.build_absolute_uri(reverse('logistics:public_tracking_detail', args=[shipment.tracking_code]))

    invoices = list(shipment.invoices.select_related('branch', 'cancelled_by').all())
    active_invoice = next((inv for inv in invoices if inv.state != 'cancel'), invoices[0] if invoices else None)
    pieces = list(shipment.pieces.select_related('current_branch', 'last_inspected_by').order_by('piece_number', 'id'))
    missing_pieces_count = sum(1 for p in pieces if p.status == 'missing')
    legs = list(
        shipment.legs.select_related(
            'from_branch', 'to_branch', 'driver', 'vehicle', 'dispatched_by', 'received_by', 'manifest'
        ).order_by('leg_number', 'id')
    )
    relay_plan = None
    if shipment.origin_branch and shipment.destination_branch:
        try:
            from logistics.services.pricing import plan_multi_leg_hub_route
            relay_plan = plan_multi_leg_hub_route(shipment.origin_branch, shipment.destination_branch)
        except Exception:
            relay_plan = None

    from logistics.services.custody import build_shipment_fsm_state
    fsm_state = build_shipment_fsm_state(shipment, request.user)
    can_deliver_counter = fsm_state['can_deliver']

    from logistics.services.tracking_sse import (
        get_shipment_relay_points,
        get_shipment_route_coords_through_relays,
    )
    relay_points_json = get_shipment_relay_points(shipment, relay_plan=relay_plan)
    route_coords = get_shipment_route_coords_through_relays(shipment, relay_points=relay_points_json)

    return render(request, 'shipments/shipment_detail.html', {
        'shipment': shipment,
        'events': events,
        'drivers': drivers,
        'vehicles': vehicles,
        'tracking_url': tracking_url,
        'route_coords': route_coords,
        'relay_points_json': relay_points_json,
        'status_choices': [(c, l) for c, l in Shipment.STATUS_CHOICES if c not in ('out_for_delivery', 'damaged_return')],
        'active_invoice': active_invoice,
        'invoices': invoices,
        'pieces': pieces,
        'missing_pieces_count': missing_pieces_count,
        'legs': legs,
        'relay_plan': relay_plan,
        'can_deliver_counter': can_deliver_counter,
        'fsm_state': fsm_state,
    })


@login_required
@tenant_required
def shipment_label_pdf_view(request, pk):
    shipment = get_object_or_404(Shipment.objects.select_related('tenant'), pk=pk)
    if not _shipment_involves_user_branch(request.user, shipment):
        messages.error(request, 'No tienes permisos para descargar guías donde no participa tu sucursal.')
        return redirect('logistics:shipment_list')
    tracking_url = request.build_absolute_uri(reverse('logistics:public_tracking_detail', args=[shipment.tracking_code]))
    pdf_bytes = generate_shipping_label_pdf(shipment, tracking_url)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="guia-{shipment.tracking_code}.pdf"'
    return response


@login_required
@tenant_required
def api_quote_shipment(request):
    """AJAX endpoint for live dynamic rate, volumetric weight, SPE insurance, COD, & OSRM routing."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)
    try:
        body = json.loads(request.body)
        package_type = body.get('package_type', 'merchandise')
        declared_value = q2(body.get('declared_value', '0.00'))
        is_valid_val, val_err = validate_declared_value(declared_value, package_type=package_type)
        if not is_valid_val:
            return JsonResponse({'success': False, 'error': val_err}, status=400)
        origin_branch_id = body.get('origin_branch_id')
        dest_branch_id = body.get('dest_branch_id')
        origin_branch = Branch.objects.filter(pk=origin_branch_id).first() if origin_branch_id else None
        dest_branch = Branch.objects.filter(pk=dest_branch_id).first() if dest_branch_id else None

        raw_weights = body.get('pieces_weights')
        if isinstance(raw_weights, list) and len(raw_weights) > 0:
            valid_w = [q2(w) for w in raw_weights if q2(w) > 0]
            eff_weight = q2(sum(valid_w, Decimal('0.00'))) if valid_w else q2(body.get('weight_kg', '1.00'))
            eff_pieces = len(valid_w) if valid_w else int(body.get('pieces_count', 1) or 1)
        else:
            eff_weight = q2(body.get('weight_kg', '1.00'))
            eff_pieces = int(body.get('pieces_count', 1) or 1)

        quote = quote_shipment(
            tenant=request.tenant,
            origin_lat=float(body['origin_lat']),
            origin_lng=float(body['origin_lng']),
            dest_lat=float(body['dest_lat']),
            dest_lng=float(body['dest_lng']),
            weight_kg=eff_weight,
            service_level=body.get('service_level', 'standard'),
            pieces_count=eff_pieces,
            package_type=package_type,
            declared_value=declared_value,
            payment_modality=body.get('payment_modality', 'prepaid'),
            delivery_modality=body.get('delivery_modality', 'pickup_office'),
            shipping_scope=body.get('shipping_scope', 'national'),
            origin_branch=origin_branch,
            dest_branch=dest_branch,
        )

        nearest = quote['nearest_branch']
        route_plan = plan_multi_leg_hub_route(origin_branch, dest_branch)
        coords_latlng = quote['coords_latlng']
        if route_plan.get('relay_branch_ids') and len(route_plan.get('waypoints_latlng') or []) >= 3:
            from logistics.services.routing import calculate_multi_waypoint_route
            relay_route = calculate_multi_waypoint_route(route_plan['waypoints_latlng'])
            if relay_route and relay_route.get('coords_latlng'):
                coords_latlng = relay_route['coords_latlng']
        return JsonResponse({
            'success': True,
            'quote': {
                'route_plan': route_plan,
                'tariff_name': quote['tariff_name'],
                'currency_symbol': quote['currency_symbol'],
                'distance_km': float(quote['distance_km']),
                'duration_min': quote['duration_min'],
                'zone': quote['zone'],
                'zone_label': quote['zone_label'],
                'estimated_days_label': route_plan.get('estimated_days_label') or quote.get('estimated_days_label', '1 a 2 días hábiles'),
                'weight_bracket_label': quote['weight_bracket_label'],
                'extra_kg_rate_usd': float(quote['extra_kg_rate_usd']),
                'fpo_applicable': quote['fpo_applicable'],
                'weight_kg': float(quote['weight_kg']),
                'volumetric_weight_kg': float(quote['volumetric_weight_kg']),
                'chargeable_weight_kg': float(quote['chargeable_weight_kg']),
                'billing_basis': quote['billing_basis'],
                'cubic_feet': float(quote['cubic_feet']),
                'billable_cubic_feet': float(quote['billable_cubic_feet']),
                'volumetric_divisor': quote['volumetric_divisor'],
                'base_price': float(quote['base_price']),
                'distance_cost': float(quote['distance_cost']),
                'weight_cost': float(quote['weight_cost']),
                'multiplier': float(quote['multiplier']),
                'freight_subtotal': float(quote['freight_subtotal']),
                'freight_total': float(quote['freight_total']),
                'door_to_door_fee': float(quote['door_to_door_fee']),
                'insurance_rate_pct': float(quote['insurance_rate_pct']),
                'insurance_fee': float(quote['insurance_fee']),
                'cod_surcharge_pct': float(quote['cod_surcharge_pct']),
                'cod_fee': float(quote['cod_fee']),
                'subtotal': float(quote['subtotal']),
                'iva_rate_pct': float(quote['iva_rate_pct']),
                'iva_fee': float(quote['iva_fee']),
                'postal_stamp_rate_pct': float(quote['postal_stamp_rate_pct']),
                'postal_stamp_fee': float(quote['postal_stamp_fee']),
                'total_price': float(quote['total_price']),
                'exchange_rate_value': float(quote['exchange_rate_value']),
                'exchange_rate_display': quote['exchange_rate_display'],
                'exchange_rate_date': quote['exchange_rate_date'],
                'exchange_rate_source': quote['exchange_rate_source'],
                'freight_subtotal_bs': float(quote['freight_subtotal_bs']),
                'freight_total_bs': float(quote['freight_total_bs']),
                'door_to_door_fee_bs': float(quote['door_to_door_fee_bs']),
                'insurance_fee_bs': float(quote['insurance_fee_bs']),
                'cod_fee_bs': float(quote['cod_fee_bs']),
                'subtotal_bs': float(quote['subtotal_bs']),
                'iva_fee_bs': float(quote['iva_fee_bs']),
                'postal_stamp_fee_bs': float(quote['postal_stamp_fee_bs']),
                'total_price_bs': float(quote['total_price_bs']),
                'provider': quote['provider'],
                'coords_latlng': coords_latlng,
                'nearest_branch': {
                    'id': nearest['id'],
                    'name': nearest['name'],
                    'code': nearest['code'],
                    'distance_km': float(nearest['distance_km']),
                } if nearest else None,
            },
        })
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=400)


@login_required
@tenant_required
@requires_functionality('edit_shipments')
def api_update_shipment_status(request, pk):
    return JsonResponse({
        'success': False,
        'error': (
            'Candado FSM activo: no se permite cambiar el estado directamente desde el cliente. '
            'Usa las acciones de Depósito, Conductor o Taquilla.'
        ),
    }, status=403)


@login_required
@tenant_required
def api_scan_shipment_piece_view(request, pk):
    """Golden-Rule piece-by-piece QR scan endpoint (/api/shipments/<pk>/scan-piece/)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    shipment = get_object_or_404(Shipment, pk=pk)
    if not _shipment_involves_user_branch(request.user, shipment):
        return JsonResponse({'success': False, 'error': 'Candado de Sucursal: no participas en esta guía.'}, status=403)

    try:
        from django.core.exceptions import PermissionDenied, ValidationError
        from logistics.services.custody import scan_piece_for_step

        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST
        piece_ref = data.get('piece_code') or data.get('piece_id') or ''
        action = data.get('action') or 'receive'
        note = (data.get('note') or '').strip()

        res = scan_piece_for_step(
            shipment=shipment,
            piece_code_or_id=piece_ref,
            action=action,
            actor=request.user,
            branch=request.user.branch,
            note=note,
        )
        return JsonResponse({
            'success': True,
            'message': res['message'],
            'scanned_count': res['scanned_count'],
            'total_count': res['total_count'],
            'completed': res['completed'],
            'shipment_status': res['shipment_status'],
            'piece_code': res['piece'].piece_code,
            'piece_status': res['piece'].status,
            'piece_status_display': res['piece'].get_status_display(),
        })
    except PermissionDenied as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=403)
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        return JsonResponse({'success': False, 'error': msg}, status=400)
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=400)


@login_required
@tenant_required
@requires_functionality('view_shipments')
def api_shipment_detail_json(request, pk):
    shipment = get_object_or_404(
        Shipment.objects.select_related(
            'origin_branch', 'destination_branch', 'current_branch',
            'assigned_driver', 'assigned_vehicle', 'create_by',
        ),
        pk=pk,
    )
    if not _shipment_involves_user_branch(request.user, shipment):
        return JsonResponse({'success': False, 'error': 'Sin acceso a esta guía.'}, status=403)

    invoices = list(shipment.invoices.all())
    active_invoice = next((inv for inv in invoices if inv.state != 'cancel'), invoices[0] if invoices else None)

    pieces = [
        {
            'code': p.piece_code,
            'status': p.status,
            'status_display': p.get_status_display(),
            'branch': p.current_branch.name if p.current_branch else '—',
        }
        for p in shipment.pieces.select_related('current_branch').order_by('piece_number', 'id')
    ]

    legs = [
        {
            'leg_number': l.leg_number,
            'from_branch': l.from_branch.name if l.from_branch else '—',
            'to_branch': l.to_branch.name if l.to_branch else '—',
            'driver': l.driver.display_name if l.driver else '—',
            'status_display': l.get_status_display(),
        }
        for l in shipment.legs.select_related('from_branch', 'to_branch', 'driver').order_by('leg_number', 'id')
    ]

    status_map = dict(Shipment.STATUS_CHOICES)
    events = [
        {
            'status_display': e.title or status_map.get(e.status, e.status),
            'note': e.description or '',
            'location_label': e.location_label or '',
            'date': timezone.localtime(e.create_date).strftime('%d/%m/%Y %H:%M') if e.create_date else '—',
            'actor': e.create_by.display_name if e.create_by else 'Sistema',
        }
        for e in shipment.events.select_related('create_by').exclude(location_label='En recorrido GPS').order_by('-create_date', '-id')[:12]
    ]

    dest_branches = [
        {'id': b.id, 'name': b.name, 'code': b.code}
        for b in Branch.objects.filter(active=True).exclude(pk=shipment.origin_branch_id).order_by('-is_hub', 'name')
    ]

    curr = getattr(request.tenant, 'currency_symbol', '$') if getattr(request, 'tenant', None) else '$'
    return JsonResponse({
        'success': True,
        'shipment': {
            'id': shipment.id,
            'tracking_code': shipment.tracking_code,
            'status': shipment.status,
            'status_label': shipment.get_status_display(),
            'payment_modality': shipment.payment_modality,
            'payment_modality_label': 'COD (Cobro en Destino)' if shipment.payment_modality == 'cod' else 'Prepagado',
            'create_date': timezone.localtime(shipment.create_date).strftime('%d/%m/%Y %H:%M') if shipment.create_date else '—',
            'origin_branch': f"{shipment.origin_branch.name} ({shipment.origin_branch.code})" if shipment.origin_branch else '—',
            'destination_branch_id': shipment.destination_branch_id,
            'destination_branch': f"{shipment.destination_branch.name} ({shipment.destination_branch.code})" if shipment.destination_branch else 'Entrega directa',
            'current_branch': f"{shipment.current_branch.name} ({shipment.current_branch.code})" if shipment.current_branch else 'En tránsito',
            'destination_address': shipment.destination_address or '—',
            'sender_name': shipment.sender_name,
            'sender_document': shipment.sender_document or '',
            'sender_phone': shipment.sender_phone or '',
            'recipient_name': shipment.recipient_name,
            'recipient_document': shipment.recipient_document or '',
            'recipient_phone': shipment.recipient_phone or '',
            'recipient_email': shipment.recipient_email or '',
            'description': shipment.description or '',
            'external_reference': shipment.external_reference or '',
            'weight_kg': f"{shipment.weight_kg} kg",
            'weight_kg_raw': str(shipment.weight_kg),
            'pieces_count': shipment.pieces_count,
            'declared_value_raw': str(shipment.declared_value),
            'quoted_price': f"{curr} {shipment.quoted_price:,.2f}",
            'quoted_price_bs': f"Bs. {shipment.quoted_price_bs:,.2f}",
            'destination_branches': dest_branches,
            'detail_url': reverse('logistics:shipment_detail', args=[shipment.pk]),
            'can_edit': bool(shipment.is_editable and request.user.has_functionality('edit_shipments')),
            'edit_url': reverse('logistics:shipment_edit', args=[shipment.pk]),
            'label_pdf_url': reverse('logistics:shipment_label_pdf', args=[shipment.pk]),
            'tracking_url': reverse('logistics:public_tracking_detail', args=[shipment.tracking_code]),
            'invoice': {
                'id': active_invoice.pk,
                'number': active_invoice.invoice_number,
                'state': active_invoice.state,
                'state_label': active_invoice.get_state_display(),
                'pdf_url': reverse('logistics:invoice_pdf', args=[active_invoice.pk]),
                'can_cancel': bool(active_invoice.state != 'cancel' and request.user.has_functionality('cancel_invoices')),
                'cancel_url': reverse('logistics:invoice_cancel', args=[active_invoice.pk]),
            } if active_invoice else None,
            'pieces': pieces,
            'legs': legs,
            'events': events,
        },
    })
