"""DIR / Bison Futé (France) DATEX II 2.2 adapter with synthetic, invented fixtures only."""
from datetime import datetime, timedelta, timezone
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at
from traffic import france

NOW = 1797356079
SRC = france.SOURCE
PARIS = timezone(timedelta(hours=1))
A = (45.10000, 4.80000)          # lat, lon; invented
B_NEAR = (45.11000, 4.81000)     # about 1.4 km from A
B_FAR = (45.40000, 4.80000)      # about 33 km from A


def iso(t):
    return datetime.fromtimestamp(t, PARIS).isoformat(timespec='milliseconds')


def coords(p):
    return f'<pointCoordinates><latitude>{p[0]}</latitude><longitude>{p[1]}</longitude></pointCoordinates>'


def linear(a, b, direction='northBound'):
    return f'''<groupOfLocations xsi:type="Linear"><tpegLinearLocation><tpegDirection>{direction}</tpegDirection>
      <tpegLinearLocationType>segment</tpegLinearLocationType>
      <to xsi:type="TpegNonJunctionPoint">{coords(b)}</to><from xsi:type="TpegNonJunctionPoint">{coords(a)}</from>
      </tpegLinearLocation><linearWithinLinearElement><linearElement><roadNumber>N9999</roadNumber></linearElement>
      </linearWithinLinearElement></groupOfLocations>'''


def single(p, direction='bothWays'):
    return f'''<groupOfLocations xsi:type="Point"><tpegPointLocation xsi:type="TpegSimplePoint">
      <tpegDirection>{direction}</tpegDirection><point xsi:type="TpegNonJunctionPoint">{coords(p)}</point>
      </tpegPointLocation><pointAlongLinearElement><linearElement><roadNumber>N9999</roadNumber></linearElement>
      </pointAlongLinearElement></groupOfLocations>'''


def record(rid='synthetic-1', typ='RoadOrCarriagewayOrLaneManagement', action='roadClosed', compliance='mandatory',
           status='definedByValidityTimeSpec', start=NOW - 3600, end=NOW + 7200, where=None, probability='certain',
           extra='', extra_validity=''):
    where = single(A) if where is None else where
    times = (f'<overallStartTime>{iso(start)}</overallStartTime>' if start else '') + \
            (f'<overallEndTime>{iso(end)}</overallEndTime>' if end else '')
    detail = {'RoadOrCarriagewayOrLaneManagement':
              f'<complianceOption>{compliance}</complianceOption>'
              f'<roadOrCarriagewayOrLaneManagementType>{action}</roadOrCarriagewayOrLaneManagementType>',
              'MaintenanceWorks': '<roadMaintenanceType>roadworks</roadMaintenanceType>',
              'Accident': '<accidentType>accident</accidentType>'}.get(typ, '')
    return f'''<situationRecord xsi:type="{typ}" id="{rid}" version="1">
      <probabilityOfOccurrence>{probability}</probabilityOfOccurrence>
      <generalPublicComment><comment><values><value lang="fr">invented free text</value></values></comment>
      <commentType>description</commentType></generalPublicComment>
      <validity><validityStatus>{status}</validityStatus><validityTimeSpecification>{times}{extra_validity}
      </validityTimeSpecification></validity>{where}{extra}{detail}</situationRecord>'''


def document(*records, published=NOW - 600, method='snapshot'):
    body = ''.join(f'<situation id="s{i}">{r}</situation>' for i, r in enumerate(records))
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body>
<d2LogicalModel xmlns="http://datex2.eu/schema/2/2_0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" modelBaseVersion="2">
<exchange><supplierIdentification><country>fr</country><nationalIdentifier>Synthetic</nationalIdentifier></supplierIdentification>
<subscription><updateMethod>{method}</updateMethod></subscription></exchange>
<payloadPublication xsi:type="SituationPublication" lang="fr"><publicationTime>{iso(published)}</publicationTime>
{body}</payloadPublication></d2LogicalModel></soap:Body></soap:Envelope>'''.encode()


class FranceAdapter(unittest.TestCase):
    def test_registered_live_but_never_hard_and_polite(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'Licence-Ouverte-2.0')
        self.assertTrue(feed['url'].startswith('https://tipi.bison-fute.gouv.fr/'))
        self.assertGreaterEqual(feed['interval'], 600)
        self.assertEqual(selected_feeds(FEEDS, [SRC])[SRC].headers, (('accept-encoding', 'gzip'),))

    def test_point_closure_soft_with_road_and_direction(self):
        [row] = parse(SRC, document(record()), NOW)
        self.assertEqual((row['kind'], row['hard'], row['direction'], row['road']), ('closure', False, 'both', 'N9999'))
        self.assertEqual(row['geometry'], [[4.8, 45.1]])
        self.assertIs(row['possible_closure'], True)
        self.assertEqual((row['valid_from'], row['valid_until']), (NOW - 3600, NOW + 7200))
        self.assertTrue(row['id'].startswith('fr-') and 'synthetic' not in row['id'])
        [normal] = normalize_events([row], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])
        self.assertNotIn('invented', repr(normal))

    def test_published_at_snapshot_and_staleness(self):
        self.assertEqual(published_at(SRC, document(record()), NOW), NOW - 600)
        age = FEEDS[SRC]['max_publication_age']
        self.assertEqual(len(parse(SRC, document(record(), published=NOW - age + 1), NOW)), 1)
        for bad in (dict(published=NOW - age), dict(published=NOW + 5)):
            with self.assertRaisesRegex(ValueError, 'stale'):
                parse(SRC, document(record(), **bad), NOW)
        with self.assertRaisesRegex(ValueError, 'snapshot'):
            parse(SRC, document(record(), method='allElementUpdate'), NOW)

    def test_short_section_is_chord_long_section_two_markers(self):
        [row] = parse(SRC, document(record(where=linear(A, B_NEAR))), NOW)
        self.assertEqual(row['geometry'], [[4.8, 45.1], [4.81, 45.11]])
        self.assertEqual(row['direction'], 'unknown')
        rows = parse(SRC, document(record(where=linear(A, B_FAR))), NOW)
        self.assertEqual(sorted(r['geometry'] for r in rows), [[[4.8, 45.1]], [[4.8, 45.4]]])
        self.assertEqual(len({r['id'] for r in rows}), 2)
        [same] = parse(SRC, document(record(where=linear(A, A))), NOW)
        self.assertEqual(same['geometry'], [[4.8, 45.1]])

    def test_kinds(self):
        rows = {r['id']: r for r in parse(SRC, document(
            record('w', typ='MaintenanceWorks'), record('i', typ='Accident'),
            record('lane', action='laneClosures'), record('winter', action='closedPermanentlyForTheWinter')), NOW)}
        self.assertEqual(sorted(r['kind'] for r in rows.values()), ['closure', 'incident', 'restriction', 'works'])
        self.assertEqual(sum(r.get('possible_closure', False) for r in rows.values()), 1)

    def test_conditional_or_uncertain_closures_stay_restrictions(self):
        variants = [record('advisory', compliance='advisory'),
                    record('probable', probability='probable'),
                    record('period', extra_validity='<validPeriod><recurringTimePeriodOfDay/></validPeriod>'),
                    record('lorries', extra='<forVehiclesWithCharacteristicsOf><vehicleType>lorry</vehicleType>'
                                            '</forVehiclesWithCharacteristicsOf>')]
        rows = parse(SRC, document(*variants), NOW)
        self.assertEqual([r['kind'] for r in rows], ['restriction'] * 4)
        self.assertFalse(any(r['hard'] for r in rows))

    def test_skipped_suspended_risk_and_ended_not_emitted(self):
        rows = parse(SRC, document(
            record('keep'), record('queue', typ='AbnormalTraffic'), record('detour', typ='ReroutingManagement'),
            record('speed', typ='SpeedManagement'), record('sus', status='suspended'),
            record('risk', probability='riskOf'), record('ended', start=NOW - 7200, end=NOW - 1),
            record('inverted', start=NOW + 50, end=NOW + 10)), NOW)
        self.assertEqual(len(rows), 1)

    def test_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'empty'):
            parse(SRC, document(), NOW)
        with self.assertRaisesRegex(ValueError, 'validity status'):
            parse(SRC, document(record(status='planned')), NOW)
        with self.assertRaisesRegex(ValueError, 'only rejected'):
            parse(SRC, document(record(typ='UnknownFutureType')), NOW)
        with self.assertRaisesRegex(ValueError, 'only rejected'):
            parse(SRC, document(record(where=single((60.0, 20.0)))), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, b'<!DOCTYPE x [<!ENTITY a "b">]>' + document(record()), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, document(record()).replace(b'soap-envelope', b'soap-envelopX'), NOW)

    def test_rejected_rows_tolerated_beside_emitted_rows(self):
        rows = parse(SRC, document(record('ok'), record('outside', where=single((60.0, 20.0))),
                                   record('future', typ='UnknownFutureType')), NOW)
        self.assertEqual(len(rows), 1)

    def test_free_text_and_people_never_leave_the_adapter(self):
        extra = '<groupOfPeopleInvolved><injuryStatus>injured</injuryStatus></groupOfPeopleInvolved>'
        [row] = parse(SRC, document(record(typ='Accident', extra=extra)), NOW)
        self.assertEqual(set(row) - {'possible_closure'},
                         {'id', 'source', 'kind', 'direction', 'geometry', 'valid_from', 'valid_until', 'hard', 'road', 'title'})
        self.assertNotIn('injur', repr(row))
        self.assertNotIn('invented', repr(row))


if __name__ == '__main__':
    unittest.main()
