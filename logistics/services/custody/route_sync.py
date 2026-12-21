"""Unified DeliveryRoute <-> DispatchManifest synchronization service."""
from django.db import transaction
from django.utils import timezone
from logistics.models import DispatchManifest
from .manifests import driver_confirm_manifest_departure


@transaction.atomic
def start_route_and_manifests(*, route, driver, vehicle=None, manifests=None, shipments=None):
    """Transition a DeliveryRoute, its associated DispatchManifests, and Shipments to in_transit in one atomic step."""
    now = timezone.now()
    route.status = 'in_progress'
    route.started_at = now
    route.save(update_fields=['status', 'started_at', 'write_date'])

    manifest_list = list(manifests) if manifests is not None else list(
        DispatchManifest.objects.filter(
            from_branch=route.origin_branch,
            driver=driver,
            status='pending_driver_check',
        ).prefetch_related('legs')
    )
    for m in manifest_list:
        if m.status == 'pending_driver_check':
            leg_ids = list(m.legs.values_list('id', flat=True))
            driver_confirm_manifest_departure(
                manifest=m,
                driver_user=driver,
                checked_leg_ids=leg_ids,
                note=f"Salida directa al iniciar Ruta {route.code}.",
            )

    ship_list = list(shipments) if shipments is not None else [st.shipment for st in route.stops.select_related('shipment')]
    for s in ship_list:
        if s.status in ('created', 'assigned', 'at_relay_branch'):
            s.status = 'in_transit'
            s.assigned_driver = driver
            if vehicle is not None:
                s.assigned_vehicle = vehicle
            s.current_branch = None
            s.save(update_fields=['status', 'assigned_driver', 'assigned_vehicle', 'current_branch', 'write_date'])
    return route
