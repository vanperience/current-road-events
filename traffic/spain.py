"""Spain / DGT national access point, DATEX II v3.7 SituationPublication.

The DGT file covers the state road network of Spain except the Basque Country
and Catalonia, which run their own traffic authorities. It is the complete
current publication (it still carries long-running works from earlier years);
there is no ETag or Last-Modified, so every poll is a full download.

Locations are TPEG points or a TPEG linear location with only a start and an
end point. As for France, a short section (up to ``CHORD_KM``) becomes a
two-point chord and a longer one two separate point markers. Only the road
code (``A-7``, ``N-340``, ``AP-9`` ...) leaves the adapter, never municipality,
province or free text. Direction is ``both`` only where the DGT extension says
``both``; no row is ever ``hard``.

A closure is a ``closure`` only if it is mandatory, certain, closes the whole
carriageway and applies to any vehicle. ``anyVehicle`` is on nearly every DGT
record and is not a condition; a width, weight or length limit is. A closed
slip road or service road is not a closed road and stays a restriction. Lane
management caused by road maintenance is shown as works.
"""
from __future__ import annotations

import hashlib
import math
import re

SOURCE = 'es-dgt-incidents'
ROOT = '{http://levelC/schema/3/d2Payload}payload'
BBOX = [-18.3, 27.5, 4.6, 43.9]  # mainland, Balearic and Canary Islands, Ceuta, Melilla
CHORD_KM = 5.0

FEED = {
    'url': 'https://nap.dgt.es/datex2/v3/dgt/SituationPublication/datex2_v37.xml',
    'attribution': 'Dirección General de Tráfico (DGT) – Punto de Acceso Nacional, Incidencias DGT DATEX2 v3.7',
    'license': 'CC-BY', 'interval': 600, 'ttl': 1800,
    'approved': False, 'enabled': True, 'bbox': BBOX,
    'max_bytes': 8_000_000, 'max_publication_age': 1800,
    'headers': {'Accept-Encoding': 'gzip'},
}

_WORKS = ('MaintenanceWorks', 'ConstructionWorks')
_INCIDENTS = ('Accident', 'VehicleObstruction', 'GeneralObstruction', 'EnvironmentalObstruction',
              'InfrastructureDamageObstruction', 'AnimalPresenceObstruction')
_GENERIC_CAUSES = ('accident', 'obstruction', 'vehicleObstruction', 'environmentalObstruction',
                   'infrastructureDamageObstruction', 'animalPresence')
_SKIPPED = ('AbnormalTraffic', 'SpeedManagement', 'ReroutingManagement', 'GeneralNetworkManagement',
            'GeneralInstructionOrMessageToRoadUsers', 'WeatherRelatedRoadConditions',
            'RoadsideServiceDisruption', 'PoorEnvironmentConditions', 'NonWeatherRelatedRoadConditions',
            'DisturbanceActivity', 'PublicEvent', 'RoadsideAssistance', 'WinterDrivingManagement',
            'TransitInformation', 'EquipmentOrSystemFault', 'Activity')
_CLOSING = ('roadClosed', 'carriagewayClosures', 'closedPermanentlyForTheWinter')
_SIDE_ROADS = ('exitSlipRoad', 'entrySlipRoad', 'slipRoads', 'serviceRoad', 'connectingCarriageway',
               'parallelCarriageway', 'bypass')
_ROAD = re.compile(r'[A-Z]{1,4}-[0-9]{1,4}[A-Z]?')


def publication(f, data, now):
    """Return (payload, publicationTime). ``f`` is traffic.feeds (no import cycle)."""
    root = f.datex_tree(data, ROOT)
    f.require(root.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1] == 'SituationPublication',
              'not a DGT SituationPublication')
    stamps = [child for child in root if f.tag(child) == 'publicationTime']
    f.require(len(stamps) == 1, 'missing DGT publicationTime')
    stamp = f.instant((stamps[0].text or '').strip())
    f.require(stamp > 0 and 0 <= now - stamp < FEED['max_publication_age'],
              'invalid or stale DGT publicationTime')
    return root, stamp


def _text(f, element, name):
    value = f.text_once(element, name)
    return value.strip() if isinstance(value, str) else None


def _path(f, element, *names):
    """Text at an exact path of direct children; DGT extensions may repeat a name deeper down."""
    for name in names:
        hits = [child for child in element if f.tag(child) == name]
        f.require(len(hits) <= 1, 'ambiguous DGT ' + name)
        if not hits:
            return None
        element = hits[0]
    return (element.text or '').strip() or None


def _coordinate(f, element):
    coords = f.descendants(element, 'pointCoordinates')
    if len(coords) != 1:
        return None
    lat, lon = _text(f, coords[0], 'latitude'), _text(f, coords[0], 'longitude')
    try:
        return f.point([float(lon), float(lat)], BBOX)
    except (TypeError, ValueError):
        return None


def _km(a, b):
    lat = math.radians((a[1] + b[1]) / 2)
    dx = math.radians(b[0] - a[0]) * math.cos(lat)
    dy = math.radians(b[1] - a[1])
    return 6371.0 * math.hypot(dx, dy)


def _location(f, rec):
    refs = [child for child in rec if f.tag(child) == 'locationReference']
    return refs[0] if len(refs) == 1 else None


def _shapes(f, ref):
    linear = [c for c in ref if f.tag(c) == 'tpegLinearLocation']
    simple = [c for c in ref if f.tag(c) == 'tpegPointLocation']
    if len(linear) == 1 and not simple:
        ends = [[c for c in linear[0] if f.tag(c) == name] for name in ('from', 'to')]
        if any(len(e) != 1 for e in ends):
            return []
        start, end = _coordinate(f, ends[0][0]), _coordinate(f, ends[1][0])
        if start is None or end is None:
            return []
        if start == end:
            return [[start]]
        if _km(start, end) <= CHORD_KM:
            return [[start, end]]
        return [[start], [end]]
    if len(simple) == 1 and not linear:
        points = [c for c in simple[0] if f.tag(c) == 'point']
        if len(points) != 1:
            return []
        position = _coordinate(f, points[0])
        return [[position]] if position is not None else []
    return []


def _direction(f, ref):
    values = {(e.text or '').strip() for e in f.descendants(ref, 'tpegDirectionRoad')}
    return 'both' if values == {'both'} else 'unknown'


def _road(f, ref):
    names = {(e.text or '').strip() for e in f.descendants(ref, 'roadName')}
    if len(names) != 1:
        return ''
    match = _ROAD.match(names.pop())
    return match.group(0) if match else ''


def _any_vehicle(f, rec):
    """True if no vehicle condition limits the record (``anyVehicle`` alone is not a condition)."""
    for group in (c for c in rec if f.tag(c) == 'forVehiclesWithCharacteristicsOf'):
        for leaf in group.iter():
            if len(leaf) == 0 and leaf is not group:
                if f.tag(leaf) != 'vehicleType' or (leaf.text or '').strip() != 'anyVehicle':
                    return False
    return True


def _whole_carriageway(f, ref):
    ways = {(e.text or '').strip() for e in f.descendants(ref, 'carriageway') if len(e) == 0}
    lanes = {(e.text or '').strip() for e in f.descendants(ref, 'laneUsage')}
    return not (ways & set(_SIDE_ROADS)) and lanes <= {'allLanesCompleteCarriageway'}


def parse(f, data, now):
    payload, _stamp = publication(f, data, now)
    situations = [child for child in payload if f.tag(child) == 'situation']
    f.require(bool(situations), 'empty DGT publication is not proof of free roads')
    emitted = rejected = 0
    for situation in situations:
        records = [child for child in situation if f.tag(child) == 'situationRecord']
        f.require(bool(records), 'empty DGT situation')
        for rec in records:
            native = rec.get('id')
            f.require(bool(native) and len(native) <= 512 and native.isprintable(), 'invalid DGT record ID')
            typ = rec.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1]
            if typ in _SKIPPED:
                continue
            if typ == 'RoadOrCarriagewayOrLaneManagement':
                kind = None
            elif typ in _WORKS:
                kind = 'works'
            elif typ in _INCIDENTS:
                kind = 'incident'
            elif typ == 'GenericSituationRecord' and _path(f, rec, 'cause', 'causeType') in _GENERIC_CAUSES:
                kind = 'incident'
            else:
                rejected += 1
                continue
            probability = _path(f, rec, 'probabilityOfOccurrence')
            if probability == 'riskOf':
                continue
            status = _path(f, rec, 'validity', 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            f.require(status in ('definedByValidityTimeSpec', 'active'), 'unknown DGT validity status')
            start = f.instant(_path(f, rec, 'validity', 'validityTimeSpecification', 'overallStartTime'))
            end = f.instant(_path(f, rec, 'validity', 'validityTimeSpecification', 'overallEndTime'))
            if (start and end and start >= end) or (end and end <= now):
                continue
            ref = _location(f, rec)
            shapes = _shapes(f, ref) if ref is not None else []
            if not shapes:
                rejected += 1
                continue
            possible = False
            if kind is None:
                action = _path(f, rec, 'roadOrCarriagewayOrLaneManagementType')
                timed = bool(f.descendants(rec, 'validPeriod') or f.descendants(rec, 'exceptionPeriod'))
                possible = (action in _CLOSING and _path(f, rec, 'complianceOption') == 'mandatory'
                            and _whole_carriageway(f, ref))
                unconditional = probability == 'certain' and not timed and _any_vehicle(f, rec)
                if possible and unconditional:
                    kind = 'closure'
                elif _path(f, rec, 'cause', 'causeType') == 'roadMaintenance':
                    kind = 'works'
                else:
                    kind = 'restriction'
            key = 'es-' + hashlib.sha256(native.encode()).hexdigest()
            direction, road = _direction(f, ref), _road(f, ref)
            for index, coords in enumerate(shapes):
                emitted += 1
                yield f.event(SOURCE, key if len(shapes) == 1 else f'{key}-{index}', kind, coords, road,
                              start, end, direction=direction,
                              extra={'possible_closure': True} if possible else None)
    f.require(not rejected or emitted > 0, 'cannot establish a DGT publication with only rejected records')
