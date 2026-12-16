"""Belgium (Flanders) / Verkeerscentrum Vlaanderen, DATEX II v3 SituationPublication.

The feed of the Flemish traffic centre (Agentschap Wegen en Verkeer) is open
and CC BY 4.0. It is the complete current publication and has no ETag, so
every poll is a full download.

Most locations are a GML line string in Belgian Lambert 72 (EPSG:31370, Hayford
1924 ellipsoid); a few are WGS84 points. Lambert 72 is converted here with the
exact conic projection and the seven-parameter Helmert transformation to WGS84
(position error a few metres, tested against a service that publishes both).

ALERT-C directions need the Flemish location table, which is not part of this
adapter. So a closure that names a direction (``positive`` / ``negative``) is
only a restriction, never a closure; the direction stays ``unknown`` and no
row is ever ``hard``. ``complianceOption`` is ``advisory`` on every record in
the feed and is therefore not a condition. Lane closures, narrowed lanes,
temporary traffic lights and new road layouts are restrictions. Queues and
detour advice are not obstructions and are skipped.
"""
from __future__ import annotations

import hashlib
import math

SOURCE = 'be-vl-verkeerscentrum'
ROOT = '{http://datex2.eu/schema/3/d2Payload}payload'
BBOX = [2.5, 49.4, 6.5, 51.6]
MAX_POINTS = 256

FEED = {
    'url': 'https://www.verkeerscentrum.be/uitwisseling/datex2v3full',
    'attribution': 'Agentschap Wegen en Verkeer – Vlaams Verkeerscentrum',
    'license': 'CC-BY-4.0', 'interval': 300, 'ttl': 900,
    'approved': False, 'enabled': True, 'bbox': BBOX,
    'max_bytes': 4_000_000, 'max_publication_age': 900,
    'headers': {'Accept-Encoding': 'gzip'},
}

_WORKS = ('MaintenanceWorks', 'ConstructionWorks')
_INCIDENTS = ('Accident', 'VehicleObstruction', 'GeneralObstruction', 'EnvironmentalObstruction',
              'InfrastructureDamageObstruction', 'AnimalPresenceObstruction')
_SKIPPED = ('AbnormalTraffic', 'ReroutingManagement', 'SpeedManagement', 'WeatherRelatedRoadConditions',
            'NonWeatherRelatedRoadConditions', 'PoorEnvironmentConditions', 'PublicEvent',
            'RoadsideServiceDisruption', 'RoadsideAssistance', 'WinterDrivingManagement',
            'GeneralInstructionOrMessageToRoadUsers', 'TransitInformation', 'Activity',
            'EquipmentOrSystemFault', 'DisturbanceActivity')
_RESTRICTIONS = ('GeneralNetworkManagement',)

# --- Belgian Lambert 72 (EPSG:31370) to WGS84 -------------------------------
_A = 6378388.0                       # International 1924
_E2 = (1 / 297.0) * (2 - 1 / 297.0)
_E = math.sqrt(_E2)
_WA = 6378137.0
_WF = 1 / 298.257223563
_WE2 = _WF * (2 - _WF)
_P1 = math.radians(51 + 10 / 60 + 0.00204 / 3600)
_P2 = math.radians(49 + 50 / 60 + 0.00204 / 3600)
_L0 = math.radians(4 + 22 / 60 + 2.952 / 3600)
_FE, _FN = 150000.013, 5400088.438
_S2R = math.pi / 180 / 3600


def _m(p):
    return math.cos(p) / math.sqrt(1 - _E2 * math.sin(p) ** 2)


def _t(p):
    s = _E * math.sin(p)
    return math.tan(math.pi / 4 - p / 2) / (((1 - s) / (1 + s)) ** (_E / 2))


_N = (math.log(_m(_P1)) - math.log(_m(_P2))) / (math.log(_t(_P1)) - math.log(_t(_P2)))
_F = _m(_P1) / (_N * _t(_P1) ** _N)


def lambert72_to_wgs84(x, y):
    """Return (lon, lat) in degrees for Belgian Lambert 72 coordinates (metres)."""
    dx, dy = x - _FE, -(y - _FN)
    t = (math.hypot(dx, dy) / (_A * _F)) ** (1 / _N)
    lam = math.atan2(dx, dy) / _N + _L0
    phi = math.pi / 2 - 2 * math.atan(t)
    for _ in range(12):
        s = _E * math.sin(phi)
        phi = math.pi / 2 - 2 * math.atan(t * ((1 - s) / (1 + s)) ** (_E / 2))
    n = _A / math.sqrt(1 - _E2 * math.sin(phi) ** 2)
    cx, cy, cz = n * math.cos(phi) * math.cos(lam), n * math.cos(phi) * math.sin(lam), n * (1 - _E2) * math.sin(phi)
    rx, ry, rz, k = -0.3366 * _S2R, 0.457 * _S2R, -1.8422 * _S2R, 1 - 1.2747e-6
    wx = -106.8686 + k * (cx + rz * cy - ry * cz)
    wy = 52.2978 + k * (-rz * cx + cy + rx * cz)
    wz = -103.7239 + k * (ry * cx - rx * cy + cz)
    r = math.hypot(wx, wy)
    p = math.atan2(wz, r * (1 - _WE2))
    for _ in range(8):
        nn = _WA / math.sqrt(1 - _WE2 * math.sin(p) ** 2)
        p = math.atan2(wz + _WE2 * nn * math.sin(p), r)
    return math.degrees(math.atan2(wy, wx)), math.degrees(p)


# --- DATEX II ----------------------------------------------------------------
def publication(f, data, now):
    """Return (payload, publicationTime). ``f`` is traffic.feeds (no import cycle)."""
    root = f.datex_tree(data, ROOT)
    stamps = [child for child in root if f.tag(child) == 'publicationTime']
    f.require(len(stamps) == 1, 'missing Flemish publicationTime')
    stamp = f.instant((stamps[0].text or '').strip())
    f.require(stamp > 0 and 0 <= now - stamp < FEED['max_publication_age'],
              'invalid or stale Flemish publicationTime')
    return root, stamp


def _child(f, element, name):
    hits = [c for c in element if f.tag(c) == name]
    f.require(len(hits) <= 1, 'ambiguous Flemish ' + name)
    return hits[0] if hits else None


def _path(f, element, *names):
    for name in names:
        element = _child(f, element, name)
        if element is None:
            return None
    return (element.text or '').strip() or None


def _shapes(f, ref):
    shapes = []
    for gml in f.descendants(ref, 'gmlLineString'):
        f.require(gml.get('srsName') == 'EPSG:31370', 'unexpected Flemish coordinate system')
        tokens = (f.text_once(gml, 'posList') or '').split()
        if not (4 <= len(tokens) <= 16384 and len(tokens) % 2 == 0):
            return []
        try:
            coords = [f.point(list(lambert72_to_wgs84(float(tokens[i]), float(tokens[i + 1]))), BBOX)
                      for i in range(0, len(tokens), 2)]
        except (ValueError, OverflowError):
            return []
        except Exception:
            return []
        if all(p == coords[0] for p in coords):
            coords = coords[:1]
        elif len(coords) > MAX_POINTS:
            step = (len(coords) - 1) / (MAX_POINTS - 1)
            coords = [coords[round(i * step)] for i in range(MAX_POINTS)]
        shapes.append(coords)
    if shapes:
        return shapes
    for point in f.descendants(ref, 'pointByCoordinates'):
        lat, lon = f.text_once(point, 'latitude'), f.text_once(point, 'longitude')
        try:
            shapes.append([f.point([float(lon), float(lat)], BBOX)])
        except (TypeError, ValueError):
            return []
    return shapes


def parse(f, data, now):
    payload, _stamp = publication(f, data, now)
    situations = [child for child in payload if f.tag(child) == 'situation']
    f.require(bool(situations), 'empty Flemish publication is not proof of free roads')
    emitted = rejected = 0
    for situation in situations:
        records = [child for child in situation if f.tag(child) == 'situationRecord']
        f.require(bool(records), 'empty Flemish situation')
        for rec in records:
            native = rec.get('id')
            f.require(bool(native) and len(native) <= 512 and native.isprintable(), 'invalid Flemish record ID')
            typ = rec.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1]
            if typ in _SKIPPED:
                continue
            if typ == 'RoadOrCarriagewayOrLaneManagement':
                kind = None
            elif typ in _WORKS:
                kind = 'works'
            elif typ in _INCIDENTS:
                kind = 'incident'
            elif typ in _RESTRICTIONS:
                kind = 'restriction'
            else:
                rejected += 1
                continue
            if _path(f, rec, 'probabilityOfOccurrence') == 'riskOf':
                continue
            status = _path(f, rec, 'validity', 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            f.require(status in ('definedByValidityTimeSpec', 'active'), 'unknown Flemish validity status')
            start = f.instant(_path(f, rec, 'validity', 'validityTimeSpecification', 'overallStartTime'))
            end = f.instant(_path(f, rec, 'validity', 'validityTimeSpecification', 'overallEndTime'))
            if (start and end and start >= end) or (end and end <= now):
                continue
            refs = [child for child in rec if f.tag(child) == 'locationReference']
            shapes = _shapes(f, refs[0]) if len(refs) == 1 else []
            if not shapes:
                rejected += 1
                continue
            possible = False
            if kind is None:
                action = _path(f, rec, 'roadOrCarriagewayOrLaneManagementType')
                timed = bool(f.descendants(rec, 'validPeriod') or f.descendants(rec, 'exceptionPeriod'))
                directed = bool(f.descendants(refs[0], 'alertCDirectionCoded'))
                possible = action == 'roadClosed'
                if possible and not timed and not directed and _path(f, rec, 'probabilityOfOccurrence') == 'certain':
                    kind = 'closure'
                else:
                    kind = 'restriction'
            key = 'be-' + hashlib.sha256(native.encode()).hexdigest()
            for index, coords in enumerate(shapes):
                emitted += 1
                yield f.event(SOURCE, key if len(shapes) == 1 else f'{key}-{index}', kind, coords, '',
                              start, end, extra={'possible_closure': True} if possible else None)
    f.require(not rejected or emitted > 0, 'cannot establish a Flemish publication with only rejected records')
