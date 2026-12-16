"""Navarra open-data adapter with synthetic, invented fixtures only."""
import json
import math
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at
from traffic import navarra

SRC = navarra.SOURCE
NOW = navarra._stamp('16 Dec 2026 18:30')


def row(i=1, stamp='16 Dec 2026 18:16', effect='Afección en la calzada', cat='Obras', day='11 Dec 2026',
        x='610000', y='4742000'):
    return [i, stamp, 'Invented title', 'NA-99 INVENTED PK 3', day, 'Leve', effect, cat, 'OBRAS', 'Invented text', x, y, 'NA-99', '3']


def document(*rows, fields=None):
    return ('﻿' + json.dumps({'fields': [{'id': n, 'type': 'text'} for n in (fields or navarra.FIELDS)],
                                   'records': list(rows)})).encode('utf-8')


def forward(lon, lat):
    """Independent forward transverse Mercator (Snyder) on GRS80, zone 30."""
    a, f = 6378137.0, 1 / 298.257222101
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    phi, lam = math.radians(lat), math.radians(lon + 3.0)
    n = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    t, c, aa = math.tan(phi) ** 2, ep2 * math.cos(phi) ** 2, lam * math.cos(phi)
    m = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi
             - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi)
             - (35 * e2 ** 3 / 3072) * math.sin(6 * phi))
    x = 0.9996 * n * (aa + (1 - t + c) * aa ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * ep2) * aa ** 5 / 120) + 500000
    y = 0.9996 * (m + n * math.tan(phi) * (aa * aa / 2 + (5 - t + 9 * c + 4 * c * c) * aa ** 4 / 24
                                           + (61 - 58 * t + t * t + 600 * c - 330 * ep2) * aa ** 6 / 720))
    return x, y


class NavarraAdapter(unittest.TestCase):
    def test_projection_reference_and_round_trip(self):
        lon, lat = navarra.utm30_to_wgs84(500000, 4649776.22)      # 42 N on the central meridian
        self.assertAlmostEqual(lon, -3.0, places=6)
        self.assertAlmostEqual(lat, 42.0, places=6)
        for lon, lat in ((-1.64, 42.82), (-0.99, 42.97), (-2.4, 42.1), (-1.2, 43.2)):
            back = navarra.utm30_to_wgs84(*forward(lon, lat))
            self.assertAlmostEqual(back[0], lon, places=6)
            self.assertAlmostEqual(back[1], lat, places=6)

    def test_registered_live_never_hard(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC-BY-4.0')
        self.assertTrue(feed['url'].startswith('https://datosabiertos.navarra.es/'))
        self.assertLessEqual(feed['interval'], feed['ttl'])

    def test_kinds_and_possible_closure(self):
        rows = list(parse(SRC, document(row(1), row(2, effect='Carretera cortada'), row(3, effect='Ramal cortado'),
                                        row(4, cat='Meteorológicas', effect='Desvío del tráfico')), NOW))
        kinds = sorted((r['kind'], bool(r.get('possible_closure'))) for r in rows)
        self.assertEqual(kinds, [('restriction', False), ('restriction', True), ('restriction', True), ('works', False)])
        for r in rows:
            self.assertFalse(r['hard'])
            self.assertEqual((r['valid_from'], r['valid_until'], r['road'], r['direction']), (0, 0, '', 'unknown'))
            self.assertEqual(r['valid_until_day'], None)
            self.assertTrue(r['id'].startswith('es-na-'))
            self.assertTrue(-2.6 < r['geometry'][0][0] < -0.7)
        [normal] = normalize_events(rows[:1], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])

    def test_future_start_and_bad_row(self):
        rows = list(parse(SRC, document(row(1, day='20 Dec 2026'), row(2), row(3, x='0', y='0')), NOW))
        self.assertEqual(len(rows), 1)

    def test_rejects_schema_stale_empty_and_undated(self):
        with self.assertRaises(ValueError):
            list(parse(SRC, document(row(1), fields=navarra.FIELDS[::-1]), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(row(1, stamp='10 Dec 2026 18:16')), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(row(1, stamp='soon')), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(row(1, x='0', y='0')), NOW))

    def test_publication_time(self):
        self.assertEqual(published_at(SRC, document(row(1)), NOW), navarra._stamp('16 Dec 2026 18:16'))


if __name__ == '__main__':
    unittest.main()
