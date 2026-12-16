"""Italy / South Tyrol (Autonome Provinz Bozen), traffic report layer ``RoadWorksAndLocks``, WFS 2.0 GeoJSON.

The provincial traffic control centre publishes roadworks and short-term or temporary
closures as points under CC0 1.0. Validity is given as civil days (``2026-12-14Z``),
so the rows carry ``valid_from_day`` / ``valid_until_day`` as display metadata and
never an exact instant, like the other date-only WFS sources. The layer has no
road-class or direction field and no way to tell a partial closure from a full one
(free text in German and Italian is not parsed and never leaves the adapter), so a
closure is only a restriction that may be a closure and never ``hard``. The response
is served through a cache (``Age`` header), hence the generous freshness bound.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

SOURCE = 'it-bz-roadworks'
BBOX = [10.3, 46.2, 12.6, 47.15]
MAX_AGE = 1200

FEED = {
    'url': ('https://geoservices2.civis.bz.it/geoserver/pczs-Traffic/ows?service=WFS&version=2.0.0&request=GetFeature&'
            'typeNames=pczs-Traffic:TrafficReport-RoadWorksAndLocks&outputFormat=application/json&srsName=EPSG:4326'),
    'attribution': 'Autonome Provinz Bozen – Südtirol, Landesverkehrsmeldestelle',
    'license': 'CC0-1.0', 'interval': 600, 'ttl': 1800,
    'approved': False, 'enabled': True, 'bbox': BBOX, 'max_bytes': 400_000,
}


def snapshot(f, data, now):
    document = f.as_object(f.strict_json(data))
    f.require(document.get('type') == 'FeatureCollection', 'expected complete GeoJSON FeatureCollection')
    features = f.sequence(document.get('features'))
    f.require(len(features) <= 2000 and not document.get('next'), 'partial or oversized snapshot')
    for key in ('numberMatched', 'numberReturned'):
        f.require(type(document.get(key)) is int and document[key] == len(features), f'partial WFS snapshot: {key}')
    reference = f.as_object(f.as_object(document.get('crs')).get('properties')).get('name')
    f.require(reference == 'urn:ogc:def:crs:EPSG::4326', 'unexpected WFS coordinate system')
    served = f.instant(document.get('timeStamp'))
    f.require(served > 0 and -15 <= now - served <= MAX_AGE, 'stale or undated WFS response')
    for item in features:
        f.require(f.as_object(item).get('type') == 'Feature', 'invalid GeoJSON feature')
    return features, served


def published_at(f, data, now):
    return snapshot(f, data, now)[1]


def parse(f, data, now):
    features, _served = snapshot(f, data, now)
    local_day = datetime.fromtimestamp(now, ZoneInfo('Europe/Rome')).date()
    emitted = rejected = 0
    for item in features:
        p, g = f.as_object(item.get('properties')), f.as_object(item.get('geometry'))
        key = f.external_id(p.get('ID', p.get('MESSAGE_ID')))
        kind_code = p.get('TIPO_SUBCODE')
        f.require(kind_code in ('BAUSTELLE', 'SPERRE'), 'unexpected South Tyrol message type')
        start, end = (f.civil_date(p.get(k)) for k in ('BEGIN_DATE', 'END_DATE'))
        if start and end and end < start:
            rejected += 1
            continue
        if end and end < local_day:
            continue
        try:
            position = f.geopoint(g, BBOX)
        except ValueError:
            rejected += 1
            continue
        possible = kind_code == 'SPERRE'
        extra = {'valid_from_day': start.isoformat() if start else None,
                 'valid_until_day': end.isoformat() if end else None}
        if possible:
            extra['possible_closure'] = True
        emitted += 1
        yield f.event(SOURCE, 'it-bz-' + hashlib.sha256(key.encode()).hexdigest(),
                      'restriction' if possible else 'works', [position], '', extra=extra)
    f.require(not rejected or emitted > 0, 'cannot establish a South Tyrol snapshot with only rejected rows')
