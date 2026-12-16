"""Cyprus / CyNAP Traffic Events (Public Works Department), DATEX II v3 SituationPublication.

The national access point serves the complete current publication under CC BY 4.0
without an account. Every record has a single WGS84 point (no road code, no
line); the free-text description is not used. Validity times carry no offset
and are local time of Cyprus. The publication time is the time of the request.

A record is a ``closure`` only if it is a ``roadClosed`` management record with
one continuous validity window; a single point is the whole location, so the
row is a soft hint like everywhere else and never ``hard``. Lane closures are
restrictions, works are works. ``GenericSituationRecord`` (diversion notes) is
not an obstruction and is skipped.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from zoneinfo import ZoneInfo

SOURCE = 'cy-cynap-events'
ROOT = '{http://datex2.eu/schema/3/d2Payload}payload'
BBOX = [32.2, 34.5, 34.7, 35.75]

FEED = {
    'url': 'https://www.traffic4cyprus.org.cy/swarco3/api/Data/SituationPublication',
    'attribution': 'Public Works Department Cyprus – CyNAP Traffic Events',
    'license': 'CC-BY-4.0', 'interval': 600, 'ttl': 1800,
    'approved': False, 'enabled': True, 'bbox': BBOX,
    'max_bytes': 1_000_000, 'max_publication_age': 900,
}

_WORKS = ('MaintenanceWorks', 'ConstructionWorks')
_INCIDENTS = ('Accident', 'VehicleObstruction', 'GeneralObstruction', 'EnvironmentalObstruction',
              'InfrastructureDamageObstruction', 'AnimalPresenceObstruction')
_LOCAL = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?')


def local_instant(f, value):
    """Offset-less Cyprus civil time, or 0 if it is missing, malformed or ambiguous (DST fold or gap)."""
    if not isinstance(value, str):
        return 0
    if f.instant(value):
        return f.instant(value)
    if not _LOCAL.fullmatch(value):
        return 0
    naive = datetime.fromisoformat(value)
    zone = ZoneInfo('Asia/Nicosia')
    candidates = {int(naive.replace(tzinfo=zone, fold=fold).timestamp()) for fold in (0, 1)}
    valid = [e for e in candidates if datetime.fromtimestamp(e, zone).replace(tzinfo=None) == naive]
    return valid[0] if len(valid) == 1 and valid[0] > 0 else 0


def publication(f, data, now):
    """Return (payload, publicationTime). ``f`` is traffic.feeds (no import cycle)."""
    root = f.datex_tree(data, ROOT)
    stamps = [child for child in root if f.tag(child) == 'publicationTime']
    f.require(len(stamps) == 1, 'missing Cyprus publicationTime')
    stamp = f.instant((stamps[0].text or '').strip())
    f.require(stamp > 0 and 0 <= now - stamp < FEED['max_publication_age'],
              'invalid or stale Cyprus publicationTime')
    return root, stamp


def _child(f, element, name):
    hits = [c for c in element if f.tag(c) == name]
    f.require(len(hits) <= 1, 'ambiguous Cyprus ' + name)
    return hits[0] if hits else None


def _path(f, element, *names):
    for name in names:
        element = _child(f, element, name)
        if element is None:
            return None
    return (element.text or '').strip() or None


def _shape(f, rec):
    refs = [child for child in rec if f.tag(child) == 'locationReference']
    if len(refs) != 1:
        return []
    points = f.descendants(refs[0], 'pointByCoordinates')
    if len(points) != 1:
        return []
    lat, lon = f.text_once(points[0], 'latitude'), f.text_once(points[0], 'longitude')
    try:
        return [f.point([float(lon), float(lat)], BBOX)]
    except (TypeError, ValueError):
        return []
    except Exception:
        return []


def parse(f, data, now):
    payload, _stamp = publication(f, data, now)
    situations = [child for child in payload if f.tag(child) == 'situation']
    f.require(bool(situations), 'empty Cyprus publication is not proof of free roads')
    emitted = rejected = 0
    for situation in situations:
        records = [child for child in situation if f.tag(child) == 'situationRecord']
        f.require(bool(records), 'empty Cyprus situation')
        for rec in records:
            native = rec.get('id')
            f.require(bool(native) and len(native) <= 512 and native.isprintable(), 'invalid Cyprus record ID')
            typ = rec.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1]
            if typ == 'GenericSituationRecord':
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
            status = _path(f, rec, 'validity', 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            f.require(status in ('definedByValidityTimeSpec', 'active'), 'unknown Cyprus validity status')
            spec = ('validity', 'validityTimeSpecification')
            start = local_instant(f, _path(f, rec, *spec, 'overallStartTime'))
            end = local_instant(f, _path(f, rec, *spec, 'overallEndTime'))
            if (start and end and start >= end) or (end and end <= now):
                continue
            shape = _shape(f, rec)
            if not shape:
                rejected += 1
                continue
            possible = False
            if kind is None:
                action = _path(f, rec, 'roadOrCarriagewayOrLaneManagementType')
                periods = f.descendants(rec, 'validPeriod')
                split = len(periods) > 1 or any(
                    local_instant(f, f.text_once(p, 'startOfPeriod')) != start
                    or local_instant(f, f.text_once(p, 'endOfPeriod')) != end for p in periods)
                possible = action == 'roadClosed'
                kind = 'closure' if possible and not split else 'restriction'
            key = 'cy-' + hashlib.sha256(native.encode()).hexdigest()
            emitted += 1
            yield f.event(SOURCE, key, kind, shape, '', start, end,
                          extra={'possible_closure': True} if possible else None)
    f.require(not rejected or emitted > 0, 'cannot establish a Cyprus publication with only rejected records')
