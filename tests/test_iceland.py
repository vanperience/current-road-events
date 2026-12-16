"""Iceland (IRCA DATEX II 3.1) adapter with synthetic, invented fixtures only."""
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at, instant
from traffic import iceland

SRC = iceland.SOURCE
NOW = instant('2026-12-16T12:00:00Z')


def record(i=1, typ='MaintenanceWorks', start='2026-12-16T08:00:00Z', end='2026-12-20T08:00:00Z',
           action=None, lat='64.5', lon='-21.5', extra='', prob='certain', status='definedByValidityTimeSpec', ident=None):
    end_xml = f'<overallEndTime>{end}</overallEndTime>' if end else ''
    action_xml = f'<q1:roadOrCarriagewayOrLaneManagementType>{action}</q1:roadOrCarriagewayOrLaneManagementType>' if action else ''
    return (f'<q1:situation id="S{i}"><q1:situationRecord xsi:type="q1:{typ}" id="{ident or "R" + str(i)}" version="0">'
            f'<q1:probabilityOfOccurrence>{prob}</q1:probabilityOfOccurrence>'
            f'<q1:validity><validityStatus xmlns="http://datex2.eu/schema/3/common">{status}</validityStatus>'
            f'<validityTimeSpecification xmlns="http://datex2.eu/schema/3/common"><overallStartTime>{start}</overallStartTime>{end_xml}'
            f'</validityTimeSpecification>{extra}</q1:validity>'
            '<q1:generalPublicComment><q1:comment><values xmlns="http://datex2.eu/schema/3/common"><value lang="en">Invented text</value></values></q1:comment></q1:generalPublicComment>'
            '<q1:locationReference xmlns:q2="http://datex2.eu/schema/3/locationReferencing" xsi:type="q2:PointLocation">'
            f'<q2:pointByCoordinates><q2:pointCoordinates><q2:latitude>{lat}</q2:latitude><q2:longitude>{lon}</q2:longitude></q2:pointCoordinates></q2:pointByCoordinates>'
            f'</q1:locationReference>{action_xml}</q1:situationRecord></q1:situation>')


def document(*records, stamp='2026-12-16T11:59:30.1234567Z', extra=''):
    return ('<messageContainer xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" modelBaseVersion="3">'
            '<payload xmlns:q1="http://datex2.eu/schema/3/situation" xsi:type="q1:SituationPublication" '
            'modelBaseVersion="3" xmlns="http://datex2.eu/schema/3/messageContainer">'
            f'<publicationTime xmlns="http://datex2.eu/schema/3/common">{stamp}</publicationTime>{extra}'
            + ''.join(records) + '</payload></messageContainer>').encode()


class IcelandAdapter(unittest.TestCase):
    def test_registered_live_never_hard(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC-BY-4.0')
        self.assertTrue(feed['url'].startswith('https://datex.vegagerdin.is/'))
        self.assertLessEqual(feed['interval'], feed['ttl'])

    def test_kinds(self):
        rows = list(parse(SRC, document(
            record(1), record(2, 'GeneralObstruction'), record(3, 'Accident'),
            record(4, 'RoadOrCarriagewayOrLaneManagement', action='roadClosed'),
            record(5, 'RoadOrCarriagewayOrLaneManagement', action='laneClosures'),
            record(6, 'NonWeatherRelatedRoadConditions')), NOW))
        by = sorted((r['kind'], bool(r.get('possible_closure'))) for r in rows)
        self.assertEqual(by, [('closure', True), ('incident', False), ('restriction', False),
                              ('restriction', False), ('works', False)])
        for r in rows:
            self.assertFalse(r['hard'])
            self.assertEqual((r['road'], r['direction']), ('', 'unknown'))
            self.assertEqual(len(r['geometry']), 1)
            self.assertTrue(r['id'].startswith('is-'))
        [row] = [r for r in rows if r.get('possible_closure')]
        [normal] = normalize_events([row], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])

    def test_timed_or_uncertain_closure_stays_a_restriction(self):
        timed = '<validPeriod xmlns="http://datex2.eu/schema/3/common"/>'
        rows = list(parse(SRC, document(
            record(1, 'RoadOrCarriagewayOrLaneManagement', action='roadClosed', extra=timed),
            record(2, 'RoadOrCarriagewayOrLaneManagement', action='roadClosed', prob='probable')), NOW))
        self.assertEqual({r['kind'] for r in rows}, {'restriction'})
        self.assertTrue(all(r['possible_closure'] for r in rows))

    def test_ended_inactive_risk_and_bad_interval(self):
        rows = list(parse(SRC, document(
            record(1, end='2026-12-15T00:00:00Z', start='2026-12-14T00:00:00Z'),
            record(2, status='inactive'), record(3, prob='riskOf'),
            record(4, end=None), record(5)), NOW))
        self.assertEqual(len(rows), 2)
        self.assertEqual(list(parse(SRC, document(record(1, start='2026-12-18T00:00:00Z', end='2026-12-17T00:00:00Z'),
                                                  record(2)), NOW)).__len__(), 1)

    def test_rejects_stale_empty_truncated_and_outside(self):
        with self.assertRaises(ValueError):
            list(parse(SRC, document(record(1), stamp='2026-12-16T10:00:00Z'), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(record(1), extra='<publicationTruncated xmlns="http://datex2.eu/schema/3/common">true</publicationTruncated>'), NOW))
        with self.assertRaises(ValueError):
            list(parse(SRC, document(record(1, lat='10.0', lon='10.0')), NOW))

    def test_one_bad_row_does_not_hide_good_rows(self):
        rows = list(parse(SRC, document(record(1), record(2, 'SomethingNew')), NOW))
        self.assertEqual(len(rows), 1)

    def test_publication_time(self):
        self.assertEqual(published_at(SRC, document(record(1)), NOW), instant('2026-12-16T11:59:30Z'))

    def test_entities_are_refused(self):
        evil = b'<!DOCTYPE x [<!ENTITY a "b">]>' + document(record(1))
        with self.assertRaises(ValueError):
            list(parse(SRC, evil, NOW))


if __name__ == '__main__':
    unittest.main()
