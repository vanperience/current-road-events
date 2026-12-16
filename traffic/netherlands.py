"""Netherlands / NDW temporary traffic measures (closures), DATEX II v3.

The open-data file is served as a raw gzip body without Content-Encoding. It is
decompressed here with a hard bound. Only the situation record's own location
is used, never ``alternativeRoute`` (detours). Direction stays ``unknown`` and
no row is ever ``hard``: ALERT-C directions need the location table, which is
not part of this adapter. Rows with time sub-windows stay soft restrictions.
An empty publication is not proof of free roads and is rejected.
"""
from __future__ import annotations

import hashlib
import zlib

SOURCE = 'nl-ndw-closures'
MAX_XML = 16 * 1024**2
CONTAINER = '{http://datex2.eu/schema/3/messageContainer}messageContainer'
BBOX = [3.2, 50.7, 7.3, 53.7]

FEED = {
    'url': 'https://opendata.ndw.nu/tijdelijke_verkeersmaatregelen_afsluitingen.xml.gz',
    'attribution': 'NDW – Tijdelijke verkeersmaatregelen (afsluitingen)',
    'license': 'CC0-1.0', 'interval': 600, 'ttl': 1800,
    'approved': False, 'enabled': True, 'bbox': BBOX,
    'max_bytes': 4_000_000, 'max_publication_age': 1800,
}

_KNOWN = ('RoadOrCarriagewayOrLaneManagement', 'GeneralNetworkManagement', 'ReroutingManagement')
_CLOSING = ('roadClosed', 'carriagewayClosures')


def xml_body(data):
    """Raw gzip (current NDW delivery) or plain XML, bounded after inflation."""
    if data[:2] != b'\x1f\x8b':
        return data
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        body = decoder.decompress(data, MAX_XML + 1)
    except zlib.error:
        raise ValueError('invalid NDW gzip body') from None
    if not decoder.eof or decoder.unused_data or len(body) > MAX_XML:
        raise ValueError('incomplete or oversized NDW gzip body')
    return body


def publication(f, data, now):
    """Return (payload, publicationTime). ``f`` is traffic.feeds (no import cycle)."""
    root = f.datex_tree(xml_body(data), CONTAINER)
    payloads = [child for child in root if f.tag(child) == 'payload']
    f.require(len(payloads) == 1, 'expected one NDW payload')
    payload = payloads[0]
    f.require(payload.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1] == 'SituationPublication',
              'not an NDW SituationPublication')
    stamps = [child for child in payload if f.tag(child) == 'publicationTime']
    f.require(len(stamps) == 1, 'missing NDW publicationTime')
    stamp = f.instant(stamps[0].text)
    f.require(stamp > 0 and 0 <= now - stamp < FEED['max_publication_age'],
              'invalid or stale NDW publicationTime')
    f.require(not f.descendants(root, 'publicationTruncated'), 'reported incomplete NDW publication')
    return payload, stamp


def _pairs(f, tokens):
    f.require(4 <= len(tokens) <= 8192 and len(tokens) % 2 == 0, 'bad NDW coordinate list')
    pairs = [[float(tokens[i]), float(tokens[i + 1])] for i in range(0, len(tokens), 2)]
    # Latitude and longitude ranges of the Netherlands do not overlap, so the
    # declared scope decides the axis order unambiguously for every line.
    valid = [c for c in (pairs, [p[::-1] for p in pairs])
             if all(BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3] for lon, lat in c)]
    return valid[0] if len(valid) == 1 else None


def _shapes(f, rec):
    refs = [child for child in rec if f.tag(child) == 'locationReference']
    if len(refs) != 1:
        return []
    shapes = []
    for gml in f.descendants(refs[0], 'gmlLineString'):
        coords = _pairs(f, (f.text_once(gml, 'posList') or '').split())
        if coords is None:
            return []
        if all(p == coords[0] for p in coords):
            coords = coords[:1]
        shapes.append(coords if len(coords) <= 512 else coords[:1])
    if shapes:
        return shapes
    points = f.descendants(refs[0], 'pointByCoordinates')
    if len(points) == 1:
        lat, lon = f.text_once(points[0], 'latitude'), f.text_once(points[0], 'longitude')
        if lat and lon:
            try:
                return [[f.point([float(lon), float(lat)], BBOX)]]
            except ValueError:
                return []
    return []


def parse(f, data, now):
    payload, _stamp = publication(f, data, now)
    situations = [child for child in payload if f.tag(child) == 'situation']
    f.require(bool(situations), 'empty NDW publication is not proof of free roads')
    emitted = rejected = 0
    for situation in situations:
        records = [child for child in situation if f.tag(child) == 'situationRecord']
        f.require(bool(records), 'empty NDW situation')
        for rec in records:
            native = rec.get('id')
            f.require(bool(native) and len(native) <= 512 and native.isprintable(), 'invalid NDW record ID')
            typ = rec.attrib.get(f.XSI + 'type', '').rsplit(':', 1)[-1]
            if typ == 'ReroutingManagement':
                continue  # detour advice for a closure, not an obstruction itself
            if typ not in _KNOWN:
                rejected += 1
                continue
            status = f.text_once(rec, 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            f.require(status in ('definedByValidityTimeSpec', 'active'), 'unknown NDW validity status')
            start = f.instant(f.text_once(rec, 'overallStartTime'))
            end = f.instant(f.text_once(rec, 'overallEndTime'))
            if (start and end and start >= end) or (end and end <= now):
                continue
            shapes = _shapes(f, rec)
            if not shapes:
                rejected += 1
                continue
            conditional = bool(f.descendants(rec, 'validPeriod') or f.descendants(rec, 'exceptionPeriod'))
            mandatory = f.text_once(rec, 'complianceOption') == 'mandatory'
            action = f.text_once(rec, 'roadOrCarriagewayOrLaneManagementType')
            possible = typ == 'RoadOrCarriagewayOrLaneManagement' and action in _CLOSING and mandatory
            kind = 'closure' if possible and not conditional else 'restriction'
            key = 'nl-' + hashlib.sha256(native.encode()).hexdigest()
            for index, coords in enumerate(shapes):
                emitted += 1
                yield f.event(SOURCE, key if len(shapes) == 1 else f'{key}-{index}', kind, coords, '',
                              start, end, extra={'possible_closure': True} if possible else None)
    f.require(not rejected or emitted > 0, 'cannot establish an NDW snapshot with only rejected records')
