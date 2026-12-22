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
from logistics.services.invoicing import create_invoice_for_shipment, process_invoice_payments, sync_invoice_from_shipment
from logistics.services.pdf_label import generate_shipping_label_pdf
from logistics.services.pricing import plan_multi_leg_hub_route, quote_shipment, validate_declared_value
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2
from .common import _shipment_involves_user_branch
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
                'remaining_bs': float(active_invoice.residual_bs),
                'remaining_usd': float(active_invoice.residual_usd),
                'pdf_url': reverse('logistics:invoice_pdf', args=[active_invoice.pk]),
                'can_cancel': bool(active_invoice.state != 'cancel' and request.user.has_functionality('cancel_invoices')),
                'cancel_url': reverse('logistics:invoice_cancel', args=[active_invoice.pk]),
            } if active_invoice else None,
            'pieces': pieces,
            'legs': legs,
            'events': events,
        },
    })


@login_required
@tenant_required
@requires_functionality('view_shipments')
def api_deliver_shipment_counter(request, pk):
    """Unified 1-step counter delivery: collects pending COD invoice payment (if any) and marks shipment delivered."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido.'}, status=405)

    shipment = get_object_or_404(
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'current_branch').prefetch_related('invoices'),
        pk=pk,
    )
    if not _shipment_involves_user_branch(request.user, shipment):
        return JsonResponse({'success': False, 'error': 'No tienes permisos para entregar envíos de otras sucursales.'}, status=403)
    if shipment.status not in ('at_destination_branch', 'out_for_delivery'):
        return JsonResponse({'success': False, 'error': f'El envío {shipment.tracking_code} no está disponible para retiro (estado: {shipment.get_status_display()}).'}, status=400)

    third_party_pickup = request.POST.get('third_party_pickup') == '1'
    received_by = (request.POST.get('received_by_name') or ('' if third_party_pickup else (shipment.recipient_name or ''))).strip()
    received_doc = (request.POST.get('received_by_document') or ('' if third_party_pickup else (shipment.recipient_document or ''))).strip()
    notes = (request.POST.get('delivery_notes') or '').strip()

    auth_doc = ''
    auth_photo = None
    if third_party_pickup:
        if not received_by:
            return JsonResponse({'success': False, 'error': 'Debes ingresar el nombre completo del tercero autorizado que retira.'}, status=400)
        doc_prefix = (request.POST.get('authorized_person_doc_prefix') or 'V').strip().upper()
        doc_digits = ''.join(ch for ch in (request.POST.get('authorized_person_doc_number') or '') if ch.isdigit())
        if doc_prefix not in ('V', 'E') or not (6 <= len(doc_digits) <= 9):
            return JsonResponse({'success': False, 'error': 'La cédula del tercero autorizado debe ser V o E con entre 6 y 9 dígitos numéricos.'}, status=400)
        auth_doc = f"{doc_prefix}-{doc_digits}"
        if not Client.all_objects.filter(tenant=shipment.tenant, document__iexact=auth_doc).exists():
            return JsonResponse({
                'success': False,
                'error': f'El tercero autorizado ({auth_doc}) no está registrado como cliente. Regístralo primero usando "Registrar Cliente".',
            }, status=400)
        auth_photo = request.FILES.get('authorization_photo')
        if not auth_photo:
            return JsonResponse({
                'success': False,
                'error': 'Para retiro por tercero autorizado es obligatorio adjuntar la foto de la autorización junto con la fotocopia de la cédula del titular.',
            }, status=400)
        received_doc = auth_doc
    elif not received_by:
        return JsonResponse({'success': False, 'error': 'Debes indicar el nombre de quien retira el paquete.'}, status=400)

    active_inv = shipment.invoices.exclude(state='cancel').order_by('-id').first()
    try:
        with transaction.atomic():
            if active_inv and active_inv.residual_bs > Decimal('0.00'):
                pm = (request.POST.get('payment_method') or '').strip()
                bank = (request.POST.get('bank_name') or '').strip()
                ref = (request.POST.get('reference') or '').strip()
                if not pm:
                    return JsonResponse({'success': False, 'error': 'Este envío tiene saldo pendiente (COD). Selecciona el método de pago para cobrar y entregar.'}, status=400)
                payments_data = [{
                    'payment_method': pm,
                    'bank_name': bank,
                    'reference': ref,
                    'payment_date': timezone.localdate().isoformat(),
                    'amount_bs': str(active_inv.residual_bs),
                }]
                process_invoice_payments(
                    invoice=active_inv,
                    user=request.user,
                    payments_data=payments_data,
                    note=f"Cobro en taquilla al entregar guía {shipment.tracking_code}",
                )

            now = timezone.now()
            dest_b = shipment.destination_branch or shipment.current_branch
            branch_label = dest_b.name if dest_b else 'oficina'
            shipment.status = 'delivered'
            shipment.delivered_at = now
            shipment.third_party_pickup = third_party_pickup
            if third_party_pickup:
                shipment.authorized_person_document = auth_doc
                shipment.authorization_photo = auth_photo
                shipment.received_by_name = f"{received_by} (Tercero autorizado C.I. {auth_doc})"
                ev_title = f"Entregado en {branch_label} (Tercero Autorizado)"
                ev_desc = (
                    f"Retirado por tercero autorizado {received_by} (C.I.: {auth_doc}) "
                    f"con autorización y fotocopia de C.I. del titular {shipment.recipient_name}. {notes}"
                ).strip()
            else:
                shipment.received_by_name = f"{received_by} ({received_doc})" if received_doc else received_by
                ev_title = f"Entregado en {branch_label} al titular"
                ev_desc = f"Retirado por titular {received_by} ({received_doc or 'S/D'}). {notes}".strip()
            shipment.delivery_notes = notes
            shipment.write_by = request.user
            shipment.history_log = append_history_log(shipment.history_log, ev_title, request.user)
            shipment.save()

            ShipmentPiece.all_objects.filter(shipment=shipment).exclude(status__in=['missing', 'damaged_rejected']).update(
                status='delivered',
                last_inspected_by=request.user,
                last_inspected_at=now,
            )
            ShipmentEvent.all_objects.create(
                tenant=shipment.tenant,
                shipment=shipment,
                status='delivered',
                title=ev_title,
                description=ev_desc,
                location=dest_b.location if dest_b else shipment.destination_location,
                location_label=f"{dest_b.name} ({dest_b.city})" if dest_b else 'Oficina Destino',
                create_by=request.user,
            )
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=400)

    return JsonResponse({
        'success': True,
        'message': f'Guía {shipment.tracking_code} entregada correctamente a {received_by}.',
    })
