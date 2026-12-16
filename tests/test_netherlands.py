"""NDW (Netherlands) DATEX II v3 adapter with synthetic, invented fixtures only."""
from datetime import datetime, timezone
import gzip
import unittest

from traffic.feeds import FEEDS, parse, published_at
from traffic import netherlands

NOW = 1797356079
SRC = netherlands.SOURCE


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


LINE_LATFIRST = '52.0001 5.0001 52.0101 5.0201'
LINE_LONFIRST = '5.0001 52.0001 5.0201 52.0101'


def record(rid='synthetic-1', typ='RoadOrCarriagewayOrLaneManagement', action='roadClosed', compliance='mandatory',
           status='definedByValidityTimeSpec', start=NOW - 3600, end=NOW + 7200, lines=(LINE_LATFIRST,),
           point=None, detour=None, extra_validity=''):
    locs = ''.join(f'''<sit:locationContainedInItinerary index="{i}"><sit:location xsi:type="loc:LinearLocation">
        <loc:gmlLineString srsName="EPSG:4326"><loc:posList>{c}</loc:posList></loc:gmlLineString>
        </sit:location></sit:locationContainedInItinerary>''' for i, c in enumerate(lines))
    if point:
        ref = f'''<sit:locationReference xsi:type="loc:PointLocation"><loc:pointByCoordinates><loc:pointCoordinates>
            <loc:latitude>{point[0]}</loc:latitude><loc:longitude>{point[1]}</loc:longitude></loc:pointCoordinates>
            </loc:pointByCoordinates></sit:locationReference>'''
    else:
        ref = f'<sit:locationReference xsi:type="loc:ItineraryByIndexedLocations">{locs}</sit:locationReference>'
    alt = '' if detour is None else f'''<sit:alternativeRoute xsi:type="loc:ItineraryByIndexedLocations">
        <sit:locationContainedInItinerary index="0"><sit:location xsi:type="loc:LinearLocation"><loc:gmlLineString>
        <loc:posList>{detour}</loc:posList></loc:gmlLineString></sit:location></sit:locationContainedInItinerary></sit:alternativeRoute>'''
    management = {'RoadOrCarriagewayOrLaneManagement': f'<sit:roadOrCarriagewayOrLaneManagementType>{action}</sit:roadOrCarriagewayOrLaneManagementType>',
                  'GeneralNetworkManagement': '<sit:generalNetworkManagementType>bridgeSwingInOperation</sit:generalNetworkManagementType>'
                  }.get(typ, '')
    times = (f'<com:overallStartTime>{iso(start)}</com:overallStartTime>' if start else '') + \
            (f'<com:overallEndTime>{iso(end)}</com:overallEndTime>' if end else '')
    return f'''<sit:situationRecord id="{rid}" version="1" xsi:type="sit:{typ}">
      <sit:validity><com:validityStatus>{status}</com:validityStatus><com:validityTimeSpecification>{times}{extra_validity}
      </com:validityTimeSpecification></sit:validity>
      <sit:complianceOption>{compliance}</sit:complianceOption>{alt}{ref}{management}</sit:situationRecord>'''


def document(*records, published=NOW - 30, truncated=False, gz=True):
    body = ''.join(f'<sit:situation id="s{i}">{r}</sit:situation>' for i, r in enumerate(records))
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<mc:messageContainer xmlns:mc="http://datex2.eu/schema/3/messageContainer"
  xmlns:sit="http://datex2.eu/schema/3/situation" xmlns:com="http://datex2.eu/schema/3/common"
  xmlns:loc="http://datex2.eu/schema/3/locationReferencing" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  modelBaseVersion="3"><mc:payload xsi:type="sit:SituationPublication" lang="nl" modelBaseVersion="3">
  <com:publicationTime>{iso(published)}</com:publicationTime>{'<com:publicationTruncated>true</com:publicationTruncated>' if truncated else ''}
  {body}</mc:payload></mc:messageContainer>'''.encode()
    return gzip.compress(xml, mtime=0) if gz else xml


class NetherlandsAdapter(unittest.TestCase):
    def test_registered_live_but_never_hard(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC0-1.0')
        self.assertTrue(feed['url'].startswith('https://opendata.ndw.nu/'))
        # NDW answered 429 after three requests in four minutes; a 429 holds the source until an operator clears it
        self.assertGreaterEqual(feed['interval'], 600)
        self.assertGreaterEqual(feed['ttl'], 2 * feed['interval'])

    def test_gzip_closure_both_axis_orders_same_geometry(self):
        expected = [[5.0001, 52.0001], [5.0201, 52.0101]]
        for line in (LINE_LATFIRST, LINE_LONFIRST):
            [row] = parse(SRC, document(record(lines=(line,))), NOW)
            self.assertEqual(row['geometry'], expected)
            self.assertEqual((row['kind'], row['hard'], row['direction'], row['source']), ('closure', False, 'unknown', SRC))
            self.assertIs(row['possible_closure'], True)
            self.assertEqual((row['valid_from'], row['valid_until']), (NOW - 3600, NOW + 7200))
            self.assertTrue(row['id'].startswith('nl-') and 'synthetic' not in row['id'])
        self.assertEqual(parse(SRC, document(record(), gz=False), NOW), parse(SRC, document(record()), NOW))

    def test_published_at_and_staleness(self):
        self.assertEqual(published_at(SRC, document(record()), NOW), NOW - 30)
        age = FEEDS[SRC]['max_publication_age']
        self.assertEqual(len(parse(SRC, document(record(), published=NOW - age + 1), NOW)), 1)
        with self.assertRaisesRegex(ValueError, 'stale'):
            parse(SRC, document(record(), published=NOW - age), NOW)
        with self.assertRaisesRegex(ValueError, 'stale'):
            parse(SRC, document(record(), published=NOW + 5), NOW)

    def test_detour_geometry_never_used(self):
        [row] = parse(SRC, document(record(point=(52.2, 5.2), detour='60.0 20.0 60.1 20.1')), NOW)
        self.assertEqual(row['geometry'], [[5.2, 52.2]])

    def test_lane_advisory_conditional_and_bridge_stay_soft(self):
        lane, = parse(SRC, document(record(action='laneClosures')), NOW)
        self.assertEqual(lane['kind'], 'restriction'); self.assertNotIn('possible_closure', lane)
        advisory, = parse(SRC, document(record(compliance='advisory')), NOW)
        self.assertEqual(advisory['kind'], 'restriction'); self.assertNotIn('possible_closure', advisory)
        window = f'<com:validPeriod><com:startOfPeriod>{iso(NOW)}</com:startOfPeriod><com:endOfPeriod>{iso(NOW+60)}</com:endOfPeriod></com:validPeriod>'
        conditional, = parse(SRC, document(record(extra_validity=window)), NOW)
        self.assertEqual(conditional['kind'], 'restriction'); self.assertIs(conditional['possible_closure'], True)
        bridge, = parse(SRC, document(record(typ='GeneralNetworkManagement')), NOW)
        self.assertEqual(bridge['kind'], 'restriction'); self.assertFalse(bridge['hard'])

    def test_rerouting_suspended_and_ended_records_are_not_emitted(self):
        rows = parse(SRC, document(record('a', typ='ReroutingManagement'), record('b', status='suspended'),
                                   record('c', end=NOW), record('d')), NOW)
        self.assertEqual(len(rows), 1)

    def test_multi_line_itinerary_has_distinct_ids(self):
        rows = parse(SRC, document(record(lines=(LINE_LATFIRST, '52.1 5.1 52.11 5.11'))), NOW)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r['id'] for r in rows}), 2)

    def test_fail_closed_cases(self):
        cases = {
            'empty publication': document(),
            'truncated': document(record(), truncated=True),
            'doctype': b'<!DOCTYPE x>' + document(record(), gz=False),
            'outside only': document(record(lines=('48.0 2.0 48.1 2.1',))),
            'unknown status': document(record(status='planned')),
            'inverted time': None,
            'trailing gzip garbage': document(record()) + b'x',
            'truncated gzip': document(record())[:-8],
        }
        cases['inverted time'] = document(record(start=NOW + 10, end=NOW + 5))
        for name, body in cases.items():
            with self.subTest(name):
                if name == 'inverted time':
                    # an impossible interval is dropped; alone it leaves an empty but valid set
                    self.assertEqual(parse(SRC, body, NOW), [])
                    continue
                with self.assertRaises(ValueError):
                    parse(SRC, body, NOW)

    def test_rejected_rows_tolerated_only_beside_emitted_rows(self):
        rows = parse(SRC, document(record('x', lines=('48.0 2.0 48.1 2.1',)), record('y')), NOW)
        self.assertEqual(len(rows), 1)

    def test_inflation_bound(self):
        bomb = gzip.compress(b' ' * (netherlands.MAX_XML + 10), mtime=0)
        with self.assertRaisesRegex(ValueError, 'oversized'):
            netherlands.xml_body(bomb)


if __name__ == '__main__':
    unittest.main()
