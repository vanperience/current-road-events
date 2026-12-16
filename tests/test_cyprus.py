"""Cyprus CyNAP DATEX II v3 adapter with synthetic, invented fixtures only."""
from datetime import datetime, timedelta, timezone
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at
from traffic import cyprus

NOW = 1797356079
SRC = cyprus.SOURCE
NICOSIA = timezone(timedelta(hours=2))


def iso(t, offset=True):
    d = datetime.fromtimestamp(t, NICOSIA)
    return d.isoformat(timespec='milliseconds') if offset else d.replace(tzinfo=None).isoformat(timespec='seconds')


def where(lat=35.00, lon=33.00):
    return (f'<q1:locationReference xsi:type="q2:PointLocation"><q2:pointByCoordinates><q2:pointCoordinates>'
            f'<q2:latitude>{lat}</q2:latitude><q2:longitude>{lon}</q2:longitude></q2:pointCoordinates>'
            f'</q2:pointByCoordinates></q1:locationReference>')


def record(rid='EVT:synthetic-1', typ='RoadOrCarriagewayOrLaneManagement', action='roadClosed', status='definedByValidityTimeSpec',
           start=NOW - 3600, end=NOW + 7200, loc=None, period=True, period_end=None):
    loc = where() if loc is None else loc
    times = f'<overallStartTime>{iso(start, False)}</overallStartTime>' + (f'<overallEndTime>{iso(end, False)}</overallEndTime>' if end else '')
    if period:
        times += (f'<validPeriod><startOfPeriod>{iso(start, False)}</startOfPeriod>'
                  f'<endOfPeriod>{iso(period_end or end, False)}</endOfPeriod></validPeriod>')
    detail = (f'<q1:roadOrCarriagewayOrLaneManagementType>{action}</q1:roadOrCarriagewayOrLaneManagementType>'
              if typ == 'RoadOrCarriagewayOrLaneManagement' else '')
    return f'''<q1:situationRecord xsi:type="q1:{typ}" id="{rid}" version="3">
      <q1:situationRecordCreationTime>{iso(start, False)}</q1:situationRecordCreationTime>
      <q1:validity><validityStatus>{status}</validityStatus><validityTimeSpecification>{times}</validityTimeSpecification></q1:validity>
      {loc}<q1:description>Invented free text</q1:description>{detail}</q1:situationRecord>'''


def document(*records, published=NOW - 5):
    body = ''.join(f'<q1:situation><q1:headerInformation><informationStatus>real</informationStatus></q1:headerInformation>{r}</q1:situation>'
                   for r in records)
    return f'''<payload xmlns="http://datex2.eu/schema/3/d2Payload" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
 xmlns:q1="http://datex2.eu/schema/3/situation" xmlns:q2="http://datex2.eu/schema/3/locationReferencing"
 xsi:type="q1:SituationPublication" lang="en-US" modelBaseVersion="1.0">
<publicationTime xmlns="http://datex2.eu/schema/3/common">{iso(published)}</publicationTime>
<publicationCreator xmlns="http://datex2.eu/schema/3/common"><country>CY</country><nationalIdentifier>CY</nationalIdentifier></publicationCreator>
{body}</payload>'''.encode()


class CyprusAdapter(unittest.TestCase):
    def test_registered_live_but_never_hard_and_polite(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC-BY-4.0')
        self.assertTrue(feed['url'].startswith('https://www.traffic4cyprus.org.cy/'))
        self.assertGreaterEqual(feed['interval'], 600)

    def test_closure_is_soft_point_with_local_time_converted(self):
        [row] = parse(SRC, document(record()), NOW)
        self.assertEqual((row['kind'], row['hard'], row['direction'], row['road']), ('closure', False, 'unknown', ''))
        self.assertEqual(row['geometry'], [[33.0, 35.0]])
        self.assertIs(row['possible_closure'], True)
        self.assertEqual((row['valid_from'], row['valid_until']), (NOW - 3600, NOW + 7200))
        self.assertTrue(row['id'].startswith('cy-') and 'synthetic' not in row['id'])
        [normal] = normalize_events([row], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])

    def test_split_validity_window_is_only_a_restriction(self):
        [row] = parse(SRC, document(record(period_end=NOW + 3600)), NOW)
        self.assertEqual(row['kind'], 'restriction')
        self.assertIs(row['possible_closure'], True)

    def test_lane_closure_works_and_generic_note(self):
        rows = list(parse(SRC, document(record('a', action='laneClosures'), record('b', typ='MaintenanceWorks'),
                                        record('c', typ='ConstructionWorks'), record('d', typ='GenericSituationRecord')), NOW))
        self.assertEqual(sorted(r['kind'] for r in rows), ['restriction', 'works', 'works'])
        self.assertFalse(any(r.get('possible_closure') for r in rows))

    def test_open_end_ended_and_inactive(self):
        rows = {r['id']: r for r in parse(SRC, document(record('a', end=None, period=False), record('b', end=NOW - 5),
                                                         record('c', status='inactive')), NOW)}
        self.assertEqual(len(rows), 1)
        self.assertEqual(next(iter(rows.values()))['valid_until'], 0)

    def test_dst_gap_time_is_not_a_known_time(self):
        class F:  # only the fields local_instant uses
            @staticmethod
            def instant(value):
                return 0
        self.assertEqual(cyprus.local_instant(F, '2027-03-28T03:30:00'), 0)       # skipped hour in Nicosia
        self.assertGreater(cyprus.local_instant(F, '2027-03-28T04:30:00'), 0)

    def test_rejects_stale_empty_and_foreign_coordinates(self):
        with self.assertRaises(ValueError):
            parse(SRC, document(record(), published=NOW - 2000), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(record(loc=where(40.0, 20.0))), NOW)

    def test_publication_time(self):
        self.assertEqual(published_at(SRC, document(record(), published=NOW - 60), NOW), NOW - 60)


if __name__ == '__main__':
    unittest.main()
