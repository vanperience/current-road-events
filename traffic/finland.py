"""Bounded Fintraffic v2 current traffic-announcement adapter, without raw storage."""
import hashlib
import json
import re
import math
from datetime import datetime

SOURCE = 'fi-traffic-announcements'
PUBLICATION_AGE = 7200
FEED = {
    'url': 'https://tie.digitraffic.fi/api/traffic-message/v2/traffic-announcements',
    'attribution': ('Fintraffic / digitraffic.fi; CC BY 4.0; normalized and split geometry; '
                    'https://www.digitraffic.fi/en/terms-of-service/'),
    'license': 'CC-BY-4.0 https://creativecommons.org/licenses/by/4.0/',
    'interval': 60, 'ttl': 180, 'max_publication_age': PUBLICATION_AGE,
    'approved': True, 'enabled': True, 'bbox': [19.0, 59.0, 32.0, 70.2],
    'max_bytes': 3_000_000,
    'headers': {'Accept-Encoding': 'gzip', 'Digitraffic-User': 'Vanperience/CurrentRoadEvents',
                'User-Agent': 'CurrentRoadEvents-Finland/2.0'},
}
_CLOSED = 'Tie on suljettu liikenteeltä'.casefold()
_HARD_FEATURES = {_CLOSED, 'Tapahtumapaikalla on käytössä kiertotie'.casefold(),
                  'Kiertotien kuvaus'.casefold(), 'Paikalla on kiertotieopastus'.casefold(),
                  'Onnettomuus'.casefold(), 'Onnettomuuspaikan pelastus- ja raivaustyöt käynnissä'.casefold(),
                  'Onnettomuus, jossa on mukana raskas ajoneuvo'.casefold()}
_QUALIFIED = re.compile(r'lukuun ottamatta|paitsi|ajoittain|öisin|vain |sallitt|sallitaa|asukas|'
                       r'tonttiliikenne|paikallisliikenne|henkilöaut|linja-auto|jalankul|polkupyör|'
                       r'\bexcept\b|\bonly\b|\bintermittent\b', re.IGNORECASE)
_TYPES = {'general', 'preliminary accident report', 'accident report', 'unconfirmed observation', 'ended', 'retracted'}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)', value):
        return 0
    try:
        return max(0, int(datetime.fromisoformat(value).timestamp()))
    except (ValueError, OverflowError):
        return 0


def _pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, 'duplicate Finland JSON field')
        result[key] = value
    return result


def document(data):
    require(isinstance(data, bytes) and 0 < len(data) <= FEED['max_bytes'], 'Finland body budget')
    def reject(_value):
        raise ValueError('non-finite Finland JSON')
    result = json.loads(data, object_pairs_hook=_pairs, parse_constant=reject)
    require(isinstance(result, dict) and result.get('type') == 'FeatureCollection', 'not a Finland FeatureCollection')
    require(isinstance(result.get('features'), list) and len(result['features']) <= 4096, 'invalid Finland feature count')
    return result


def publication(data, now):
    stamp = instant(document(data).get('dataUpdatedTime'))
    require(stamp > 0 and 0 <= now - stamp < PUBLICATION_AGE, 'invalid or stale Finland dataUpdatedTime')
    return stamp


def _point(value):
    require(isinstance(value, list) and len(value) == 2, 'invalid Finland point')
    west, south, east, north = FEED['bbox']
    require(all(type(v) in (float, int) for v in value)
            and west <= value[0] <= east and south <= value[1] <= north, 'Finland point outside registered area')
    return value


def geometries(shape):
    require(isinstance(shape, dict), 'missing Finland geometry')
    typ, coords = shape.get('type'), shape.get('coordinates')
    if typ == 'Point':
        return [[_point(coords)]]
    if typ in ('LineString', 'MultiLineString'):
        lines = [coords] if typ == 'LineString' else coords
        require(isinstance(lines, list) and 1 <= len(lines) <= 128, 'invalid Finland line members')
        output = []
        for line in lines:
            require(isinstance(line, list) and 2 <= len(line) <= 32768, 'invalid Finland line')
            checked = [_point(p) for p in line]
            # Cut only at existing vertices; never join separate carriageways.
            chunk, length = [checked[0]], 0.0
            for p in checked[1:]:
                step = distance(chunk[-1], p)
                if len(chunk) >= 512 or length + step > 5000:
                    if len(chunk) > 1:
                        output.append(chunk)
                    chunk, length = [chunk[-1]], 0.0
                chunk.append(p)
                length += step
            if len(chunk) > 1:
                output.append(chunk)
        return output
    if typ in ('Polygon', 'MultiPolygon'):
        polygons = [coords] if typ == 'Polygon' else coords
        require(isinstance(polygons, list) and 1 <= len(polygons) <= 128, 'invalid Finland area members')
        output = []
        for polygon in polygons:
            require(isinstance(polygon, list) and bool(polygon), 'missing Finland area ring')
            ring = polygon[0]
            require(isinstance(ring, list) and 4 <= len(ring) <= 32768, 'invalid Finland area ring')
            require(ring[0] == ring[-1], 'unclosed Finland area')
            output.append([_point(ring[0])])
        # Area reports remain a representative point warning, never a road line.
        return output
    raise ValueError('unsupported Finland geometry')


def distance(a, b):
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    angle = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(math.radians(b[0]-a[0])/2)**2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(angle)))


def _times(period):
    require(isinstance(period, dict), 'missing Finland time period')
    start = instant(period.get('startTime'))
    end = instant(period.get('endTime'))
    require(start > 0 and (not end or start < end), 'invalid Finland validity interval')
    require(period.get('endTime') is None or end > 0, 'unparseable Finland end time')
    return start, end


def parse(data, now, *, supplement=None):
    doc = document(data)
    stamp = publication(data, now)
    known, output = set(), []
    for feature in doc['features']:
        require(isinstance(feature, dict) and feature.get('type') == 'Feature', 'invalid Finland feature')
        props = feature.get('properties')
        require(isinstance(props, dict), 'missing Finland properties')
        sid = props.get('situationId')
        require(isinstance(sid, str) and 0 < len(sid) <= 256 and sid not in known, 'duplicate or invalid Finland situation ID')
        known.add(sid)
        require(props.get('situationType') == 'traffic announcement', 'wrong Finland feed type')
        require(type(props.get('version')) is int and props['version'] > 0, 'invalid Finland version')
        require(0 < instant(props.get('versionTime')) <= stamp, 'unbound Finland version time')
        state = props.get('trafficAnnouncementType')
        require(state in _TYPES, 'unknown Finland announcement state')
        if state in ('ended', 'retracted'):
            continue
        announcements = props.get('announcements')
        require(isinstance(announcements, list) and len(announcements) == 1, 'ambiguous Finland language set')
        a = announcements[0]
        require(isinstance(a, dict) and a.get('language') == 'fi', 'unknown Finland announcement language')
        require(not a.get('earlyClosing') or a['earlyClosing'] in ('closed', 'canceled'), 'unknown Finland early closing')
        if a.get('earlyClosing') in ('closed', 'canceled'):
            continue
        start, end = _times(a.get('timeAndDuration'))
        if end and end <= now:
            continue
        features = a.get('features', [])
        require(isinstance(features, list), 'invalid Finland feature attributes')
        closed, conditional = [], False
        for item in features:
            require(isinstance(item, dict) and isinstance(item.get('name'), str), 'invalid Finland restriction name')
            if ' '.join(item['name'].split()).casefold() == _CLOSED:
                if item.get('timeAndDuration') is not None:
                    left, right = _times(item['timeAndDuration'])
                    left = max(start, left)
                    right = min(e for e in (end, right) if e) if end or right else 0
                    if right and (right <= now or left >= right):
                        continue
                    conditional = conditional or left > now
                    closed.append((left, right))
                else:
                    closed.append((start, end))
        closed = list(dict.fromkeys(closed))
        possible = bool(closed)
        kind = 'restriction' if possible and (conditional or len(closed) > 1 or state == 'unconfirmed observation') else 'closure' if possible else 'incident'
        if len(closed) == 1 and not conditional:
            start, end = closed[0]
        elif closed and all(right for _left, right in closed):
            end = min(end or max(right for _left, right in closed), max(right for _left, right in closed))
        loc = a.get('locationDetails', {}).get('roadAddressLocation', {})
        primary = loc.get('primaryPoint', {})
        secondary = loc.get('secondaryPoint', {})
        road = primary.get('roadAddress', {}).get('road')
        other = secondary.get('roadAddress', {}).get('road')
        road = str(road) if type(road) is int and 0 < road <= 99999 and other in (None, road) else ''
        direction = 'both' if loc.get('direction') == 'both' else 'unknown'
        key = 'fi-' + hashlib.sha256(sid.encode()).hexdigest()
        proof = (supplement or {}).get(key, {})
        endpoint_codes = [p.get('alertCLocation', {}).get('locationCode') for p in (primary, secondary)]
        endpoint_digest = ''
        if all(type(code) in (str, int) and str(code).isdigit() and int(code) > 0 for code in endpoint_codes):
            endpoint_digest = hashlib.sha256(json.dumps([str(int(code)) for code in endpoint_codes],
                                            sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if (direction == 'unknown' and proof.get('direction') == 'both' and road
                and proof.get('road') == road and proof.get('version') == props['version']
                and proof.get('version_time') == instant(props.get('versionTime'))
                and endpoint_digest and proof.get('endpoint_digest') == endpoint_digest):
            direction = 'both'
        attributes = {' '.join(item['name'].split()).casefold() for item in features}
        qualifiers = ' '.join(str(a.get(k, '')) for k in ('additionalInformation', 'comment'))
        qualifiers += ' ' + ' '.join(str(item.get('description', '')) for item in features)
        ongoing = kind == 'closure' and start <= now and not end
        eligible = (kind == 'closure' and direction == 'both' and bool(road) and bool(start)
                    and start <= now and (not end or now < end) and state in ('general', 'accident report')
                    and attributes <= _HARD_FEATURES and not a.get('roadWorkPhases')
                    and not _QUALIFIED.search(qualifiers))
        for index, points in enumerate(geometries(feature.get('geometry'))):
            output.append({'id': key + '-' + str(index), 'source': SOURCE, 'kind': kind,
                           'direction': direction, 'geometry': points, 'road': road,
                           'valid_from': start, 'valid_until': end,
                           'hard': bool(eligible and len(points) > 1 and any(p != points[0] for p in points[1:])
                                        and sum(distance(a, b) for a, b in zip(points, points[1:])) <= 5000),
                           **({'status': 'ongoing'} if ongoing else {}),
                           **({'possible_closure': True} if possible else {})})
    return output
