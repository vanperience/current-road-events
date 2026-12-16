"""South Tyrol WFS adapter with synthetic, invented fixtures only."""
from datetime import datetime, timedelta, timezone
import json
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at
from traffic import southtyrol

NOW = 1797356079            # 2026-12-15T... UTC
SRC = southtyrol.SOURCE
DAY = datetime.fromtimestamp(NOW, timezone(timedelta(hours=1))).date()


def feature(i=1, code='BAUSTELLE', begin=None, end=None, geometry=None):
    begin = (DAY - timedelta(days=5)).isoformat() + 'Z' if begin is None else begin
    end = (DAY + timedelta(days=5)).isoformat() + 'Z' if end is None else end
    return {'type': 'Feature', 'id': f'x.{i}',
            'geometry': geometry or {'type': 'Point', 'coordinates': [11.35, 46.5]},
            'properties': {'ID': i, 'TIPO_SUBCODE': code, 'BEGIN_DATE': begin, 'END_DATE': end,
                           'MESSAGE_BODY_D': 'Invented free text', 'STREETNUMBER': 'SS99'}}


def document(*features, served=NOW - 30, matched=None, crs='urn:ogc:def:crs:EPSG::4326'):
    return json.dumps({'type': 'FeatureCollection', 'features': list(features),
                       'numberMatched': len(features) if matched is None else matched,
                       'numberReturned': len(features),
                       'timeStamp': datetime.fromtimestamp(served, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
                       'crs': {'type': 'name', 'properties': {'name': crs}}}).encode()


class SouthTyrolAdapter(unittest.TestCase):
    def test_registered_live_but_never_hard_and_polite(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC0-1.0')
        self.assertTrue(feed['url'].startswith('https://geoservices2.civis.bz.it/'))
        self.assertGreaterEqual(feed['interval'], 600)

    def test_works_and_temporary_closure(self):
        rows = {r['id']: r for r in parse(SRC, document(feature(1), feature(2, 'SPERRE')), NOW)}
        kinds = sorted((r['kind'], bool(r.get('possible_closure'))) for r in rows.values())
        self.assertEqual(kinds, [('restriction', True), ('works', False)])
        for r in rows.values():
            self.assertFalse(r['hard'])
            self.assertEqual((r['valid_from'], r['valid_until'], r['road'], r['direction']), (0, 0, '', 'unknown'))
            self.assertEqual(r['geometry'], [[11.35, 46.5]])
            self.assertTrue(r['id'].startswith('it-bz-'))
            self.assertIn('valid_until_day', r)
        [normal] = normalize_events([next(iter(rows.values()))], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])

    def test_ended_and_open_end(self):
        rows = list(parse(SRC, document(feature(1, end=(DAY - timedelta(days=1)).isoformat() + 'Z'),
                                        feature(2, end='None'), feature(3, end=None)), NOW))
        self.assertEqual(len(rows), 2)

    def test_reversed_interval_alone_is_not_a_snapshot(self):
        with self.assertRaises(ValueError):
            parse(SRC, document(feature(1, begin='2026-12-10Z', end='2026-12-01Z')), NOW)

    def test_rejects_stale_partial_and_foreign(self):
        with self.assertRaises(ValueError):
            parse(SRC, document(feature(1), served=NOW - 4000), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(feature(1), matched=5), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(feature(1), crs='urn:ogc:def:crs:EPSG::31370'), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(feature(1, code='ANDERES')), NOW)

    def test_point_outside_scope_is_rejected_but_others_survive(self):
        rows = list(parse(SRC, document(feature(1), feature(2, geometry={'type': 'Point', 'coordinates': [2.0, 41.0]})), NOW))
        self.assertEqual(len(rows), 1)

    def test_publication_time(self):
        self.assertEqual(published_at(SRC, document(feature(1), served=NOW - 60), NOW), NOW - 60)


if __name__ == '__main__':
    unittest.main()
