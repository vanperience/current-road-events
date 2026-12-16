"""Spain / Comunidad Foral de Navarra, road status incidents (JSON dump of the open-data portal).

The Government of Navarra publishes the road status of its regional network as
dataset "Información sobre el estado de las carreteras de Navarra" (Creative
Commons Attribution 4.0 on the portal's dataset page, updated every 15 minutes).
The JSON dump is a table: coordinates are ETRS89 / UTM zone 30N (EPSG:25830,
converted here with the inverse transverse Mercator series; ETRS89 and WGS84
differ by less than a metre), the start is a civil day and there is no end.

The titles and descriptions are free text and never leave the adapter. The
structured field ``Afeccion`` decides: ``Carretera cortada`` is a possible
closure, and without any end date it is only a restriction, never a closure
and never hard. Works and other effects are works or restrictions.
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

SOURCE = 'es-navarra-incidencias'
BBOX = [-2.6, 41.9, -0.7, 43.4]
MAX_AGE = 5400

FEED = {
    'url': 'https://datosabiertos.navarra.es/datastore/dump/9323f68f-9c8f-47e1-884c-d6985b957606?format=json&bom=True',
    'attribution': 'Gobierno de Navarra – Centro de Control de Conservación de Carreteras',
    'license': 'CC-BY-4.0', 'interval': 900, 'ttl': 2700,
    'approved': False, 'enabled': True, 'bbox': BBOX, 'max_bytes': 300_000,
}

FIELDS = ['_id', 'Ultima_actualizacion', 'Titulo', 'Ubicacion', 'Fecha_incidencia', 'Gravedad', 'Afeccion',
          'Categoria', 'Tipo', 'Otros_datos', 'Coord_X_en_EPSG_25830', 'Coord_Y_en_EPSG_25830', 'Carretera', 'PK']
_MONTHS = {m: i + 1 for i, m in enumerate('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split())}
_STAMP = re.compile(r'(\d\d) ([A-Z][a-z]{2}) (\d{4}) (\d\d):(\d\d)')
_DAY = re.compile(r'(\d\d) ([A-Z][a-z]{2}) (\d{4})')

# GRS80
_A = 6378137.0
_F = 1 / 298.257222101
_E2 = _F * (2 - _F)
_EP2 = _E2 / (1 - _E2)
_K0 = 0.9996
_LON0 = math.radians(-3.0)          # zone 30


def utm30_to_wgs84(x, y):
    """Return (lon, lat) in degrees for ETRS89 / UTM 30N (northern hemisphere)."""
    m = y / _K0
    mu = m / (_A * (1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - _E2)) / (1 + math.sqrt(1 - _E2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
            + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    s, c, t = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    n1 = _A / math.sqrt(1 - _E2 * s * s)
    r1 = _A * (1 - _E2) / (1 - _E2 * s * s) ** 1.5
    t1, c1 = t * t, _EP2 * c * c
    d = (x - 500000.0) / (n1 * _K0)
    lat = phi1 - (n1 * t / r1) * (d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * _EP2) * d ** 4 / 24
                                  + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * _EP2 - 3 * c1 * c1) * d ** 6 / 720)
    lon = _LON0 + (d - (1 + 2 * t1 + c1) * d ** 3 / 6
                   + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * _EP2 + 24 * t1 * t1) * d ** 5 / 120) / c
    return math.degrees(lon), math.degrees(lat)


def _day(value):
    m = _DAY.fullmatch(value) if isinstance(value, str) else None
    if not m or m.group(2) not in _MONTHS:
        return None
    try:
        return date(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1)))
    except ValueError:
        return None


def _stamp(value):
    m = _STAMP.fullmatch(value) if isinstance(value, str) else None
    if not m or m.group(2) not in _MONTHS:
        return 0
    try:
        local = datetime(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1)), int(m.group(4)), int(m.group(5)),
                         tzinfo=ZoneInfo('Europe/Madrid'))
    except ValueError:
        return 0
    return int(local.timestamp())


def snapshot(f, data, now):
    document = f.as_object(f.strict_json(data))
    f.require([c.get('id') for c in f.sequence(document.get('fields')) if isinstance(c, dict)] == FIELDS,
              'unexpected Navarra schema')
    rows = f.sequence(document.get('records'))
    f.require(len(rows) <= 2000, 'oversized Navarra snapshot')
    for row in rows:
        f.require(isinstance(row, list) and len(row) == len(FIELDS), 'unexpected Navarra row')
    stamps = [_stamp(row[1]) for row in rows]
    f.require(bool(rows), 'empty Navarra snapshot is not proof of free roads')
    f.require(all(stamps), 'undated Navarra rows')
    served = max(stamps)
    f.require(-900 <= now - served <= MAX_AGE, 'stale Navarra snapshot')
    return rows, served


def published_at(f, data, now):
    return snapshot(f, data, now)[1]


def parse(f, data, now):
    rows, _served = snapshot(f, data, now)
    local_day = datetime.fromtimestamp(now, ZoneInfo('Europe/Madrid')).date()
    emitted = rejected = 0
    for row in rows:
        record = dict(zip(FIELDS, row))
        key = f.external_id(str(record['_id']))
        effect = record['Afeccion']
        f.require(isinstance(effect, str), 'unexpected Navarra effect')
        start = _day(record['Fecha_incidencia'])
        if start and start > local_day:
            continue
        try:
            position = f.point(list(utm30_to_wgs84(float(record['Coord_X_en_EPSG_25830']),
                                                   float(record['Coord_Y_en_EPSG_25830']))), BBOX)
        except (TypeError, ValueError):
            rejected += 1
            continue
        possible = effect.strip().lower() in ('carretera cortada', 'ramal cortado')
        works = str(record['Categoria']).strip().lower() == 'obras'
        kind = 'restriction' if possible or not works else 'works'
        extra = {'valid_from_day': start.isoformat() if start else None, 'valid_until_day': None}
        if possible:
            extra['possible_closure'] = True
        emitted += 1
        yield f.event(SOURCE, 'es-na-' + hashlib.sha256(key.encode()).hexdigest(), kind, [position], '', extra=extra)
    f.require(not rejected or emitted > 0, 'cannot establish a Navarra snapshot with only rejected rows')
