from datetime import timedelta
from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.db.models import Sum, Count, Q
from django.shortcuts import render, redirect
from django.utils import timezone
from logistics.models import Organization, Branch, Vehicle, Shipment, DeliveryRoute, Invoice, InvoicePayment
from logistics.services.scoping import scope_payments_for_user, scope_shipments_for_user, user_branch_scope_id


@login_required
def dashboard_view(request):
    user = request.user

    # Route non-superadmin users to the operational landing page matching their active functionalities
    if not user.is_super_admin:
        has_branch_portal = user.has_functionality('operate_branch', allow_superuser=False)
        has_warehouse = user.has_functionality('operate_warehouse', allow_superuser=False)
        has_driver_app = user.has_functionality('access_driver_app', allow_superuser=False)
        if not has_branch_portal:
            if has_warehouse:
                return redirect('logistics:warehouse_portal')
            if has_driver_app:
                return redirect('logistics:driver_dashboard')

    tenant = getattr(request, 'tenant', None)

    # Global Super Admin Console: Strictly separates (1) Red Logística URBAN & Afiliados vs (2) Alquiler de Sistema SaaS
    if user.is_super_admin and tenant is None:
        urban_org = (
            Organization.objects.filter(organization_type='urban_network').order_by('id').first()
            or Organization.objects.filter(active=True).order_by('id').first()
        )
        urban_branches_qs = Branch.all_objects.filter(tenant=urban_org) if urban_org else Branch.all_objects.none()
        urban_own_branches = list(urban_branches_qs.filter(branch_type='own', active=True).order_by('-is_hub', 'city'))
        urban_franchise_branches = list(urban_branches_qs.filter(branch_type='franchise', active=True).order_by('city'))
        urban_shipments_qs = Shipment.all_objects.filter(tenant=urban_org) if urban_org else Shipment.all_objects.none()
        urban_shipments_count = urban_shipments_qs.count()
        urban_gmv = urban_shipments_qs.exclude(status='cancelled').aggregate(total=Sum('quoted_price'))['total'] or Decimal('0.00')
        franchise_monthly_revenue = sum((b.franchise_monthly_fee for b in urban_franchise_branches), Decimal('0.00'))

        rental_orgs = list(
            Organization.objects.filter(organization_type='saas_rental')
            .select_related('plan')
            .annotate(
                shipments_count=Count('shipments', distinct=True),
                branches_count=Count('branchs', distinct=True),
                vehicles_count=Count('vehicles', distinct=True),
            )
            .order_by('-active', 'name')
        )
        active_rental_orgs = sum(1 for o in rental_orgs if o.active)
        rental_mrr = sum((o.plan.monthly_price for o in rental_orgs if o.active and o.plan), Decimal('0.00'))

        recent_shipments = urban_shipments_qs.select_related('tenant', 'origin_branch', 'destination_branch').order_by('-create_date')[:8]
        from .pagination import paginate_queryset
        rental_page_obj, rental_per_page = paginate_queryset(request, rental_orgs)

        return render(request, 'dashboard_saas.html', {
            'urban_org': urban_org,
            'urban_own_branches': urban_own_branches,
            'urban_franchise_branches': urban_franchise_branches,
            'urban_shipments_count': urban_shipments_count,
            'urban_gmv': urban_gmv,
            'franchise_monthly_revenue': franchise_monthly_revenue,
            'rental_orgs': rental_page_obj.object_list,
            'rental_page_obj': rental_page_obj,
            'rental_per_page': rental_per_page,
            'active_rental_orgs': active_rental_orgs,
            'total_rental_orgs': len(rental_orgs),
            'rental_mrr': rental_mrr,
            'recent_shipments': recent_shipments,
        })

    # Tenant-Scoped Operational Dashboard: unify /panel/ with the branch operational & financial panel
    target_branch = None
    if not user.is_super_admin and user.has_functionality('operate_branch', allow_superuser=False):
        if user.branch_id:
            target_branch = Branch.objects.filter(pk=user.branch_id, active=True).first()
        else:
            target_branch = Branch.objects.filter(active=True).order_by('-is_hub', 'id').first()
    elif user.is_super_admin:
        target_branch = Branch.objects.filter(active=True).order_by('-is_hub', 'id').first()

    if target_branch:
        from logistics.views.branches import branch_portal_view
        return branch_portal_view(request, pk=target_branch.pk)

    scoped_branch_id = user_branch_scope_id(user)
    user_branch = user.branch if scoped_branch_id else None

    shipments_qs = scope_shipments_for_user(
        Shipment.objects.select_related('assigned_driver', 'assigned_vehicle', 'origin_branch', 'destination_branch'),
        user,
    )
    total_shipments = shipments_qs.count()
    pending_count = shipments_qs.filter(status='created').count()
    in_transit_count = shipments_qs.filter(status__in=['assigned', 'in_transit', 'at_relay_branch', 'out_for_delivery']).count()
    delivered_count = shipments_qs.filter(status='delivered').count()
    total_revenue = shipments_qs.exclude(status='cancelled').aggregate(total=Sum('quoted_price'))['total'] or Decimal('0.00')

    branches = [user_branch] if user_branch else list(Branch.objects.filter(active=True))
    vehicles_qs = Vehicle.objects.filter(active=True)
    if user_branch:
        vehicles_qs = vehicles_qs.filter(home_branch=user_branch)
    vehicles_available = vehicles_qs.filter(status='available').count()
    vehicles_total = vehicles_qs.count()

    active_routes_qs = DeliveryRoute.objects.select_related('driver', 'vehicle').filter(
        status__in=['planned', 'optimized', 'in_progress']
    )
    if user_branch:
        active_routes_qs = active_routes_qs.filter(origin_branch=user_branch)
    active_routes = active_routes_qs[:5]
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

    now = timezone.now()
    stalled_warehouse_count = shipments_qs.filter(
        status__in=['created', 'at_relay_branch'],
        write_date__lt=now - timedelta(hours=24),
    ).count()
    overdue_pickup_count = shipments_qs.filter(
        status='at_destination_branch',
        write_date__lt=now - timedelta(hours=72),
    ).count()

    today = timezone.localdate()
    today_payments = scope_payments_for_user(
        InvoicePayment.objects.filter(payment_date=today).exclude(invoice__state='cancel'),
        user,
    )
    method_labels = dict(Invoice.PAYMENT_METHOD_CHOICES)
    by_method = (
        today_payments.values('payment_method')
        .annotate(c=Count('id'), bs=Sum('amount_bs'), usd=Sum('amount_usd'))
        .order_by('-bs')
    )
    today_cash_rows = [
        {
            'label': method_labels.get(row['payment_method'], row['payment_method']),
            'count': row['c'],
            'bs': row['bs'] or Decimal('0.00'),
            'usd': row['usd'] or Decimal('0.00'),
        }
        for row in by_method
    ]
    today_cash_total_bs = sum((r['bs'] for r in today_cash_rows), Decimal('0.00'))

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
        'stalled_warehouse_count': stalled_warehouse_count,
        'overdue_pickup_count': overdue_pickup_count,
        'today_cash_rows': today_cash_rows,
        'today_cash_total_bs': today_cash_total_bs,
        'today_iso': today.isoformat(),
    })
