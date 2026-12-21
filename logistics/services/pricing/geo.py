import math
from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point, haversine_km
from django.db.models import Q
from logistics.models import Branch, TariffRule
from logistics.services.routing import calculate_multi_waypoint_route, calculate_route
from logistics.utils.decimal_utils import q2


def find_nearest_branch(tenant, lat, lng):
    """Find the closest active office for `tenant` using Haversine."""
    qs = Branch.all_objects.filter(active=True)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    branch = None
    best_dist = None
    for b in qs:
        if not b.location:
            continue
        d_km = haversine_km(lat, lng, b.latitude, b.longitude)
        if best_dist is None or d_km < best_dist:
            best_dist = d_km
            branch = b
    if not branch:
        return None
    dist_km = best_dist if best_dist is not None else Decimal('0.00')
    return {
        'branch': branch,
        'id': branch.id,
        'name': branch.name,
        'code': branch.code,
        'state': branch.state,
        'city': branch.city,
        'address': branch.address,
        'schedule_hours': branch.schedule_hours,
        'lat': branch.latitude,
        'lng': branch.longitude,
        'distance_km': dist_km,
    }


def search_offices(
    tenant=None,
    state='',
    city='',
    q='',
    service='',
    lat=None,
    lng=None,
    radius_km=None,
):
    """
    ZOOM-style Office Locator backed by PostGIS spatial filtering:
    Filters by tenant, state, city, keyword, service capability, and optional GPS radius in km.
    """
    qs = Branch.all_objects.select_related('tenant', 'parent_hub').filter(active=True, tenant__active=True)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    if state:
        qs = qs.filter(state__iexact=state.strip())
    if city:
        qs = qs.filter(city__icontains=city.strip())
    if q:
        term = q.strip()
        qs = qs.filter(
            Q(name__icontains=term)
            | Q(code__icontains=term)
            | Q(state__icontains=term)
            | Q(city__icontains=term)
            | Q(address__icontains=term)
        )
    if service == 'national':
        qs = qs.filter(supports_national=True)
    elif service == 'pickup':
        qs = qs.filter(supports_pickup=True)
    elif service == 'cod':
        qs = qs.filter(supports_cod=True)
    elif service == 'door_to_door':
        qs = qs.filter(supports_door_to_door=True)
    elif service == 'international':
        qs = qs.filter(supports_international=True)

    if lat is not None and lng is not None:
        from django.db.models import Case, IntegerField, Value, When
        ref_lat, ref_lng = float(lat), float(lng)
        max_km = float(radius_km) if radius_km and float(radius_km) > 0 else None
        scored = []
        for b in qs:
            if not b.location:
                continue
            d_km = _haversine_km(ref_lat, ref_lng, b.latitude, b.longitude)
            if max_km is not None and d_km > max_km:
                continue
            scored.append((d_km, b.pk))
        scored.sort(key=lambda item: item[0])
        ordered_pks = [pk for _, pk in scored]
        if not ordered_pks:
            return Branch.all_objects.none()
        ordering = Case(
            *[When(pk=pk, then=Value(idx)) for idx, pk in enumerate(ordered_pks)],
            output_field=IntegerField(),
        )
        return qs.filter(pk__in=ordered_pks).order_by(ordering)
    else:
        qs = qs.order_by('-is_hub', 'state', 'city', 'name')

    return qs




def _haversine_km(lat1, lng1, lat2, lng2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return r * 2.0 * math.asin(math.sqrt(a))


def plan_multi_leg_hub_route(origin_branch, dest_branch):
    """
    Build a realistic multi-leg Hub & Spoke relay plan between `origin_branch` and `dest_branch`
    so a single vehicle NEVER drives 600-800+ km end-to-end when intermediate Distribution Centers
    (Principal / Primaria) exist along the corridor (e.g. Caracas -> Valencia -> Barquisimeto -> Maracaibo).
    """
    if not origin_branch or not dest_branch:
        return {'legs': [], 'relay_branch_ids': [], 'summary': '', 'total_legs': 0}

    if origin_branch.id == dest_branch.id:
        return {'legs': [], 'relay_branch_ids': [], 'summary': 'Origen y destino en la misma oficina.', 'total_legs': 0}

    def _level_tag(b):
        if b.branch_level == 'principal':
            return 'Principal'
        if b.branch_level == 'primary':
            return 'Distribuidor'
        return 'Sucursal'

    def _leg_dict(num, a, b, role_label):
        # Road distance approximation (~1.25x geodesic) for realistic per-leg km
        geo_km = _haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)
        road_km = float(q2(Decimal(str(geo_km * 1.25))))
        return {
            'leg_number': num,
            'from_id': a.id,
            'from_name': a.name,
            'from_city': a.city,
            'from_code': a.code,
            'from_level': a.branch_level,
            'from_level_label': _level_tag(a),
            'to_id': b.id,
            'to_name': b.name,
            'to_city': b.city,
            'to_code': b.code,
            'to_level': b.branch_level,
            'to_level_label': _level_tag(b),
            'distance_km': road_km,
            'role_label': role_label,
        }

    # Check if direct Secondary -> Secondary in same state <= 60 km (without closer hub)
    if origin_branch.branch_level == 'secondary' and dest_branch.branch_level == 'secondary':
        eval_info = origin_branch.evaluate_hub_and_spoke_route(dest_branch)
        if eval_info['is_direct']:
            leg = _leg_dict(1, origin_branch, dest_branch, 'Envío Directo (Mismo Estado ≤ 60 km)')
            return {
                'legs': [leg],
                'relay_branch_ids': [],
                'summary': eval_info['reason'],
                'total_legs': 1,
            }

    # Resolve entry hub (start_hub) and exit hub (end_hub)
    if origin_branch.branch_level in ('principal', 'primary'):
        start_hub = origin_branch
    else:
        start_hub = origin_branch.parent_hub or origin_branch.find_nearest_distribution_center()[0]

    if dest_branch.branch_level in ('principal', 'primary'):
        end_hub = dest_branch
    else:
        near_dest_hub, _ = dest_branch.find_nearest_distribution_center(max_km=Decimal('50.00'))
        end_hub = near_dest_hub or dest_branch.parent_hub or dest_branch.find_nearest_distribution_center()[0]

    if not start_hub or not end_hub:
        leg = _leg_dict(1, origin_branch, dest_branch, 'Envío Directo')
        return {'legs': [leg], 'relay_branch_ids': [], 'summary': 'Ruta directa.', 'total_legs': 1}

    # Dijkstra across all active Distribution Centers (Principal + Primaria) of the tenant
    # Penalizes long single-vehicle legs (d^1.6 for <=360km, d^2.2 for >360km) to favor intermediate hubs
    hubs = list(
        Branch.all_objects.filter(
            tenant_id=origin_branch.tenant_id,
            active=True,
            branch_level__in=['principal', 'primary'],
        )
    )
    hub_by_id = {h.id: h for h in hubs if h.latitude is not None and h.longitude is not None}
    hub_path = [start_hub]

    if start_hub.id != end_hub.id and start_hub.id in hub_by_id and end_hub.id in hub_by_id:
        import heapq
        dist_cost = {hid: float('inf') for hid in hub_by_id}
        prev = {}
        dist_cost[start_hub.id] = 0.0
        pq = [(0.0, start_hub.id)]
        while pq:
            cur_c, u = heapq.heappop(pq)
            if cur_c > dist_cost[u]:
                continue
            if u == end_hub.id:
                break
            hu = hub_by_id[u]
            for v, hv in hub_by_id.items():
                if v == u:
                    continue
                d = _haversine_km(hu.latitude, hu.longitude, hv.latitude, hv.longitude)
                edge_w = (d ** 1.6) if d <= 360.0 else (d ** 2.2)
                nc = cur_c + edge_w
                if nc < dist_cost[v]:
                    dist_cost[v] = nc
                    prev[v] = u
                    heapq.heappush(pq, (nc, v))

        # Reconstruct hub chain
        chain = []
        cur = end_hub.id
        while cur is not None:
            chain.append(hub_by_id[cur])
            cur = prev.get(cur)
        chain.reverse()
        if chain and chain[0].id == start_hub.id:
            hub_path = chain
        else:
            hub_path = [start_hub, end_hub]

    # Assemble full ordered node sequence: [origin] + hub_path + [dest] (deduplicating adjacent)
    nodes = [origin_branch]
    for h in hub_path:
        if h.id != nodes[-1].id:
            nodes.append(h)
    if dest_branch.id != nodes[-1].id:
        nodes.append(dest_branch)

    legs = []
    for idx in range(len(nodes) - 1):
        a, b = nodes[idx], nodes[idx + 1]
        if idx == 0 and a.branch_level == 'secondary':
            role = 'Recolección Local → Distribuidor'
        elif idx == len(nodes) - 2 and b.branch_level == 'secondary':
            role = 'Distribución Última Milla → Sucursal'
        else:
            role = 'Relevo Troncal (Cambio de Unidad)'
        legs.append(_leg_dict(idx + 1, a, b, role))

    relay_ids = [n.id for n in nodes[1:-1]]
    if relay_ids:
        relay_names = " → ".join(n.city for n in nodes[1:-1])
        summary = (
            f"Ruta optimizada en {len(legs)} tramos con relevo en Centros de Distribución ({relay_names}) "
            f"para acortar el recorrido de cada vehículo."
        )
    else:
        summary = f"Ruta directa en 1 tramo entre {origin_branch.city} y {dest_branch.city}."

    total_road_km = sum(l['distance_km'] for l in legs)
    is_insular = (
        getattr(origin_branch, 'region', '') == 'insular'
        or getattr(dest_branch, 'region', '') == 'insular'
    )
    if is_insular:
        est_days_label = '3 a 5 días hábiles'
    elif len(legs) == 1 and total_road_km <= 80:
        est_days_label = '1 día hábil (24h)'
    elif len(legs) <= 2 and total_road_km <= 350:
        est_days_label = '1 a 2 días hábiles'
    elif len(legs) <= 3 and total_road_km <= 650:
        est_days_label = '2 a 3 días hábiles'
    else:
        est_days_label = '3 a 4 días hábiles'

    return {
        'legs': legs,
        'relay_branch_ids': relay_ids,
        'waypoints_latlng': [[n.latitude, n.longitude] for n in nodes if n.latitude is not None and n.longitude is not None],
        'summary': summary,
        'total_legs': len(legs),
        'estimated_days_label': est_days_label,
    }


