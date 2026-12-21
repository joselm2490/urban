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
from logistics.models import Branch, Client, Invoice, InvoicePayment, Shipment, ShipmentEvent, ShipmentPiece, TariffRule, User, Vehicle
from logistics.services.data_hygiene import ensure_data_hygiene_once
from logistics.services.invoicing import create_invoice_for_shipment, process_invoice_payments, sync_invoice_from_shipment
from logistics.services.pdf_label import generate_shipping_label_pdf
from logistics.services.pricing import plan_multi_leg_hub_route, quote_shipment, validate_declared_value
from logistics.services.scoping import filter_shipments_by_status, scope_branches_for_user, scope_shipments_for_user
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2
from logistics.utils.phone_utils import normalize_ve_phone
from ..export_utils import csv_response
from .common import _shipment_involves_user_branch


@login_required
@tenant_required
@requires_functionality('view_shipments')
def shipment_export_csv_view(request):
    """Export filtered shipments to UTF-8 CSV."""
    qs = scope_shipments_for_user(
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'current_branch').order_by('-create_date', '-id'),
        request.user,
    )

    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    payment_modality = request.GET.get('payment_modality', '').strip()
    origin_branch_filter = request.GET.get('origin_branch_id', '').strip()
    dest_branch_filter = request.GET.get('destination_branch_id', '').strip()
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
    qs = filter_shipments_by_status(qs, status_filter)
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

    headers = [
        'Guía', 'Fecha', 'Remitente', 'Doc. Remitente', 'Destinatario', 'Doc. Destinatario',
        'Origen', 'Destino', 'Pago', 'Entrega', 'Peso (kg)', 'Total (Bs)', 'Total (USD)', 'Estatus',
    ]
    rows = []
    for s in qs[:5000]:
        rows.append([
            s.tracking_code,
            timezone.localtime(s.create_date).strftime('%d/%m/%Y %H:%M') if s.create_date else '',
            s.sender_name or '',
            s.sender_document or '',
            s.recipient_name or '',
            s.recipient_document or '',
            s.origin_branch.name if s.origin_branch else '',
            s.destination_branch.name if s.destination_branch else '',
            s.get_payment_modality_display(),
            s.get_delivery_modality_display(),
            f"{s.chargeable_weight_kg:.2f}",
            f"{s.quoted_price_bs:.2f}",
            f"{s.quoted_price:.2f}",
            s.get_status_display(),
        ])
    return csv_response('guias_envios.csv', headers, rows)
@login_required
@tenant_required
@requires_functionality('view_shipments')
def shipment_list_view(request):
    ensure_data_hygiene_once()
    qs = scope_shipments_for_user(
        Shipment.objects.select_related(
            'origin_branch', 'destination_branch', 'current_branch', 'assigned_driver', 'assigned_vehicle'
        ).prefetch_related('invoices'),
        request.user,
    )

    branch_choices = scope_branches_for_user(Branch.objects.filter(active=True).order_by('city', 'name'), request.user)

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

    qs = filter_shipments_by_status(qs, status_filter)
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
    from ..pagination import paginate_queryset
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
    branches = list(Branch.objects.filter(active=True).order_by('city', 'name'))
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
                    sender_phone=normalize_ve_phone(request.POST.get('sender_phone', '').strip()) or 'N/A',
                    sender_document=request.POST.get('sender_document', '').strip(),
                    recipient_name=request.POST.get('recipient_name', '').strip() or 'Destinatario',
                    recipient_phone=normalize_ve_phone(request.POST.get('recipient_phone', '').strip()) or 'N/A',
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

                from logistics.models import Client
                Client.upsert_from_party(
                    tenant=request.tenant,
                    document=shipment.sender_document,
                    name=shipment.sender_name,
                    phone=shipment.sender_phone,
                    branch=origin_branch,
                    user=request.user,
                )
                Client.upsert_from_party(
                    tenant=request.tenant,
                    document=shipment.recipient_document,
                    name=shipment.recipient_name,
                    phone=shipment.recipient_phone,
                    email=shipment.recipient_email,
                    address=shipment.destination_address,
                    branch=origin_branch,
                    user=request.user,
                )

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
                if shipment.sender_document:
                    Client.upsert_from_party(
                        tenant=request.tenant,
                        document=shipment.sender_document,
                        name=shipment.sender_name,
                        phone=shipment.sender_phone,
                        branch=shipment.origin_branch,
                        user=request.user,
                    )
                if shipment.recipient_document:
                    Client.upsert_from_party(
                        tenant=request.tenant,
                        document=shipment.recipient_document,
                        name=shipment.recipient_name,
                        phone=shipment.recipient_phone,
                        email=shipment.recipient_email,
                        address=shipment.destination_address,
                        branch=shipment.origin_branch,
                        user=request.user,
                    )

            messages.success(
                request,
                f"Envío {shipment.tracking_code} registrado y Factura Fiscal {invoice.invoice_number} emitida exitosamente.",
            )
            return redirect(f"{reverse('logistics:shipment_create')}?created_pk={shipment.pk}")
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
    created_pk = (request.GET.get('created_pk') or '').strip()
    created_shipment = None
    created_invoice = None
    created_whatsapp_url = ''
    if created_pk.isdigit():
        created_shipment = (
            Shipment.objects.select_related('origin_branch', 'destination_branch')
            .prefetch_related('invoices')
            .filter(pk=int(created_pk))
            .first()
        )
        if created_shipment:
            created_invoice = created_shipment.invoices.order_by('-id').first()
            from urllib.parse import quote as url_quote
            track_abs = request.build_absolute_uri(
                reverse('logistics:public_tracking_detail', args=[created_shipment.tracking_code])
            )
            wa_text = (
                f"Hola {created_shipment.recipient_name}, tu envío UrbiKargo "
                f"({created_shipment.tracking_code}) hacia {created_shipment.destination_branch.city if created_shipment.destination_branch else 'oficina'} "
                f"fue registrado. Rastréalo aquí: {track_abs}"
            )
            digits = ''.join(ch for ch in (created_shipment.recipient_phone or '') if ch.isdigit())
            wa_phone = f"58{digits[1:]}" if digits.startswith('0') and len(digits) == 11 else digits
            created_whatsapp_url = f"https://wa.me/{wa_phone}?text={url_quote(wa_text)}"

    repeat_pk = (request.GET.get('repeat_pk') or '').strip()
    repeat_shipment = None
    if repeat_pk.isdigit():
        cand = Shipment.objects.select_related('destination_branch').filter(pk=int(repeat_pk)).first()
        if cand and _shipment_involves_user_branch(request.user, cand):
            repeat_shipment = cand

    sender_tp = {
        'radio_name': 'sender_taxpayer_type',
        'label_base': 'Remitente',
        'doc_field': 'sender_document',
        'name_field': 'sender_name',
        'phone_field': 'sender_phone',
        'required': True,
    }
    recipient_tp = {
        'radio_name': 'recipient_taxpayer_type',
        'label_base': 'Destinatario',
        'doc_field': 'recipient_document',
        'name_field': 'recipient_name',
        'phone_field': 'recipient_phone',
        'required': True,
    }
    if repeat_shipment:
        sender_tp['doc_value'] = repeat_shipment.sender_document or ''
        sender_tp['name_value'] = repeat_shipment.sender_name or ''
        sender_tp['phone_value'] = repeat_shipment.sender_phone or ''
        recipient_tp['doc_value'] = repeat_shipment.recipient_document or ''
        recipient_tp['name_value'] = repeat_shipment.recipient_name or ''
        recipient_tp['phone_value'] = repeat_shipment.recipient_phone or ''

    return render(request, 'shipments/shipment_create.html', {
        'branches': branches,
        'branches_json': branches_json,
        'tariffs': tariffs,
        'preselected_origin_branch': resolved_pre_branch,
        'lock_origin_branch': bool(locked_origin_branch),
        'locked_origin_branch': locked_origin_branch,
        'created_shipment': created_shipment,
        'created_invoice': created_invoice,
        'created_whatsapp_url': created_whatsapp_url,
        'repeat_dest_branch_id': repeat_shipment.destination_branch_id if repeat_shipment else None,
        'payment_method_choices': Invoice.PAYMENT_METHOD_CHOICES,
        'payment_method_items': payment_method_items,
        'payment_methods_meta_json': payment_methods_meta,
        'banks_json': InvoicePayment.BANK_CHOICES,
        'sender_tp': sender_tp,
        'recipient_tp': recipient_tp,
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

    branches = list(Branch.objects.filter(active=True).order_by('city', 'name'))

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
            if shipment.origin_branch_id and new_dest_branch and new_dest_branch.id == shipment.origin_branch_id:
                err_msg = 'La Sucursal Destino debe ser distinta a la Sucursal Origen.'
                if is_ajax:
                    return JsonResponse({'success': False, 'error': err_msg}, status=400)
                messages.error(request, err_msg)
                return render(request, 'shipments/shipment_edit.html', {'shipment': shipment, 'branches': branches})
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
                ('sender_phone', 'Tel. Remitente', normalize_ve_phone(request.POST.get('sender_phone') or '') or shipment.sender_phone),
                ('recipient_name', 'Destinatario', (request.POST.get('recipient_name') or '').strip() or shipment.recipient_name),
                ('recipient_document', 'C.I. Destinatario', (request.POST.get('recipient_document') or '').strip()),
                ('recipient_phone', 'Tel. Destinatario', normalize_ve_phone(request.POST.get('recipient_phone') or '') or shipment.recipient_phone),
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

    return redirect(f"{reverse('logistics:shipment_list')}?open={shipment.pk}&edit=1")
@login_required
@tenant_required
@requires_functionality('view_shipments')
def shipment_detail_view(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    if not _shipment_involves_user_branch(request.user, shipment):
        messages.error(request, 'Solo puedes consultar guías donde esté involucrada tu sucursal.')
        return redirect('logistics:shipment_list')

    return redirect(f"{reverse('logistics:shipment_list')}?open={shipment.pk}")
@login_required
@tenant_required
def shipment_label_pdf_view(request, pk):
    shipment = get_object_or_404(Shipment.objects.select_related('tenant'), pk=pk)
    if not _shipment_involves_user_branch(request.user, shipment):
        messages.error(request, 'No tienes permisos para descargar guías donde no participa tu sucursal.')
        return redirect('logistics:shipment_list')
    tracking_url = request.build_absolute_uri(reverse('logistics:public_tracking_detail', args=[shipment.tracking_code]))
    is_thermal = (request.GET.get('format') or '').strip().lower() == 'thermal'
    pdf_bytes = generate_shipping_label_pdf(shipment, tracking_url, thermal=is_thermal)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    suffix = '-termica-4x6' if is_thermal else ''
    response['Content-Disposition'] = f'inline; filename="guia-{shipment.tracking_code}{suffix}.pdf"'
    return response
