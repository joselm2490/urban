import json
import time
from django.utils import timezone
from logistics.models import Shipment


def serialize_shipment_tracking(shipment: Shipment) -> dict:
    """Serialize full public tracking payload for initial render & live SSE updates."""
    events = list(
        shipment.events.all().order_by('-create_date', '-id')[:25]
    )
    return {
        'tracking_code': shipment.tracking_code,
        'tenant': {
            'name': shipment.tenant.name,
            'code_prefix': shipment.tenant.code_prefix,
            'primary_color': shipment.tenant.primary_color,
            'secondary_color': shipment.tenant.secondary_color,
            'currency_symbol': shipment.tenant.currency_symbol,
            'phone': shipment.tenant.phone,
        },
        'status': shipment.status,
        'status_display': shipment.get_status_display(),
        'shipping_scope': shipment.shipping_scope,
        'shipping_scope_display': shipment.get_shipping_scope_display(),
        'payment_modality': shipment.payment_modality,
        'payment_modality_display': shipment.get_payment_modality_display(),
        'delivery_modality': shipment.delivery_modality,
        'delivery_modality_display': shipment.get_delivery_modality_display(),
        'package_type_display': shipment.get_package_type_display(),
        'service_level': shipment.service_level,
        'service_level_display': shipment.get_service_level_display(),
        'progress': shipment.progress_percentage,
        'sender_name': shipment.sender_name,
        'recipient_name': shipment.recipient_name,
        'description': shipment.description,
        'weight_kg': float(shipment.weight_kg),
        'volumetric_weight_kg': float(shipment.volumetric_weight_kg),
        'chargeable_weight_kg': float(shipment.chargeable_weight_kg),
        'destination_branch_name': shipment.destination_branch.name if shipment.destination_branch else '',
        'quoted_price': float(shipment.quoted_price),
        'quoted_price_bs': float(shipment.quoted_price_bs),
        'exchange_rate_value': float(shipment.exchange_rate_value),
        'origin': {
            'address': shipment.origin_address,
            'lat': shipment.origin_lat,
            'lng': shipment.origin_lng,
        },
        'destination': {
            'address': shipment.destination_address,
            'lat': shipment.destination_lat,
            'lng': shipment.destination_lng,
        },
        'current': {
            'lat': shipment.current_lat,
            'lng': shipment.current_lng,
        },
        'distance_km': float(shipment.distance_km),
        'estimated_duration_min': shipment.estimated_duration_min,
        'remaining_distance_km': float(shipment.remaining_distance_km),
        'remaining_eta_min': shipment.remaining_eta_min,
        'route_coords': shipment.get_route_coords_latlng(),
        'driver_name': shipment.assigned_driver.display_name if shipment.assigned_driver else 'Por asignar',
        'vehicle_label': str(shipment.assigned_vehicle) if shipment.assigned_vehicle else 'Por asignar',
        'delivered_at': timezone.localtime(shipment.delivered_at).strftime('%d/%m/%Y %H:%M') if shipment.delivered_at else None,
        'received_by_name': shipment.received_by_name or '',
        'has_signature': bool(shipment.signature_data),
        'proof_photo_url': shipment.proof_photo.url if shipment.proof_photo else None,
        'updated_at': shipment.write_date.isoformat() if shipment.write_date else '',
        'events': [
            {
                'id': ev.id,
                'status': ev.status,
                'title': ev.title,
                'description': ev.description,
                'location_label': ev.location_label,
                'timestamp': timezone.localtime(ev.create_date).strftime('%d/%m/%Y %H:%M:%S'),
            }
            for ev in events
        ],
    }


def shipment_sse_stream(tracking_code: str, max_seconds: int = 55, poll_interval: float = 1.0):
    """
    Native Django Server-Sent Events (SSE) generator.
    Streams JSON tracking snapshots immediately on connect and whenever shipment state/coords change.
    """
    start_time = time.monotonic()
    last_signature = None

    while (time.monotonic() - start_time) < max_seconds:
        shipment = (
            Shipment.all_objects.select_related('tenant', 'assigned_driver', 'assigned_vehicle')
            .prefetch_related('events')
            .filter(tracking_code__iexact=tracking_code)
            .first()
        )
        if not shipment:
            yield f"event: not_found\ndata: {json.dumps({'error': 'Guía no encontrada'})}\n\n"
            return

        latest_event = shipment.events.order_by('-id').first()
        sig = (
            shipment.status,
            round(shipment.current_lat or 0, 5),
            round(shipment.current_lng or 0, 5),
            float(shipment.remaining_distance_km),
            shipment.remaining_eta_min,
            latest_event.id if latest_event else 0,
        )

        if sig != last_signature:
            payload = serialize_shipment_tracking(shipment)
            yield f"event: shipment_update\ndata: {json.dumps(payload)}\n\n"
            last_signature = sig
            if shipment.status == 'delivered' and (time.monotonic() - start_time) > 2:
                return
        else:
            yield ": heartbeat\n\n"

        time.sleep(poll_interval)
