from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.db.models import Sum, Count
from django.shortcuts import render, redirect
from logistics.models import Organization, Branch, Vehicle, Shipment, DeliveryRoute


@login_required
def dashboard_view(request):
    user = request.user

    # Drivers always go directly to their simplified mobile delivery screen
    if user.role == 'driver' and not user.is_super_admin:
        return redirect('logistics:driver_dashboard')

    tenant = getattr(request, 'tenant', None)

    # Global Super Admin SaaS Dashboard (when no tenant preview is active)
    if user.is_super_admin and tenant is None:
        orgs = Organization.objects.select_related('plan').annotate(
            shipments_count=Count('shipments', distinct=True),
            branches_count=Count('branchs', distinct=True),
            vehicles_count=Count('vehicles', distinct=True),
        ).order_by('-active', 'name')

        total_orgs = orgs.count()
        active_orgs = orgs.filter(active=True).count()
        total_shipments = Shipment.all_objects.count()
        delivered_shipments = Shipment.all_objects.filter(status='delivered').count()
        in_transit_shipments = Shipment.all_objects.filter(status__in=['in_transit', 'out_for_delivery']).count()
        mrr = sum((o.plan.monthly_price for o in orgs if o.active and o.plan), Decimal('0.00'))
        total_gmv = Shipment.all_objects.aggregate(total=Sum('quoted_price'))['total'] or Decimal('0.00')
        recent_shipments = Shipment.all_objects.select_related('tenant', 'assigned_driver').order_by('-create_date')[:8]

        return render(request, 'dashboard_saas.html', {
            'orgs': orgs,
            'total_orgs': total_orgs,
            'active_orgs': active_orgs,
            'total_shipments': total_shipments,
            'delivered_shipments': delivered_shipments,
            'in_transit_shipments': in_transit_shipments,
            'mrr': mrr,
            'total_gmv': total_gmv,
            'recent_shipments': recent_shipments,
        })

    # Tenant-Scoped Operational Dashboard (Company Admin / Dispatcher / Super Admin in tenant preview)
    shipments_qs = Shipment.objects.select_related('assigned_driver', 'assigned_vehicle', 'origin_branch')
    total_shipments = shipments_qs.count()
    pending_count = shipments_qs.filter(status='created').count()
    in_transit_count = shipments_qs.filter(status__in=['assigned', 'in_transit', 'out_for_delivery']).count()
    delivered_count = shipments_qs.filter(status='delivered').count()
    total_revenue = shipments_qs.exclude(status='cancelled').aggregate(total=Sum('quoted_price'))['total'] or Decimal('0.00')

    branches = list(Branch.objects.filter(active=True))
    vehicles_available = Vehicle.objects.filter(active=True, status='available').count()
    vehicles_total = Vehicle.objects.filter(active=True).count()
    active_routes = DeliveryRoute.objects.select_related('driver', 'vehicle').filter(
        status__in=['planned', 'optimized', 'in_progress']
    )[:5]
    recent_shipments = list(shipments_qs[:8])

    map_points = [
        {
            'type': 'branch',
            'label': b.name,
            'sub': f"{b.code} • {b.city}",
            'lat': b.latitude,
            'lng': b.longitude,
        }
        for b in branches if b.latitude and b.longitude
    ]
    for s in shipments_qs.filter(status__in=['in_transit', 'out_for_delivery'])[:15]:
        if s.current_lat and s.current_lng:
            map_points.append({
                'type': 'shipment',
                'label': s.tracking_code,
                'sub': f"{s.recipient_name} ({s.get_status_display()})",
                'lat': s.current_lat,
                'lng': s.current_lng,
                'url': f"/track/{s.tracking_code}/",
            })

    return render(request, 'dashboard_tenant.html', {
        'total_shipments': total_shipments,
        'pending_count': pending_count,
        'in_transit_count': in_transit_count,
        'delivered_count': delivered_count,
        'total_revenue': total_revenue,
        'branches_count': len(branches),
        'vehicles_available': vehicles_available,
        'vehicles_total': vehicles_total,
        'active_routes': active_routes,
        'recent_shipments': recent_shipments,
        'map_points': map_points,
    })
