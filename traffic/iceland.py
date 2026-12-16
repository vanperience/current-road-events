"""Iceland / Vegagerðin (IRCA), DATEX II 3.1 SituationPublication, pull snapshot.

The Icelandic Road and Coastal Administration publishes its current traffic
situations under CC BY 4.0 without account or key. The snapshot is complete
(``Last-Modified`` follows the poll by seconds) and every location is a point,
so there is no road geometry, no direction and no road name here. Free text
(English and Icelandic) never leaves the adapter.

``roadClosed`` is a closure only when the record is certain, has one continuous
validity window and no recurring period; otherwise it is a restriction that may
be a closure. Nothing is ever ``hard``. Surface and loose-gravel conditions are
not obstructions and are skipped; general obstructions (weight limits, potholes,
other) are restrictions.
"""
from __future__ import annotations

import hashlib

SOURCE = 'is-vegagerdin'
ROOT = 'messageContainer'   # the root element is not namespaced in this service
BBOX = [-25.0, 63.0, -12.5, 66.8]

FEED = {
    'url': 'https://datex.vegagerdin.is/situationpublication3_1/SituationService/pullsnapshotdata',
    'attribution': 'Vegagerðin – Icelandic Road and Coastal Administration (IRCA)',
    'license': 'CC-BY-4.0', 'interval': 300, 'ttl': 900,
    'approved': False, 'enabled': True, 'bbox': BBOX,
    'max_bytes': 1_500_000, 'max_publication_age': 900,
    'headers': {'Accept-Encoding': 'gzip'},
}

_WORKS = ('MaintenanceWorks', 'ConstructionWorks')
_INCIDENTS = ('Accident', 'VehicleObstruction', 'EnvironmentalObstruction',
              'InfrastructureDamageObstruction', 'AnimalPresenceObstruction')
_RESTRICTIONS = ('GeneralObstruction', 'GeneralNetworkManagement')
_SKIPPED = ('NonWeatherRelatedRoadConditions', 'WeatherRelatedRoadConditions', 'AbnormalTraffic',
            'ReroutingManagement', 'SpeedManagement', 'PoorEnvironmentConditions', 'PublicEvent',
            'RoadsideServiceDisruption', 'RoadsideAssistance', 'WinterDrivingManagement',
            'GeneralInstructionOrMessageToRoadUsers', 'TransitInformation', 'Activity',
            'EquipmentOrSystemFault', 'DisturbanceActivity')


def _children(f, element, name):
    return [c for c in element if f.tag(c) == name]


def _path(f, element, *names):
    for name in names:
        hits = _children(f, element, name)
        f.require(len(hits) <= 1, 'ambiguous Icelandic ' + name)
        if not hits:
            return None
        element = hits[0]
    return (element.text or '').strip() or None


def publication(f, data, now):
    """Return (payload, publicationTime). ``f`` is traffic.feeds (no import cycle)."""
    root = f.datex_tree(data, ROOT)
    payloads = _children(f, root, 'payload')
    f.require(len(payloads) == 1, 'unexpected Icelandic payload')
    payload = payloads[0]
    f.require(payload.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1] == 'SituationPublication',
              'not an Icelandic SituationPublication')
    stamp = f.instant(_path(f, payload, 'publicationTime'))
    f.require(stamp > 0 and -15 <= now - stamp < FEED['max_publication_age'],
              'invalid or stale Icelandic publicationTime')
    f.require(not f.descendants(payload, 'publicationTruncated'), 'reported incomplete Icelandic publication')
    return payload, stamp


def published_at(f, data, now):
    return publication(f, data, now)[1]


def _position(f, rec):
    refs = _children(f, rec, 'locationReference')
    if len(refs) != 1:
        return None
    points = f.descendants(refs[0], 'pointCoordinates')
    if len(points) != 1:
        return None
    try:
        return f.point([float(f.text_once(points[0], 'longitude')), float(f.text_once(points[0], 'latitude'))], BBOX)
    except (TypeError, ValueError):
        return None


def parse(f, data, now):
    payload, _stamp = publication(f, data, now)
    situations = _children(f, payload, 'situation')
    f.require(bool(situations), 'empty Icelandic publication is not proof of free roads')
    emitted = rejected = 0
    for situation in situations:
        records = _children(f, situation, 'situationRecord')
        f.require(bool(records), 'empty Icelandic situation')
        for rec in records:
            native = rec.get('id')
            f.require(bool(native) and len(native) <= 512 and native.isprintable(), 'invalid Icelandic record ID')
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
            f.require(status in ('definedByValidityTimeSpec', 'active'), 'unknown Icelandic validity status')
            start = f.instant(_path(f, rec, 'validity', 'validityTimeSpecification', 'overallStartTime'))
            end = f.instant(_path(f, rec, 'validity', 'validityTimeSpecification', 'overallEndTime'))
            if (start and end and start >= end) or (end and end <= now):
                continue
            position = _position(f, rec)
            if position is None:
                rejected += 1
                continue
            possible = False
            if kind is None:
                possible = _path(f, rec, 'roadOrCarriagewayOrLaneManagementType') == 'roadClosed'
                timed = bool(f.descendants(rec, 'validPeriod') or f.descendants(rec, 'exceptionPeriod'))
                if possible and not timed and _path(f, rec, 'probabilityOfOccurrence') == 'certain':
                    kind = 'closure'
                else:
                    kind = 'restriction'
            emitted += 1
            yield f.event(SOURCE, 'is-' + hashlib.sha256(native.encode()).hexdigest(), kind, [position], '',
                          start, end, extra={'possible_closure': True} if possible else None)
    f.require(not rejected or emitted > 0, 'cannot establish an Icelandic publication with only rejected records')
