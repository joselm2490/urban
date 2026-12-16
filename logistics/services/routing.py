import hashlib
import math
from decimal import Decimal
import requests
from django.conf import settings
from logistics.utils.geo import GeoLineString as LineString
from django.core.cache import cache
from logistics.utils.decimal_utils import q2

ROUTE_CACHE_TTL = 60 * 60 * 24  # 24 hours in-memory cache per office-to-office route


def _route_cache_key(prefix: str, coords_pairs) -> str:
    sig = ";".join(f"{round(float(lat), 4)},{round(float(lng), 4)}" for lat, lng in coords_pairs)
    digest = hashlib.md5(sig.encode('utf-8')).hexdigest()
    return f"urban_route:{prefix}:{digest}"


def haversine_km(lat1, lng1, lat2, lng2) -> float:
    """Great-circle distance in kilometers between two WGS84 coordinates."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return r * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _interpolate_path(lat1, lng1, lat2, lng2, steps=18):
    """Generate smooth intermediate (lng, lat) points for fallback routing."""
    coords = []
    for i in range(steps + 1):
        t = i / float(steps)
        # Subtle curve offset for realistic map rendering when offline
        curve = math.sin(t * math.pi) * 0.0018
        lat = lat1 + (lat2 - lat1) * t + curve
        lng = lng1 + (lng2 - lng1) * t - (curve * 0.6)
        coords.append((round(lng, 6), round(lat, 6)))
    return coords


def calculate_route(origin_lat, origin_lng, dest_lat, dest_lng, timeout=2.5):
    """
    Calculate real driving route, distance (km), duration (min), and PostGIS LineString
    using OSRM (/route/v1/driving/) with 24h cache and fast 2.5s timeout fallback.
    """
    o_lat, o_lng = float(origin_lat), float(origin_lng)
    d_lat, d_lng = float(dest_lat), float(dest_lng)
    ckey = _route_cache_key('direct', [(o_lat, o_lng), (d_lat, d_lng)])
    cached = cache.get(ckey)
    if cached is not None:
        return {
            'distance_km': cached['distance_km'],
            'duration_min': cached['duration_min'],
            'linestring': LineString([(c[1], c[0]) for c in cached['coords_latlng']], srid=4326),
            'coords_latlng': cached['coords_latlng'],
            'provider': cached['provider'],
        }

    osrm_base = getattr(settings, 'OSRM_BASE_URL', 'https://router.project-osrm.org')
    url = f"{osrm_base}/route/v1/driving/{o_lng},{o_lat};{d_lng},{d_lat}"

    try:
        resp = requests.get(
            url,
            params={'overview': 'simplified', 'geometries': 'geojson'},
            timeout=timeout,
            headers={'User-Agent': 'UrbanLogisticsSaaS/1.0'},
        )
        if resp.status_code == 200:
            payload = resp.json()
            routes = payload.get('routes') or []
            if routes:
                best = routes[0]
                raw_coords = best['geometry']['coordinates']  # [[lng, lat], ...]
                if len(raw_coords) >= 2:
                    dist_km = q2(Decimal(str(best.get('distance', 0))) / Decimal('1000'))
                    dur_min = max(1, int(round(float(best.get('duration', 60)) / 60.0)))
                    linestring = LineString([(c[0], c[1]) for c in raw_coords], srid=4326)
                    coords_latlng = [[c[1], c[0]] for c in raw_coords]
                    cache.set(ckey, {
                        'distance_km': dist_km,
                        'duration_min': dur_min,
                        'coords_latlng': coords_latlng,
                        'provider': 'osrm',
                    }, ROUTE_CACHE_TTL)
                    return {
                        'distance_km': dist_km,
                        'duration_min': dur_min,
                        'linestring': linestring,
                        'coords_latlng': coords_latlng,
                        'provider': 'osrm',
                    }
    except Exception:
        pass

    # Fallback: urban road tortuosity factor (~1.28x straight line) at ~30 km/h city average
    raw_dist = haversine_km(o_lat, o_lng, d_lat, d_lng)
    road_dist_km = q2(max(0.5, raw_dist * 1.28))
    dur_min = max(3, int(round((float(road_dist_km) / 30.0) * 60.0)))
    fallback_coords = _interpolate_path(o_lat, o_lng, d_lat, d_lng, steps=18)
    linestring = LineString(fallback_coords, srid=4326)
    coords_latlng = [[c[1], c[0]] for c in fallback_coords]

    fallback_res = {
        'distance_km': road_dist_km,
        'duration_min': dur_min,
        'coords_latlng': coords_latlng,
        'provider': 'fallback',
    }
    cache.set(ckey, fallback_res, 300)  # Cache fallback 5 min so island/offline routes never stall again

    return {
        'distance_km': road_dist_km,
        'duration_min': dur_min,
        'linestring': linestring,
        'coords_latlng': coords_latlng,
        'provider': 'fallback',
    }


def calculate_multi_waypoint_route(waypoints_latlng, timeout=2.5):
    """
    Calculate a continuous driving route passing strictly THROUGH every relay waypoint
    [origin, R1, R2, ..., destination] via OSRM with 24h cache and fast 2.5s timeout.
    """
    if not waypoints_latlng or len(waypoints_latlng) < 2:
        return None
    if len(waypoints_latlng) == 2:
        return calculate_route(
            waypoints_latlng[0][0], waypoints_latlng[0][1],
            waypoints_latlng[1][0], waypoints_latlng[1][1],
            timeout=timeout,
        )

    ckey = _route_cache_key('multi', waypoints_latlng)
    cached = cache.get(ckey)
    if cached is not None:
        return {
            'distance_km': cached['distance_km'],
            'duration_min': cached['duration_min'],
            'linestring': LineString([(c[1], c[0]) for c in cached['coords_latlng']], srid=4326),
            'coords_latlng': cached['coords_latlng'],
            'provider': cached['provider'],
        }

    osrm_base = getattr(settings, 'OSRM_BASE_URL', 'https://router.project-osrm.org')
    coord_str = ";".join(f"{float(lng)},{float(lat)}" for lat, lng in waypoints_latlng)
    url = f"{osrm_base}/route/v1/driving/{coord_str}"
    try:
        resp = requests.get(
            url,
            params={'overview': 'simplified', 'geometries': 'geojson'},
            timeout=timeout,
            headers={'User-Agent': 'UrbanLogisticsSaaS/1.0'},
        )
        if resp.status_code == 200:
            payload = resp.json()
            routes = payload.get('routes') or []
            if routes:
                best = routes[0]
                raw_coords = best['geometry']['coordinates']
                if len(raw_coords) >= 2:
                    dist_km = q2(Decimal(str(best.get('distance', 0))) / Decimal('1000'))
                    dur_min = max(1, int(round(float(best.get('duration', 60)) / 60.0)))
                    linestring = LineString([(c[0], c[1]) for c in raw_coords], srid=4326)
                    coords_latlng = [[c[1], c[0]] for c in raw_coords]
                    cache.set(ckey, {
                        'distance_km': dist_km,
                        'duration_min': dur_min,
                        'coords_latlng': coords_latlng,
                        'provider': 'osrm',
                    }, ROUTE_CACHE_TTL)
                    return {
                        'distance_km': dist_km,
                        'duration_min': dur_min,
                        'linestring': linestring,
                        'coords_latlng': coords_latlng,
                        'provider': 'osrm',
                    }
    except Exception:
        pass

    stitched = []
    total_km = 0.0
    for i in range(len(waypoints_latlng) - 1):
        lat1, lng1 = float(waypoints_latlng[i][0]), float(waypoints_latlng[i][1])
        lat2, lng2 = float(waypoints_latlng[i + 1][0]), float(waypoints_latlng[i + 1][1])
        total_km += haversine_km(lat1, lng1, lat2, lng2) * 1.25
        seg = _interpolate_path(lat1, lng1, lat2, lng2, steps=12)
        if stitched:
            seg = seg[1:]
        stitched.extend(seg)
    road_dist_km = q2(max(0.5, total_km))
    dur_min = max(5, int(round((float(road_dist_km) / 55.0) * 60.0)))
    return {
        'distance_km': road_dist_km,
        'duration_min': dur_min,
        'linestring': LineString(stitched, srid=4326),
        'coords_latlng': [[c[1], c[0]] for c in stitched],
        'provider': 'fallback',
    }


def _sequential_distance_km(origin_lat, origin_lng, stops):
    total = 0.0
    curr_lat, curr_lng = origin_lat, origin_lng
    for s in stops:
        total += haversine_km(curr_lat, curr_lng, float(s['lat']), float(s['lng'])) * 1.28
        curr_lat, curr_lng = float(s['lat']), float(s['lng'])
    return q2(total)


def _local_tsp_order(origin_lat, origin_lng, stops):
    """Nearest-Neighbor + 2-opt local TSP solver used as offline fallback."""
    remaining = list(stops)
    ordered = []
    curr_lat, curr_lng = origin_lat, origin_lng
    while remaining:
        nearest = min(
            remaining,
            key=lambda s: haversine_km(curr_lat, curr_lng, float(s['lat']), float(s['lng'])),
        )
        ordered.append(nearest)
        remaining.remove(nearest)
        curr_lat, curr_lng = float(nearest['lat']), float(nearest['lng'])

    # 2-opt refinement pass
    n = len(ordered)
    if n >= 3:
        improved = True
        while improved:
            improved = False
            for i in range(n - 1):
                for j in range(i + 2, n):
                    candidate = ordered[:i] + list(reversed(ordered[i:j + 1])) + ordered[j + 1:]
                    if _sequential_distance_km(origin_lat, origin_lng, candidate) < _sequential_distance_km(origin_lat, origin_lng, ordered):
                        ordered = candidate
                        improved = True
    return ordered


def optimize_multi_stop_route(origin_lat, origin_lng, stops, timeout=7):
    """
    Solve Traveling Salesman Problem (TSP) for multi-stop delivery routes using OSRM /trip/v1/driving/.
    `stops` is a list of dicts: [{'id': stop_id, 'lat': float, 'lng': float}, ...]
    Returns ordered stop IDs, leg metrics, full PostGIS LineString, and estimated distance saved.
    """
    if not stops:
        return {
            'ordered_stop_ids': [],
            'legs': [],
            'total_distance_km': Decimal('0.00'),
            'estimated_duration_min': 0,
            'distance_saved_km': Decimal('0.00'),
            'linestring': None,
            'coords_latlng': [],
            'provider': 'none',
        }

    o_lat, o_lng = float(origin_lat), float(origin_lng)
    baseline_km = _sequential_distance_km(o_lat, o_lng, stops)

    if len(stops) == 1:
        single = calculate_route(o_lat, o_lng, stops[0]['lat'], stops[0]['lng'])
        return {
            'ordered_stop_ids': [stops[0]['id']],
            'legs': [{'stop_id': stops[0]['id'], 'distance_km': single['distance_km'], 'duration_min': single['duration_min']}],
            'total_distance_km': single['distance_km'],
            'estimated_duration_min': single['duration_min'],
            'distance_saved_km': Decimal('0.00'),
            'linestring': single['linestring'],
            'coords_latlng': single['coords_latlng'],
            'provider': single['provider'],
        }

    # Try OSRM Trip API (TSP optimization starting from depot/origin)
    osrm_base = getattr(settings, 'OSRM_BASE_URL', 'https://router.project-osrm.org')
    coord_pairs = [f"{o_lng},{o_lat}"] + [f"{float(s['lng'])},{float(s['lat'])}" for s in stops]
    url = f"{osrm_base}/trip/v1/driving/{';'.join(coord_pairs)}"

    try:
        resp = requests.get(
            url,
            params={
                'source': 'first',
                'roundtrip': 'false',
                'overview': 'full',
                'geometries': 'geojson',
            },
            timeout=timeout,
            headers={'User-Agent': 'UrbanLogisticsSaaS/1.0'},
        )
        if resp.status_code == 200:
            payload = resp.json()
            trips = payload.get('trips') or []
            waypoints = payload.get('waypoints') or []
            if trips and len(waypoints) == len(stops) + 1:
                trip = trips[0]
                raw_coords = trip['geometry']['coordinates']
                # Waypoints[1:] correspond to `stops`; sort by waypoint_index
                stop_order_pairs = []
                for idx, stop in enumerate(stops):
                    wp_idx = waypoints[idx + 1].get('waypoint_index', idx + 1)
                    stop_order_pairs.append((wp_idx, stop))
                stop_order_pairs.sort(key=lambda x: x[0])
                ordered_stops = [pair[1] for pair in stop_order_pairs]

                trip_legs = trip.get('legs') or []
                legs = []
                for idx, stop in enumerate(ordered_stops):
                    leg_data = trip_legs[idx] if idx < len(trip_legs) else {}
                    legs.append({
                        'stop_id': stop['id'],
                        'distance_km': q2(Decimal(str(leg_data.get('distance', 0))) / Decimal('1000')),
                        'duration_min': max(1, int(round(float(leg_data.get('duration', 60)) / 60.0))),
                    })

                total_km = q2(Decimal(str(trip.get('distance', 0))) / Decimal('1000'))
                total_min = max(1, int(round(float(trip.get('duration', 60)) / 60.0)))
                saved_km = max(Decimal('0.00'), q2(baseline_km - total_km))
                linestring = LineString([(c[0], c[1]) for c in raw_coords], srid=4326) if len(raw_coords) >= 2 else None
                coords_latlng = [[c[1], c[0]] for c in raw_coords]

                return {
                    'ordered_stop_ids': [s['id'] for s in ordered_stops],
                    'legs': legs,
                    'total_distance_km': total_km,
                    'estimated_duration_min': total_min,
                    'distance_saved_km': saved_km,
                    'linestring': linestring,
                    'coords_latlng': coords_latlng,
                    'provider': 'osrm',
                }
    except Exception:
        pass

    # Fallback: Local Nearest-Neighbor + 2-opt TSP
    ordered_stops = _local_tsp_order(o_lat, o_lng, stops)
    all_coords = []
    legs = []
    total_km = Decimal('0.00')
    total_min = 0
    curr_lat, curr_lng = o_lat, o_lng

    for idx, s in enumerate(ordered_stops):
        s_lat, s_lng = float(s['lat']), float(s['lng'])
        seg_dist = q2(max(0.4, haversine_km(curr_lat, curr_lng, s_lat, s_lng) * 1.28))
        seg_min = max(3, int(round((float(seg_dist) / 30.0) * 60.0)))
        seg_pts = _interpolate_path(curr_lat, curr_lng, s_lat, s_lng, steps=12)
        if idx > 0 and seg_pts:
            seg_pts = seg_pts[1:]
        all_coords.extend(seg_pts)
        legs.append({'stop_id': s['id'], 'distance_km': seg_dist, 'duration_min': seg_min})
        total_km = q2(total_km + seg_dist)
        total_min += seg_min
        curr_lat, curr_lng = s_lat, s_lng

    saved_km = max(Decimal('0.00'), q2(baseline_km - total_km))
    linestring = LineString(all_coords, srid=4326) if len(all_coords) >= 2 else None
    coords_latlng = [[c[1], c[0]] for c in all_coords]

    return {
        'ordered_stop_ids': [s['id'] for s in ordered_stops],
        'legs': legs,
        'total_distance_km': total_km,
        'estimated_duration_min': total_min,
        'distance_saved_km': saved_km,
        'linestring': linestring,
        'coords_latlng': coords_latlng,
        'provider': 'fallback',
    }
