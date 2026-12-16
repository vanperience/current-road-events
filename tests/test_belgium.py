"""Flemish traffic centre (Belgium) DATEX II v3 adapter with synthetic, invented fixtures only."""
from datetime import datetime, timedelta, timezone
import math
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at
from traffic import belgium

NOW = 1797356079
SRC = belgium.SOURCE
BRUSSELS = timezone(timedelta(hours=1))
LINE = '150000.0 170000.0 150100.0 170050.0 150200.0 170120.0'   # invented Lambert 72 line


def iso(t):
    return datetime.fromtimestamp(t, BRUSSELS).isoformat(timespec='milliseconds')


def lambert(text=LINE, srs='EPSG:31370', direction=None):
    d = (f'<loc:alertCLinear><loc:alertCDirection><loc:alertCDirectionCoded>{direction}</loc:alertCDirectionCoded>'
         f'</loc:alertCDirection></loc:alertCLinear>') if direction else ''
    return (f'<sit:locationReference xsi:type="loc:SingleRoadLinearLocation"><loc:gmlLineString srsName="{srs}">'
            f'<loc:posList>{text}</loc:posList></loc:gmlLineString>{d}</sit:locationReference>')


def wgs(lat=51.05, lon=3.72):
    return (f'<sit:locationReference xsi:type="loc:PointLocation"><loc:pointByCoordinates><loc:pointCoordinates>'
            f'<loc:latitude>{lat}</loc:latitude><loc:longitude>{lon}</loc:longitude></loc:pointCoordinates>'
            f'</loc:pointByCoordinates></sit:locationReference>')


def record(rid='synthetic-1', typ='RoadOrCarriagewayOrLaneManagement', action='roadClosed', status='active',
           start=NOW - 3600, end=NOW + 7200, where=None, probability='certain', extra=''):
    where = lambert() if where is None else where
    times = (f'<com:overallStartTime>{iso(start)}</com:overallStartTime>' if start else '') + \
            (f'<com:overallEndTime>{iso(end)}</com:overallEndTime>' if end else '')
    detail = ''
    if typ == 'RoadOrCarriagewayOrLaneManagement':
        detail = (f'<sit:complianceOption>advisory</sit:complianceOption>'
                  f'<sit:roadOrCarriagewayOrLaneManagementType>{action}</sit:roadOrCarriagewayOrLaneManagementType>')
    return f'''<sit:situationRecord xsi:type="sit:{typ}" id="{rid}" version="1">
      <sit:situationRecordCreationTime>{iso(NOW)}</sit:situationRecordCreationTime>
      <sit:probabilityOfOccurrence>{probability}</sit:probabilityOfOccurrence>
      <sit:validity><com:validityStatus>{status}</com:validityStatus><com:validityTimeSpecification>{times}
      </com:validityTimeSpecification></sit:validity>{where}{extra}{detail}</sit:situationRecord>'''


def document(*records, published=NOW - 60):
    body = ''.join(f'<d2:situation id="s{i}"><sit:headerInformation><com:informationStatus>real</com:informationStatus>'
                   f'</sit:headerInformation>{r}</d2:situation>' for i, r in enumerate(records))
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<d2:payload xmlns:d2="http://datex2.eu/schema/3/d2Payload" xmlns:sit="http://datex2.eu/schema/3/situation"
 xmlns:loc="http://datex2.eu/schema/3/locationReferencing" xmlns:com="http://datex2.eu/schema/3/common"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" modelBaseVersion="3">
<com:feedDescription/><com:publicationTime>{iso(published)}</com:publicationTime>
<com:publicationCreator><com:country>BE</com:country><com:nationalIdentifier>Invented</com:nationalIdentifier></com:publicationCreator>
{body}</d2:payload>'''.encode()


class BelgiumAdapter(unittest.TestCase):
    def test_registered_live_but_never_hard_and_polite(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC-BY-4.0')
        self.assertTrue(feed['url'].startswith('https://www.verkeerscentrum.be/'))
        self.assertGreaterEqual(feed['interval'], 300)
        self.assertEqual(selected_feeds(FEEDS, [SRC])[SRC].headers, (('accept-encoding', 'gzip'),))

    def test_lambert72_conversion_matches_reference_within_agency_rounding(self):
        # public reference pair of the Brussels region WFS, rounded to four decimals (about 8 m)
        lon, lat = belgium.lambert72_to_wgs84(151165.5717, 170290.8327)
        err = math.hypot((lon - 4.3853) * 111320 * math.cos(math.radians(lat)), (lat - 50.843) * 110540)
        self.assertLess(err, 8.0)
        lon, lat = belgium.lambert72_to_wgs84(147740.3868, 168261.9645)
        err = math.hypot((lon - 4.3367) * 111320 * math.cos(math.radians(lat)), (lat - 50.8248) * 110540)
        self.assertLess(err, 8.0)

    def test_undirected_closure_is_soft_closure(self):
        [row] = parse(SRC, document(record()), NOW)
        self.assertEqual((row['kind'], row['hard'], row['direction'], row['road']), ('closure', False, 'unknown', ''))
        self.assertIs(row['possible_closure'], True)
        self.assertEqual((row['valid_from'], row['valid_until']), (NOW - 3600, NOW + 7200))
        self.assertEqual(len(row['geometry']), 3)
        for lon, lat in row['geometry']:
            self.assertTrue(4.0 < lon < 4.8 and 50.3 < lat < 51.3)
        self.assertTrue(row['id'].startswith('be-') and 'synthetic' not in row['id'])
        [normal] = normalize_events([row], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])

    def test_closure_with_direction_is_only_a_restriction(self):
        [row] = parse(SRC, document(record(where=lambert(direction='positive'))), NOW)
        self.assertEqual((row['kind'], row['hard']), ('restriction', False))
        self.assertIs(row['possible_closure'], True)

    def test_timed_or_uncertain_closure_is_restriction(self):
        timed = record(rid='t', extra='<com:validPeriod><com:startOfPeriod>x</com:startOfPeriod></com:validPeriod>')
        unsure = record(rid='u', probability='probable')
        rows = {r['id']: r for r in parse(SRC, document(timed, unsure), NOW)}
        self.assertEqual({r['kind'] for r in rows.values()}, {'restriction'})

    def test_lane_closures_and_traffic_lights_are_restrictions_and_works_are_works(self):
        rows = list(parse(SRC, document(
            record('a', action='laneClosures'), record('b', action='narrowLanes'),
            record('c', typ='GeneralNetworkManagement'), record('d', typ='MaintenanceWorks')), NOW))
        kinds = sorted(r['kind'] for r in rows)
        self.assertEqual(kinds, ['restriction', 'restriction', 'restriction', 'works'])
        self.assertFalse(any(r.get('possible_closure') for r in rows))

    def test_queues_and_detours_are_skipped(self):
        rows = list(parse(SRC, document(record('a'), record('q', typ='AbnormalTraffic'),
                                        record('r', typ='ReroutingManagement')), NOW))
        self.assertEqual(len(rows), 1)

    def test_wgs84_point_record(self):
        [row] = parse(SRC, document(record(where=wgs(), action='laneClosures')), NOW)
        self.assertEqual(row['geometry'], [[3.72, 51.05]])

    def test_ended_inactive_and_risk_records_are_dropped(self):
        rows = list(parse(SRC, document(record('a'), record('e', end=NOW - 5), record('i', status='inactive'),
                                        record('r', probability='riskOf')), NOW))
        self.assertEqual(len(rows), 1)

    def test_long_line_is_thinned_and_degenerate_line_becomes_point(self):
        many = ' '.join(f'{150000 + i} {170000 + i}' for i in range(1000))
        [row] = parse(SRC, document(record(where=lambert(many))), NOW)
        self.assertEqual(len(row['geometry']), belgium.MAX_POINTS)
        [point] = parse(SRC, document(record(where=lambert('150000 170000 150000 170000'))), NOW)
        self.assertEqual(len(point['geometry']), 1)

    def test_rejects_stale_empty_and_foreign_coordinates(self):
        with self.assertRaises(ValueError):
            parse(SRC, document(record(), published=NOW - 2000), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(record(where=lambert(srs='EPSG:4326'))), NOW)
        with self.assertRaises(ValueError):   # only records outside the source scope: not a snapshot
            parse(SRC, document(record(where=lambert('999999 999999 999990 999990'))), NOW)

    def test_publication_time(self):
        self.assertEqual(published_at(SRC, document(record(), published=NOW - 60), NOW), NOW - 60)


if __name__ == '__main__':
    unittest.main()
