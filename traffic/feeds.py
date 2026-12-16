"""Bounded import adapters for official traffic closure and roadwork feeds."""

import hashlib
import json
import math
import re
from datetime import date, datetime
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo
from .finland import FEED as FINLAND_FEED, SOURCE as FINLAND_SOURCE, parse as finland_parse, publication as finland_publication
from .nrw_validity import finite_windows
from . import belgium, cyprus, france, iceland, navarra, netherlands, southtyrol, spain


FEEDS = {
    FINLAND_SOURCE: FINLAND_FEED,
    netherlands.SOURCE: netherlands.FEED,
    france.SOURCE: france.FEED,
    spain.SOURCE: spain.FEED,
    belgium.SOURCE: belgium.FEED,
    cyprus.SOURCE: cyprus.FEED,
    southtyrol.SOURCE: southtyrol.FEED,
    iceland.SOURCE: iceland.FEED,
    navarra.SOURCE: navarra.FEED,
    'de-be-berlin': {
        'url': 'https://api.viz.berlin.de/daten/baustellen_sperrungen_viz.json',
        'attribution': ('Digitale Plattform Stadtverkehr Berlin / Baustellen, Sperrungen und sonstige '
                        'Störungen von besonderem verkehrlichem Interesse'),
        'license': 'dl-de-by-2.0', 'interval': 300, 'ttl': 600,
        'approved': True, 'enabled': True, 'bbox': [13.07, 52.33, 13.77, 52.68],
        'max_bytes': 1_000_000, 'representation_header': 'Last-Modified',
        'max_publication_age': 3900,
    },
    'lu-cita': {
        'url': 'https://cita.lu/info_trafic/datex/situationrecord36',
        'attribution': 'Administration des Ponts et Chaussées – CITA Luxembourg',
        'license': 'CC0-1.0', 'interval': 60, 'ttl': 180,
        'approved': False, 'enabled': True, 'bbox': [5.72, 49.40, 6.56, 50.20],
        'max_bytes': 300_000, 'max_publication_age': 300,
    },
    'fr-lyon': {
        'url': ('https://data.grandlyon.com/geoserver/metropole-de-lyon/ows?SERVICE=WFS&VERSION=2.0.0&'
                'request=GetFeature&typename=metropole-de-lyon:pvo_patrimoine_voirie.pvochantierperturbant&'
                'outputFormat=application/json&SRSNAME=EPSG:4326'),
        'attribution': 'Métropole de Lyon – Chantiers perturbants',
        'license': 'Etalab-2.0', 'interval': 1800, 'ttl': 3600,
        'approved': False, 'enabled': True, 'bbox': [4.67, 45.54, 5.13, 46.04], 'max_bytes': 800_000,
    },
    'at-wien': {
        'url': ('https://data.wien.gv.at/daten/geo?service=WFS&request=GetFeature&version=1.1.0&'
                'typeName=ogdwien:BAUSTELLENLINOGD&srsName=EPSG:4326&outputFormat=json'),
        'attribution': 'Stadt Wien – data.wien.gv.at',
        'license': 'CC-BY-4.0', 'interval': 1800, 'ttl': 3600,
        'approved': False, 'enabled': True, 'bbox': [16.17, 48.10, 16.59, 48.34], 'max_bytes': 300_000,
    },
    'de-nw-aachen': {
        'url': ('https://bsis.aachen.de/geoserver/ows?service=WFS&version=2.0.0&request=GetFeature&'
                'typeNames=BSIS:PUNKTE_ALLE&outputFormat=application/json&srsName=EPSG:4326'),
        'attribution': 'Stadt Aachen – Baustelleninformationssystem',
        'license': 'unverified', 'interval': 1800, 'ttl': 3600,
        'approved': False, 'enabled': False, 'bbox': [5.89, 50.60, 6.23, 50.87], 'max_bytes': 800_000,
    },
    'de-nw-bonn-works': {
        'url': 'https://www.mobilitaetsdaten.nrw/api/systemadapter-mobilithek-exporter/arbeitsstellen-bonn.xml',
        'attribution': 'Stadt Bonn – Arbeitsstellen Bonn (MOBIDROM)',
        'license': 'dl-de-by-2.0', 'interval': 3_600, 'ttl': 7_200,
        'cadence': 'daily', 'max_publication_age': 36 * 3_600,
        'approved': False, 'enabled': False, 'bbox': [6.92, 50.56, 7.28, 50.81], 'max_bytes': 500_000,
    },
    'de-nw-works': {
        'url': 'https://www.mobilitaetsdaten.nrw/api/systemadapter-mobilithek-exporter/arbeitsstellen-nrw.xml',
        'attribution': 'NRW.Mobidrom GmbH – Gebündelte Daten Arbeitsstellen NRW',
        'license': 'CC-BY-4.0', 'interval': 600, 'ttl': 900,
        'approved': False, 'enabled': True, 'bbox': [5.80, 50.20, 9.55, 52.56], 'max_bytes': 6_000_000,
        'max_publication_age': 1_800,
        'headers': {'Accept-Encoding': 'gzip'},
    },
    'de-bw': {
        'url': 'https://api.mobidata-bw.de/datasets/traffic/roadworks/roadworks_svzbw.datex2.xml',
        'attribution': 'Verkehrsministerium Baden-Württemberg – MobiData BW',
        'license': 'dl-de-by-2.0', 'interval': 1800, 'ttl': 3600,
        'approved': False, 'enabled': False, 'bbox': [7.46, 47.50, 10.51, 49.80], 'max_bytes': 8_000_000,
    },
}

DATEX_PAYLOAD = '{http://datex2.eu/schema/3/d2Payload}'
DATEX_SITUATION = '{http://datex2.eu/schema/3/situation}'
DATEX_V2 = '{http://datex2.eu/schema/2/2_0}'
XSI = '{http://www.w3.org/2001/XMLSchema-instance}'
# A structured full closure can also apply to bicycles or pedestrians.
# Only affirmative, unconditional clauses are eligible. Unknown qualifications
# (night, access exemptions, alternating traffic) remain available for warnings.
VIZ_UNCONDITIONAL = re.compile(
    r'(?:Leitungsarbeiten|Leitungsbau(?:arbeiten)?|Gleis(?:bau)?arbeiten|Brückenbauarbeiten|'
    r'Bauarbeiten|Straßenbauarbeiten|Brückenschäden|Tiefbauarbeiten|Kraneinsatz|'
    r'Rohrbruch|Wasserrohrbruch|Hochbauarbeiten|Brückenneubau|Fahrbahnsanierung|Havarie|'
    r'Neubau [\w-]+brücke|Gleis- und Leitungsarbeiten), '
    r'(?:Vollsperrung für (?:den )?(?:Kfz-Verkehr|Kfz- und Radverkehr|Kfz-, Rad- und Fußverkehr)'
    r'(?: gesperrt)?|(?:die Fahrbahn ist )?für (?:den )?Kfz-Verkehr voll gesperrt|Vollsperrung)'
    r'(?:\. (?:Im Anschluss folgen weitere Arbeiten(?: \(bis Anfang [0-9]{4}\))?|'
    r'Eine Umleitung ist ausgeschildert|Umleitungen sind ausgeschildert|'
    r'Radfahrende und zu Fuß Gehende können die Brücke passieren))?\.?', re.IGNORECASE,
)
# Amtlich belegte, im geprüften VIZ-Straßenzug vorkommende Ortsteile.
VIZ_DISTRICT_SUFFIXES = frozenset({
    'Adlershof', 'Bohnsdorf', 'Borsigwalde', 'Buch', 'Charlottenburg', 'Falkenhagener Feld',
    'Friedrichshain', 'Gesundbrunnen', 'Karlshorst', 'Kreuzberg', 'Köpenick', 'Lankwitz',
    'Lichtenberg', 'Lichtenrade', 'Lichterfelde', 'Mahlsdorf', 'Marienfelde', 'Marzahn',
    'Mitte', 'Moabit', 'Neukölln', 'Niederschönhausen', 'Pankow', 'Prenzlauer Berg',
    'Reinickendorf', 'Schöneberg', 'Steglitz', 'Tegel', 'Tempelhof', 'Tiergarten', 'Wedding',
    'Weißensee', 'Wilmersdorf', 'Zehlendorf',
})


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def as_object(value):
    require(isinstance(value, dict), 'expected object')
    return value


def sequence(value):
    require(isinstance(value, list), 'expected array')
    return value


def label(value, limit=120):
    if not isinstance(value, str):
        return ''
    # Never publish provider descriptions, contact fields, HTML or addresses.
    return ' '.join(value.split())[:limit] if not any(c in value for c in '<>') else ''


def external_id(value):
    require(type(value) is int or (isinstance(value, str) and 0 < len(value) <= 128 and
                                   re.fullmatch(r'[A-Za-z0-9._:/-]+', value)), 'invalid source ID')
    return str(value)


def strict_json(data):
    def no_duplicate(pairs):
        output = {}
        for key, value in pairs:
            require(key not in output, 'duplicate JSON key')
            output[key] = value
        return output

    def no_constant(name):
        raise ValueError('invalid JSON numeric constant ' + name)

    return json.loads(data, object_pairs_hook=no_duplicate, parse_constant=no_constant)


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)', value
    ):
        return 0
    try:
        return max(0, int(datetime.fromisoformat(value).timestamp()))
    except (ValueError, OverflowError, OSError):
        return 0


def berlin_time(value):
    if not isinstance(value, str):
        return 0
    if instant(value):
        return instant(value)
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?', value):
        return 0
    try:
        naive = datetime.fromisoformat(value)
    except ValueError:
        return 0
    zone = ZoneInfo('Europe/Berlin')
    candidates = {int(naive.replace(tzinfo=zone, fold=fold).timestamp()) for fold in (0, 1)}
    # Daylight-saving folds and gaps are not a known source validity time.
    valid = [epoch for epoch in candidates if datetime.fromtimestamp(epoch, zone).replace(tzinfo=None) == naive]
    return valid[0] if len(valid) == 1 and valid[0] > 0 else 0


def civil_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dZ?', value):
        return None
    try:
        return date.fromisoformat(value.removesuffix('Z'))
    except ValueError:
        return None


def point(value, bbox):
    require(isinstance(value, (list, tuple)) and len(value) == 2, 'invalid position')
    lon, lat = value
    require(all(type(x) in (int, float) and math.isfinite(x) for x in value), 'invalid coordinate')
    require(bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3], 'coordinate outside source scope')
    return [lon, lat]


def line(value, bbox):
    positions = [point(p, bbox) for p in sequence(value)]
    require(len(positions) >= 2 and positions.count(positions[0]) != len(positions), 'degenerate line')
    return positions


def geopoint(geometry, bbox):
    """Use a real point on the official geometry. Never turn a surface into a line."""
    kind = geometry.get('type')
    coords = geometry.get('coordinates')
    if kind == 'Point':
        return point(coords, bbox)
    if kind == 'MultiPoint':
        points = [point(p, bbox) for p in sequence(coords)]
        require(bool(points), 'empty point collection')
        return points[0]
    if kind == 'MultiPolygon':
        polygons = sequence(coords)
        require(bool(polygons), 'empty polygon collection')
        first = None
        for polygon in polygons:
            require(bool(sequence(polygon)), 'empty polygon')
            for ring in polygon:
                positions = [point(p, bbox) for p in sequence(ring)]
                require(len(positions) >= 4 and positions[0] == positions[-1], 'unclosed polygon')
                if first is None:
                    first = positions[0]
        return first
    raise ValueError('unexpected geometry type')


def stable_snapshot(data, source_id, now):
    document = as_object(strict_json(data))
    require(document.get('type') == 'FeatureCollection', 'expected complete GeoJSON FeatureCollection')
    features = sequence(document.get('features'))
    require(len(features) <= 5000 and not document.get('next'), 'partial or oversized snapshot')
    for link in sequence(document.get('links', [])):
        require(as_object(link).get('rel') != 'next', 'paginated snapshot')
    if source_id == 'de-be-berlin':
        require(bool(features), 'empty VIZ collection has no completion counter')
    else:
        for key in ('numberMatched', 'numberReturned'):
            require(type(document.get(key)) is int and document[key] == len(features), f'partial WFS snapshot: {key}')
        if 'totalFeatures' in document:
            require(document['totalFeatures'] == len(features), 'partial WFS snapshot: totalFeatures')
        reference = as_object(as_object(document.get('crs')).get('properties')).get('name')
        require(reference == 'urn:ogc:def:crs:EPSG::4326', 'unexpected WFS coordinate system')
        served = instant(document.get('timeStamp'))
        require(served > 0 and -15 <= now - served <= 180, 'stale or undated WFS response')
    for f in features:
        require(as_object(f).get('type') == 'Feature', 'invalid GeoJSON feature')
    return features


def event(source, key, kind, geometry, road, start=0, end=0, *, hard=False, direction='unknown', extra=None):
    title = {'closure': 'Straßensperrung', 'works': 'Baustelle', 'restriction': 'Verkehrseinschränkung', 'incident': 'Verkehrsmeldung'}[kind]
    return {'id': key, 'source': source, 'kind': kind, 'direction': direction,
            'geometry': geometry, 'valid_from': start, 'valid_until': end, 'hard': hard,
            'road': road, 'title': title, **(extra or {})}


def berlin_shape(g, bbox):
    if g.get('type') == 'Point':
        return [geopoint(g, bbox)], False
    require(g.get('type') == 'GeometryCollection', 'unexpected VIZ geometry')
    members = sequence(g.get('geometries'))
    markers, lines = [], []
    for gm in members:
        gm = as_object(gm)
        if gm.get('type') == 'Point':
            markers.append(geopoint(gm, bbox))
        elif gm.get('type') == 'LineString':
            lines.append(line(gm.get('coordinates'), bbox))
        else:
            raise ValueError('unexpected VIZ geometry member')
    if len(lines) == 1 and len(lines[0]) <= 512:
        return lines[0], True
    require(bool(markers or lines), 'empty VIZ geometry')
    return [markers[0] if markers else lines[0][0]], False


def berlin_road(value):
    raw = label(value)
    match = re.fullmatch(r'([\w .–\-]+) \(([^()]+)\)', raw)
    if match and match[2] in VIZ_DISTRICT_SUFFIXES and not re.search(r' (?:-|–|und) ', match[1]):
        return match[1]
    return raw


def berlin(features, now, representation_at):
    source = 'de-be-berlin'
    config = FEEDS[source]
    fresh = type(representation_at) is int and representation_at > 0 and 0 <= now - representation_at < config['max_publication_age']
    # With no HTTP anchor this remains a parser preview. An explicit stale or
    # future representation is an invalid snapshot even for previews.
    if representation_at is not None:
        require(fresh, 'invalid or stale VIZ Last-Modified')
    for f in features:
        p = as_object(f.get('properties'))
        key = external_id(p.get('id'))
        state = p.get('objectState')
        if state in ('deleted', 'cancelled'):
            continue
        severity = p.get('severity')
        require(severity in ('Vollsperrung', 'Fahrtrichtungssperrung', 'keine Sperrung'), 'unknown VIZ severity')
        times = as_object(p.get('validity'))
        start, end = berlin_time(times.get('from')), berlin_time(times.get('to'))
        if start and end:
            require(start < end, 'invalid VIZ validity interval')
        coords, unique_line = berlin_shape(as_object(f.get('geometry')), config['bbox'])
        road = berlin_road(p.get('street'))
        full = severity == 'Vollsperrung' and p.get('direction') == 'Beidseitig'
        lanes, closed = p.get('total_lanes'), p.get('closed_lanes')
        full_lanes = type(lanes) is int and type(closed) is int and 0 < lanes == closed
        text = p.get('content')
        modified = instant(p.get('tstore'))
        # A missing lane census is different from a partial closure. In that case
        # require an explicit motor-vehicle closure in addition to the structured
        # full closure, two independent direction fields and a single named line.
        uncounted = lanes is None and closed is None and isinstance(text, str) and 'kfz' in text.lower()
        single_road = road and not re.search(r'[/()]| (?:-|–|und) ', road)
        hard = bool(config['approved'] and fresh and full and (full_lanes or uncounted) and unique_line and single_road
                    and start and end and 0 < modified <= representation_at
                    and state in ('new', 'modified') and p.get('subtype') == 'Sperrung'
                    and label(p.get('section')).casefold().startswith('in beiden richtungen ')
                    and isinstance(text, str) and VIZ_UNCONDITIONAL.fullmatch(' '.join(text.split())))
        kind = 'closure' if severity != 'keine Sperrung' else 'works'
        yield event(source, key, kind, coords, road, start, end, hard=hard, direction='both' if hard else 'unknown')


def wfs(features, source, now):
    bbox = FEEDS[source]['bbox']
    local_day = datetime.fromtimestamp(now, ZoneInfo('Europe/Vienna')).date()
    rejected_intervals = 0
    emitted = 0
    for f in features:
        p, g = as_object(f.get('properties')), as_object(f.get('geometry'))
        if source == 'at-wien':
            key = external_id(p.get('OBJECTID'))
            road = label(p.get('GISCODE_TXT'))
            start, end = (civil_date(p.get(k)) for k in ('OBJEKT_BEGINN', 'OBJEKT_ENDE'))
            require(g.get('type') == 'LineString' and isinstance(p.get('BEHINDERUNGSART'), str), 'unexpected Vienna schema')
            coords = line(g.get('coordinates'), bbox)
            kind = 'works'
        elif source == 'fr-lyon':
            key = external_id(p.get('gid'))
            road = ''  # nomduchantier and descriptions are not a trusted street identifier.
            start, end = (civil_date(p.get(k)) for k in ('debutchantier', 'finchantier'))
            impact = p.get('typeperturbation')
            require(isinstance(impact, str) and bool(impact), 'unexpected Lyon works impact')
            coords = [geopoint(g, bbox)]
            kind = 'closure' if impact in ('Circulation interdite', 'Circulation interdite de jour') else 'restriction'
        else:
            key = external_id(p.get('gid'))
            road = label(p.get('strassen'))
            start, end = (civil_date(p.get(k)) for k in ('von', 'bis'))
            symbol = p.get('symbol')
            require(isinstance(symbol, str) and bool(symbol), 'unexpected Aachen impact')
            if symbol.endswith(' - abgelaufen'):
                continue
            coords = [geopoint(g, bbox)]
            kind = 'closure' if symbol.startswith('Vollsperrung - ') else 'restriction'
        if start and end and end < start:
            rejected_intervals += 1
            continue
        if end and end < local_day:
            continue
        if len(coords) > 512:
            coords = coords[:1]
        extra = {'valid_from_day': start.isoformat() if start else None,
                 'valid_until_day': end.isoformat() if end else None}
        # Civil days are display metadata, not exact instants or permission.
        emitted += 1
        yield event(source, key, kind, coords, road, extra=extra)
    require(not rejected_intervals or emitted > 0, 'cannot establish an empty snapshot with invalid civil dates')


def datex_tree(data, root_name=DATEX_PAYLOAD + 'payload'):
    # These pinned endpoints use UTF-8. Reject alternative encodings before
    # screening out DTDs/entities, including declarations spelled with NULs.
    decoded = data.decode('utf-8-sig', errors='strict')
    require('\x00' not in decoded and not re.search(r'<!\s*(?:DOCTYPE|ENTITY)', decoded, re.IGNORECASE),
            'XML declarations not allowed')
    root = ET.fromstring(data)
    require(root.tag == root_name, 'unexpected DATEX payload namespace')
    return root


def tag(element):
    return element.tag.rsplit('}', 1)[-1]


def descendants(element, name):
    return [child for child in element.iter() if tag(child) == name]


def text_once(element, name):
    hits = descendants(element, name)
    require(len(hits) <= 1, 'ambiguous DATEX ' + name)
    return hits[0].text if hits else None


def cita_publication(tree, now):
    require(tree.attrib.get(XSI + 'type', '').rsplit(':', 1)[-1] == 'SituationPublication', 'not a SituationPublication')
    stamp = instant(text_once(tree, 'publicationTime'))
    require(stamp > 0 and 0 <= now - stamp < FEEDS['lu-cita']['max_publication_age'], 'invalid or stale CITA publicationTime')
    return stamp


def cita_location(record, bbox):
    locations = descendants(record, 'gmlLineString')
    if len(locations) == 1:
        gml = locations[0]
        require(gml.attrib.get('srsName') == 'urn:ogc:def:crs:EPSG::4326' and
                gml.attrib.get('srsDimension') == '2', 'unsupported CITA GML axes')
        tokens = (text_once(gml, 'posList') or '').split()
        require(4 <= len(tokens) <= 8192 and len(tokens) % 2 == 0, 'bad CITA coordinate list')
        # In this EPSG:4326 DATEX/GML profile the position runs latitude first.
        coords = line([[float(tokens[i+1]), float(tokens[i])] for i in range(0, len(tokens), 2)], bbox)
        return coords if len(coords) <= 512 else coords[:1]
    points = descendants(record, 'pointByCoordinates')
    if len(points) == 1:
        return [point([float(text_once(points[0], 'longitude')), float(text_once(points[0], 'latitude'))], bbox)]
    raise ValueError('no unambiguous CITA location')


def cita(tree, now):
    source = 'lu-cita'
    cita_publication(tree, now)
    require(not descendants(tree, 'publicationTruncated'), 'reported incomplete CITA publication')
    for situation in tree.findall(DATEX_SITUATION + 'situation'):
        records = situation.findall(DATEX_SITUATION + 'situationRecord')
        require(bool(records), 'empty CITA situation')
        for rec in records:
            key = external_id(rec.get('id'))
            typ = rec.attrib.get(XSI + 'type', '').rsplit(':', 1)[-1]
            require(bool(typ), 'missing CITA record type')
            if typ in ('EquipmentOrSystemFault', 'RoadsideAssistance'):
                continue
            methods = {'ConstructionWorks': 'works', 'MaintenanceWorks': 'works', 'Accident': 'incident',
                       'GeneralObstruction': 'restriction', 'RoadOrCarriagewayOrLaneManagement': 'restriction',
                       'EnvironmentalObstruction': 'restriction', 'AnimalPresenceObstruction': 'restriction'}
            require(typ in methods, 'unknown CITA record type')
            status = text_once(rec, 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            require(status in ('definedByValidityTimeSpec', 'active'), 'unknown CITA validity status')
            start = instant(text_once(rec, 'overallStartTime'))
            end = instant(text_once(rec, 'overallEndTime'))
            if start and end:
                require(start < end, 'invalid CITA validity interval')
            coords = cita_location(rec, FEEDS[source]['bbox'])
            yield event(source, key, methods[typ], coords, '', start, end)


def nrw_publication(data, source, now):
    root = datex_tree(data, DATEX_V2 + 'd2LogicalModel')
    [pub] = root.findall(DATEX_V2 + 'payloadPublication')
    require(pub.get(XSI + 'type') == 'SituationPublication', 'not an NRW SituationPublication')
    stamp = instant(text_once(pub, 'publicationTime'))
    max_age = FEEDS[source]['max_publication_age']
    require(stamp > 0 and 0 <= now - stamp < max_age, 'invalid or stale NRW publicationTime')
    require(not descendants(pub, 'publicationTruncated'), 'reported incomplete NRW publication')
    return pub, stamp


def nrw_works(pub, source):
    bbox = FEEDS[source]['bbox']
    rejected = 0
    emitted = 0
    for situation in pub.findall(DATEX_V2 + 'situation'):
        records = situation.findall(DATEX_V2 + 'situationRecord')
        require(bool(records), 'empty NRW situation')
        for rec in records:
            native_id = rec.get('id')
            require(native_id and len(native_id) <= 512 and native_id.isprintable(), 'invalid NRW record ID')
            key = 'nrw-' + hashlib.sha256(native_id.encode()).hexdigest()
            typ = rec.get(XSI + 'type')
            require(typ in ('MaintenanceWorks', 'ConstructionWorks', 'RoadOrCarriagewayOrLaneManagement'),
                    'unexpected NRW works record type')
            status = text_once(rec, 'validityStatus')
            if status in ('suspended', 'inactive'):
                continue
            require(status in ('definedByValidityTimeSpec', 'active'), 'unknown NRW validity status')
            loc = rec.find(DATEX_V2 + 'groupOfLocations')
            shapes = [] if loc is None else descendants(loc, 'gmlLineString')
            if len(shapes) != 1:
                rejected += 1
                continue
            shape = shapes[0]
            require(text_once(shape, 'srsName') == 'WGS84 EPSG 4326', 'unexpected NRW coordinate system')
            tokens = (text_once(shape, 'posList') or '').split()
            require(4 <= len(tokens) <= 8192 and len(tokens) % 2 == 0, 'bad NRW coordinate list')
            pairs = [[float(tokens[i]), float(tokens[i+1])] for i in range(0, len(tokens), 2)]
            candidates = [pairs] if source == 'de-nw-bonn-works' else [pairs, [p[::-1] for p in pairs]]
            # The NRW aggregation contains both axis orders with the same CRS
            # label. Its declared geographic scope disambiguates soft hints only.
            valid = [candidate for candidate in candidates if all(
                bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3] for lon, lat in candidate)]
            if len(valid) != 1:
                rejected += 1
                continue
            coords = valid[0]
            if all(p == coords[0] for p in coords):
                coords = coords[:1]
            start = instant(text_once(rec, 'overallStartTime'))
            end = instant(text_once(rec, 'overallEndTime'))
            if start and end and start >= end:
                rejected += 1
                continue
            action = text_once(rec, 'roadOrCarriagewayOrLaneManagementType')
            # Bonn encodes actual carriageway closures in MaintenanceWorks,
            # not the DATEX road-management enum. Only affirmative complete
            # clauses qualify; partial carriageway/footway works do not.
            restrictions = []
            for comment in descendants(rec, 'generalPublicComment'):
                if text_once(comment, 'commentType2') == 'additionalRestriction':
                    restrictions.extend((text_once(comment, 'value') or '').split(','))
            clauses = [part.strip().casefold() for part in restrictions]
            explicit = bool(clauses) and all(part in (
                'vollsperrung der fahrbahn', 'sperrung einer fahrtrichtung') for part in clauses)
            possible = action == 'roadClosed' or explicit
            # The outer period alone does not establish a current closure when
            # weekly or daily subperiods apply. A known work site remains a hint.
            conditional = bool(descendants(rec, 'validPeriod') or descendants(rec, 'exceptionPeriod'))
            if conditional:
                kind = 'restriction' if possible or typ == 'RoadOrCarriagewayOrLaneManagement' else 'works'
            elif possible:
                kind = 'closure'
            else:
                kind = 'restriction' if typ == 'RoadOrCarriagewayOrLaneManagement' else 'works'
            windows = None
            if possible and conditional:
                specs = descendants(rec, 'validityTimeSpecification')
                if len(specs) == 1:
                    windows = finite_windows(specs[0], instant)
            pieces = [(key, start, end)] if windows is None else [
                (key + '-period-' + hashlib.sha256(f'{a}:{b}'.encode()).hexdigest()[:16], a, b)
                for a, b in windows]
            for piece_key, piece_start, piece_end in pieces:
                emitted += 1
                yield event(source, piece_key, kind, coords if len(coords) <= 512 else coords[:1],
                            label(text_once(shape, 'roadNumber')), piece_start, piece_end,
                            extra={'possible_closure': True} if possible else None)
    require(not rejected or emitted > 0, 'cannot establish an empty snapshot with rejected records')


def _self():
    import sys
    return sys.modules[__name__]


def published_at(source_id, data, now):
    """Return the provider's representation time, if it is in the payload."""
    if source_id == FINLAND_SOURCE:
        return finland_publication(data, now)
    if source_id == 'lu-cita':
        return cita_publication(datex_tree(data), now)
    if source_id == netherlands.SOURCE:
        return netherlands.publication(_self(), data, now)[1]
    if source_id == france.SOURCE:
        return france.publication(_self(), data, now)[1]
    if source_id == spain.SOURCE:
        return spain.publication(_self(), data, now)[1]
    if source_id == belgium.SOURCE:
        return belgium.publication(_self(), data, now)[1]
    if source_id == cyprus.SOURCE:
        return cyprus.publication(_self(), data, now)[1]
    if source_id == southtyrol.SOURCE:
        return southtyrol.published_at(_self(), data, now)
    if source_id == iceland.SOURCE:
        return iceland.published_at(_self(), data, now)
    if source_id == navarra.SOURCE:
        return navarra.published_at(_self(), data, now)
    if source_id in ('de-nw-works', 'de-nw-bonn-works'):
        return nrw_publication(data, source_id, now)[1]
    # A WFS timeStamp dates the response, not the underlying construction reports.
    return None


def ramersdorf_probe(data, now):
    """Offline regression only; do not register an unlicensed traffic endpoint."""
    [record] = sequence(strict_json(data))
    p = as_object(record)
    require(p.get('display_type') == 'CLOSURE_ENTRY_EXIT' and p.get('isBlocked') in ('true', 'false'), 'unknown A562 fixture')
    start = instant(p.get('startTimestamp'))
    g = as_object(p.get('geometry'))
    require(g.get('type') == 'LineString', 'invalid A562 fixture geometry')
    coords = line(g.get('coordinates'), [7.0, 50.6, 7.3, 50.8])
    return event('a562-probe', external_id(p.get('identifier')), 'restriction', coords, 'A 562', start)


def parse(source_id, data, now, *, representation_at=None, supplement=None):
    """Normalize a complete response. Soft rows never become client closures."""
    require(source_id in FEEDS and type(now) is int and now > 0, 'unknown source or clock')
    require(isinstance(data, bytes) and 0 < len(data) <= FEEDS[source_id]['max_bytes'], 'source payload size invalid')
    if source_id == 'lu-cita':
        events = list(cita(datex_tree(data), now))
    elif source_id == netherlands.SOURCE:
        events = list(netherlands.parse(_self(), data, now))
    elif source_id == france.SOURCE:
        events = list(france.parse(_self(), data, now))
    elif source_id == spain.SOURCE:
        events = list(spain.parse(_self(), data, now))
    elif source_id == belgium.SOURCE:
        events = list(belgium.parse(_self(), data, now))
    elif source_id == cyprus.SOURCE:
        events = list(cyprus.parse(_self(), data, now))
    elif source_id == southtyrol.SOURCE:
        events = list(southtyrol.parse(_self(), data, now))
    elif source_id == iceland.SOURCE:
        events = list(iceland.parse(_self(), data, now))
    elif source_id == navarra.SOURCE:
        events = list(navarra.parse(_self(), data, now))
    elif source_id == FINLAND_SOURCE:
        events = finland_parse(data, now, supplement=supplement)
    elif source_id in ('de-nw-works', 'de-nw-bonn-works'):
        events = list(nrw_works(nrw_publication(data, source_id, now)[0], source_id))
    elif source_id == 'de-be-berlin':
        events = list(berlin(stable_snapshot(data, source_id, now), now, representation_at))
    elif source_id in ('at-wien', 'fr-lyon', 'de-nw-aachen'):
        events = list(wfs(stable_snapshot(data, source_id, now), source_id, now))
    else:
        raise ValueError('adapter held pending schema validation')
    ids = {e['id'] for e in events}
    require(len(ids) == len(events), 'duplicate normalized event ID')
    return events
