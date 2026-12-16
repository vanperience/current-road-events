"""France / DIR non-conceded national road network (Bison Futé "Tipi"), DATEX II 2.2.

The open-data file is a SOAP envelope around a DATEX II 2.2 SituationPublication
with ``updateMethod`` snapshot. Locations are TPEG points or a TPEG linear
location that only gives its start and end point, never the road line. A
short section (up to ``CHORD_KM``) becomes a two-point chord; a longer one
becomes two separate point markers, so no straight line is drawn across the
country. Direction is ``both`` only for TPEG ``bothWays``, otherwise
``unknown``; no row is ever ``hard``. Queues, speed limits, detours, weather
and advice are not obstructions and are skipped. An empty publication is not
proof of free roads and is rejected.
"""
from __future__ import annotations

import hashlib
import math

SOURCE = 'fr-dir-events'
SOAP = '{http://www.w3.org/2003/05/soap-envelope}Envelope'
BBOX = [-5.3, 41.3, 9.7, 51.2]  # metropolitan France and Corsica
CHORD_KM = 5.0

FEED = {
    'url': 'https://tipi.bison-fute.gouv.fr/bison-fute-ouvert/publicationsDIR/Evenementiel-DIR/grt/RRN/content.xml',
    'attribution': 'Bison Futé / DIR – Événements routiers sur le réseau routier national non concédé',
    'license': 'Licence-Ouverte-2.0', 'interval': 600, 'ttl': 3600,
    'approved': False, 'enabled': True, 'bbox': BBOX,
    'max_bytes': 8_000_000, 'max_publication_age': 7200,
    'headers': {'Accept-Encoding': 'gzip'},
}

_WORKS = ('MaintenanceWorks', 'ConstructionWorks')
_INCIDENTS = ('Accident', 'VehicleObstruction', 'GeneralObstruction', 'EnvironmentalObstruction',
              'InfrastructureDamageObstruction', 'AnimalPresenceObstruction')
_SKIPPED = ('AbnormalTraffic', 'SpeedManagement', 'ReroutingManagement', 'GeneralNetworkManagement',
            'GeneralInstructionOrMessageToRoadUsers', 'WeatherRelatedRoadConditions',
            'RoadsideServiceDisruption', 'PoorEnvironmentConditions', 'NonWeatherRelatedRoadConditions',
            'DisturbanceActivity', 'PublicEvent', 'RoadsideAssistance', 'WinterDrivingManagement',
            'TransitInformation', 'EquipmentOrSystemFault', 'Activity')
_CLOSING = ('roadClosed', 'carriagewayClosures', 'closedPermanentlyForTheWinter')


def publication(f, data, now):
    """Return (payload, publicationTime). ``f`` is traffic.feeds (no import cycle)."""
    root = f.datex_tree(data, SOAP)
    payloads = f.descendants(root, 'payloadPublication')
    f.require(len(payloads) == 1, 'expected one DIR payload')
    payload = payloads[0]
    f.require(payload.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1] == 'SituationPublication',
              'not a DIR SituationPublication')
    methods = f.descendants(root, 'updateMethod')
    f.require(len(methods) == 1 and (methods[0].text or '').strip() == 'snapshot',
              'DIR publication is not a snapshot')
    stamps = [child for child in payload if f.tag(child) == 'publicationTime']
    f.require(len(stamps) == 1, 'missing DIR publicationTime')
    stamp = f.instant((stamps[0].text or '').strip())
    f.require(stamp > 0 and 0 <= now - stamp < FEED['max_publication_age'],
              'invalid or stale DIR publicationTime')
    return payload, stamp


def _text(f, element, name):
    value = f.text_once(element, name)
    return value.strip() if isinstance(value, str) else None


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


def _shapes(f, rec):
    """Only the record's own groupOfLocations; never a detour."""
    groups = [child for child in rec if f.tag(child) == 'groupOfLocations']
    if len(groups) != 1:
        return []
    group = groups[0]
    linear = [c for c in group if f.tag(c) == 'tpegLinearLocation']
    simple = [c for c in group if f.tag(c) == 'tpegPointLocation']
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
        position = _coordinate(f, simple[0])
        return [[position]] if position is not None else []
    return []


def _direction(f, rec):
    values = {(e.text or '').strip() for e in f.descendants(rec, 'tpegDirection')}
    return 'both' if values == {'bothWays'} else 'unknown'


def _road(f, rec):
    numbers = {(e.text or '').strip() for e in f.descendants(rec, 'roadNumber')}
    return numbers.pop() if len(numbers) == 1 else ''


def parse(f, data, now):
    payload, _stamp = publication(f, data, now)
    situations = [child for child in payload if f.tag(child) == 'situation']
    f.require(bool(situations), 'empty DIR publication is not proof of free roads')
    emitted = rejected = 0
    for situation in situations:
        records = [child for child in situation if f.tag(child) == 'situationRecord']
        f.require(bool(records), 'empty DIR situation')
        for rec in records:
            native = rec.get('id')
            f.require(bool(native) and len(native) <= 512 and native.isprintable(), 'invalid DIR record ID')
            typ = rec.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1]
            if typ in _SKIPPED:
                continue
            if typ == 'RoadOrCarriagewayOrLaneManagement':
                kind = None
            elif typ in _WORKS:
                kind = 'works'
            elif typ in _INCIDENTS:
                kind = 'incident'
            else:
                rejected += 1
                continue
            if _text(f, rec, 'probabilityOfOccurrence') == 'riskOf':
                continue
            status = _text(f, rec, 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            f.require(status in ('definedByValidityTimeSpec', 'active'), 'unknown DIR validity status')
            start = f.instant(_text(f, rec, 'overallStartTime'))
            end = f.instant(_text(f, rec, 'overallEndTime'))
            if (start and end and start >= end) or (end and end <= now):
                continue
            shapes = _shapes(f, rec)
            if not shapes:
                rejected += 1
                continue
            possible = False
            if kind is None:
                action = _text(f, rec, 'roadOrCarriagewayOrLaneManagementType')
                conditional = bool(f.descendants(rec, 'validPeriod') or f.descendants(rec, 'exceptionPeriod')
                                   or f.descendants(rec, 'forVehiclesWithCharacteristicsOf'))
                certain = _text(f, rec, 'probabilityOfOccurrence') == 'certain'
                possible = action in _CLOSING and _text(f, rec, 'complianceOption') == 'mandatory'
                kind = 'closure' if possible and certain and not conditional else 'restriction'
            key = 'fr-' + hashlib.sha256(native.encode()).hexdigest()
            direction, road = _direction(f, rec), _road(f, rec)
            for index, coords in enumerate(shapes):
                emitted += 1
                yield f.event(SOURCE, key if len(shapes) == 1 else f'{key}-{index}', kind, coords, road,
                              start, end, direction=direction,
                              extra={'possible_closure': True} if possible else None)
    f.require(not rejected or emitted > 0, 'cannot establish a DIR snapshot with only rejected records')
