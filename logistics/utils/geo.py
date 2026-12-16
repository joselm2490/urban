import json
import math
import struct
from decimal import Decimal
from django.db import models
from logistics.utils.decimal_utils import q2


def _parse_ewkb_hex(hex_str):
    """Decode PostGIS EWKB hex string into GeoPoint or GeoLineString (pure Python, no GDAL)."""
    if not isinstance(hex_str, str) or len(hex_str) < 18:
        return None
    try:
        raw = bytes.fromhex(hex_str)
    except ValueError:
        return None
    if len(raw) < 9:
        return None
    endian = '<' if raw[0] == 1 else '>'
    geom_type = struct.unpack(endian + 'I', raw[1:5])[0]
    has_srid = bool(geom_type & 0x20000000)
    base_type = geom_type & 0xFF
    offset = 5
    srid = 4326
    if has_srid:
        if len(raw) < offset + 4:
            return None
        srid = struct.unpack(endian + 'I', raw[offset:offset + 4])[0]
        offset += 4
    if base_type == 1 and len(raw) >= offset + 16:  # Point
        x, y = struct.unpack(endian + 'dd', raw[offset:offset + 16])
        return GeoPoint(x, y, srid=srid)
    if base_type == 2 and len(raw) >= offset + 4:  # LineString
        n = struct.unpack(endian + 'I', raw[offset:offset + 4])[0]
        offset += 4
        pts = []
        for _ in range(n):
            if len(raw) < offset + 16:
                break
            x, y = struct.unpack(endian + 'dd', raw[offset:offset + 16])
            pts.append((x, y))
            offset += 16
        return GeoLineString(pts, srid=srid)
    return None


class GeoPoint:
    """Lightweight replacement for django.contrib.gis.geos.Point (WGS84 lng, lat)."""

    def __init__(self, x, y=None, srid=4326):
        if y is None and isinstance(x, (list, tuple)) and len(x) >= 2:
            x, y = x[0], x[1]
        self.x = float(x)
        self.y = float(y)
        self.srid = srid

    @property
    def coords(self):
        return (self.x, self.y)

    def __iter__(self):
        yield self.x
        yield self.y

    def __eq__(self, other):
        if isinstance(other, GeoPoint):
            return self.x == other.x and self.y == other.y
        return False

    def __repr__(self):
        return f"GeoPoint({self.x}, {self.y}, srid={self.srid})"


class GeoLineString:
    """Lightweight replacement for django.contrib.gis.geos.LineString."""

    def __init__(self, coords=None, srid=4326):
        if coords is None:
            coords = []
        self.coords = tuple((float(pt[0]), float(pt[1])) for pt in coords)
        self.srid = srid

    def __len__(self):
        return len(self.coords)

    def __iter__(self):
        return iter(self.coords)

    def __bool__(self):
        return len(self.coords) > 0

    def __eq__(self, other):
        if isinstance(other, GeoLineString):
            return self.coords == other.coords
        return False

    def __repr__(self):
        return f"GeoLineString({len(self.coords)} pts, srid={self.srid})"


Point = GeoPoint
LineString = GeoLineString


class GeoPointField(models.JSONField):
    """Stores [lng, lat] in standard PostgreSQL JSONB and exposes GeoPoint(.x, .y)."""

    def __init__(self, *args, srid=4326, geography=False, **kwargs):
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, kwargs

    def from_db_value(self, value, expression, connection):
        if isinstance(value, str):
            s = value.strip()
            if s.startswith('[') or s.startswith('{'):
                try:
                    return self.to_python(json.loads(s))
                except Exception:
                    pass
            ewkb = _parse_ewkb_hex(s)
            if isinstance(ewkb, GeoPoint):
                return ewkb
        val = super().from_db_value(value, expression, connection)
        return self.to_python(val)

    def to_python(self, value):
        if value is None or isinstance(value, GeoPoint):
            return value
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            return GeoPoint(value[0], value[1])
        if isinstance(value, dict) and 'lng' in value and 'lat' in value:
            return GeoPoint(value['lng'], value['lat'])
        if isinstance(value, str):
            s = value.strip()
            if s.startswith('[') or s.startswith('{'):
                try:
                    return self.to_python(json.loads(s))
                except Exception:
                    pass
            ewkb = _parse_ewkb_hex(s)
            if isinstance(ewkb, GeoPoint):
                return ewkb
        parsed = super().to_python(value)
        if isinstance(parsed, (list, tuple)) and len(parsed) >= 2:
            return GeoPoint(parsed[0], parsed[1])
        return None

    def value_to_string(self, obj):
        val = self.value_from_object(obj)
        if val is None:
            return None
        if isinstance(val, GeoPoint):
            return json.dumps([val.x, val.y])
        return super().value_to_string(obj)

    def get_prep_value(self, value):
        if value is None:
            return None
        if isinstance(value, GeoPoint):
            return super().get_prep_value([value.x, value.y])
        if hasattr(value, 'x') and hasattr(value, 'y'):
            return super().get_prep_value([float(value.x), float(value.y)])
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            return super().get_prep_value([float(value[0]), float(value[1])])
        return super().get_prep_value(value)


class GeoLineStringField(models.JSONField):
    """Stores [[lng, lat], ...] in standard PostgreSQL JSONB and exposes GeoLineString(.coords)."""

    def __init__(self, *args, srid=4326, geography=False, **kwargs):
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, kwargs

    def from_db_value(self, value, expression, connection):
        if isinstance(value, str):
            s = value.strip()
            if s.startswith('['):
                try:
                    return self.to_python(json.loads(s))
                except Exception:
                    pass
            ewkb = _parse_ewkb_hex(s)
            if isinstance(ewkb, GeoLineString):
                return ewkb
        val = super().from_db_value(value, expression, connection)
        return self.to_python(val)

    def to_python(self, value):
        if value is None or isinstance(value, GeoLineString):
            return value
        if isinstance(value, (list, tuple)):
            return GeoLineString(value)
        if isinstance(value, str):
            s = value.strip()
            if s.startswith('['):
                try:
                    return self.to_python(json.loads(s))
                except Exception:
                    pass
            ewkb = _parse_ewkb_hex(s)
            if isinstance(ewkb, GeoLineString):
                return ewkb
        parsed = super().to_python(value)
        if isinstance(parsed, (list, tuple)):
            return GeoLineString(parsed)
        return None

    def value_to_string(self, obj):
        val = self.value_from_object(obj)
        if val is None:
            return None
        if isinstance(val, GeoLineString) or hasattr(val, 'coords'):
            return json.dumps([[float(c[0]), float(c[1])] for c in val.coords])
        return super().value_to_string(obj)

    def get_prep_value(self, value):
        if value is None:
            return None
        if isinstance(value, GeoLineString) or hasattr(value, 'coords'):
            return super().get_prep_value([[float(c[0]), float(c[1])] for c in value.coords])
        if isinstance(value, (list, tuple)):
            return super().get_prep_value([[float(c[0]), float(c[1])] for c in value])
        return super().get_prep_value(value)


def haversine_km(lat1, lon1, lat2, lon2):
    """Compute geodesic distance in kilometers between two WGS84 points."""
    r_lat1, r_lon1 = math.radians(float(lat1)), math.radians(float(lon1))
    r_lat2, r_lon2 = math.radians(float(lat2)), math.radians(float(lon2))
    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2) ** 2
    return q2(Decimal(str(6371.0 * 2 * math.asin(math.sqrt(a)))))
