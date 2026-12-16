"""DGT (Spain) DATEX II v3.7 adapter with synthetic, invented fixtures only."""
from datetime import datetime, timedelta, timezone
import unittest

from traffic.core import selected_feeds, normalize_events
from traffic.feeds import FEEDS, parse, published_at
from traffic import spain

NOW = 1797356079
SRC = spain.SOURCE
MADRID = timezone(timedelta(hours=1))
A = (40.10000, -3.70000)          # lat, lon; invented
B_NEAR = (40.11000, -3.69000)     # about 1.4 km from A
B_FAR = (40.40000, -3.70000)      # about 33 km from A
CANARY = (28.30000, -16.50000)


def iso(t):
    return datetime.fromtimestamp(t, MADRID).isoformat(timespec='milliseconds')


def node(p, name='point'):
    return f'''<loc:{name} xsi:type="loc:TpegNonJunctionPoint"><loc:pointCoordinates>
      <loc:latitude>{p[0]}</loc:latitude><loc:longitude>{p[1]}</loc:longitude></loc:pointCoordinates>
      <loc:_tpegNonJunctionPointExtension><loc:extendedTpegNonJunctionPoint>
      <loc:autonomousCommunity>Invented Region</loc:autonomousCommunity><loc:kilometerPoint>12.3</loc:kilometerPoint>
      <loc:municipality>Invented Town</loc:municipality><loc:province>Invented</loc:province>
      </loc:extendedTpegNonJunctionPoint></loc:_tpegNonJunctionPointExtension></loc:{name}>'''


def supplement(road, carriageway, lane):
    lanes = f'<loc:lane><loc:laneUsage>{lane}</loc:laneUsage></loc:lane>' if lane else ''
    way = f'<loc:carriageway><loc:carriageway>{carriageway}</loc:carriageway>{lanes}</loc:carriageway>' if carriageway else ''
    return f'''<loc:supplementaryPositionalDescription>{way}
      <loc:roadInformation><loc:roadName>{road}</loc:roadName></loc:roadInformation></loc:supplementaryPositionalDescription>'''


def linear(a, b, road='N-999 CARRETERA INVENTADA', carriageway='unspecifiedCarriageway',
           lane='allLanesCompleteCarriageway', side='positive'):
    return f'''<sit:locationReference xsi:type="loc:SingleRoadLinearLocation">{supplement(road, carriageway, lane)}
      <loc:tpegLinearLocation><loc:tpegDirection>northBound</loc:tpegDirection>
      <loc:tpegLinearLocationType>segment</loc:tpegLinearLocationType>{node(b, 'to')}{node(a, 'from')}
      <loc:_tpegLinearLocationExtension><loc:extendedTpegLinearLocation><loc:tpegDirectionRoad>{side}</loc:tpegDirectionRoad>
      </loc:extendedTpegLinearLocation></loc:_tpegLinearLocationExtension></loc:tpegLinearLocation></sit:locationReference>'''


def single(p, road='A-99 AUTOVIA INVENTADA', carriageway='unspecifiedCarriageway',
           lane='allLanesCompleteCarriageway', side='both'):
    return f'''<sit:locationReference xsi:type="loc:PointLocation">{supplement(road, carriageway, lane)}
      <loc:tpegPointLocation xsi:type="loc:TpegSimplePoint"><loc:tpegDirection>unknown</loc:tpegDirection>
      <loc:tpegSimplePointLocationType>nonLinkedPoint</loc:tpegSimplePointLocationType>{node(p)}
      <loc:_tpegSimplePointExtension><loc:extendedTpegSimplePoint><loc:tpegDirectionRoad>{side}</loc:tpegDirectionRoad>
      </loc:extendedTpegSimplePoint></loc:_tpegSimplePointExtension></loc:tpegPointLocation></sit:locationReference>'''


def record(rid='synthetic-1', typ='RoadOrCarriagewayOrLaneManagement', action='roadClosed', compliance='mandatory',
           status='active', start=NOW - 3600, end=NOW + 7200, where=None, probability='certain',
           cause='roadMaintenance', vehicles='<sit:vehicleType>anyVehicle</sit:vehicleType>', extra='',
           extension=''):
    where = single(A) if where is None else where
    times = (f'<com:overallStartTime>{iso(start)}</com:overallStartTime>' if start else '') + \
            (f'<com:overallEndTime>{iso(end)}</com:overallEndTime>' if end else '')
    detail = ''
    if typ == 'RoadOrCarriagewayOrLaneManagement':
        fv = f'<sit:forVehiclesWithCharacteristicsOf>{vehicles}</sit:forVehiclesWithCharacteristicsOf>' if vehicles else ''
        detail = (f'<sit:complianceOption>{compliance}</sit:complianceOption>{fv}'
                  f'<sit:roadOrCarriagewayOrLaneManagementType>{action}</sit:roadOrCarriagewayOrLaneManagementType>{extension}')
    elif typ == 'GenericSituationRecord':
        detail = '<sit:genericSituationRecordName>incident</sit:genericSituationRecordName>'
    return f'''<sit:situationRecord xsi:type="sit:{typ}" id="{rid}" version="1">
      <sit:situationRecordCreationTime>{iso(start or NOW)}</sit:situationRecordCreationTime>
      <sit:situationRecordVersionTime>{iso(start or NOW)}</sit:situationRecordVersionTime>
      <sit:probabilityOfOccurrence>{probability}</sit:probabilityOfOccurrence>
      <sit:source><com:sourceIdentification>Invented</com:sourceIdentification></sit:source>
      <sit:validity><com:validityStatus>{status}</com:validityStatus><com:validityTimeSpecification>{times}
      </com:validityTimeSpecification></sit:validity>
      <sit:cause><sit:causeType>{cause}</sit:causeType></sit:cause>{where}{extra}{detail}</sit:situationRecord>'''


def document(*records, published=NOW - 60, root='http://levelC/schema/3/d2Payload', typ='sit:SituationPublication'):
    body = ''.join(f'<sit:situation id="s{i}"><sit:headerInformation><com:informationStatus>real</com:informationStatus>'
                   f'</sit:headerInformation>{r}</sit:situation>' for i, r in enumerate(records))
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<d2:payload xmlns:d2="{root}" xmlns:sit="http://levelC/schema/3/situation" xmlns:loc="http://levelC/schema/3/locationReferencing"
 xmlns:com="http://levelC/schema/3/common" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
 xsi:type="{typ}" lang="es" modelBaseVersion="3">
<com:feedDescription><com:values><com:value lang="es">Invented feed</com:value></com:values></com:feedDescription>
<com:publicationTime>{iso(published)}</com:publicationTime>
<com:publicationCreator><com:country>es</com:country><com:nationalIdentifier>Invented</com:nationalIdentifier></com:publicationCreator>
{body}</d2:payload>'''.encode()


class SpainAdapter(unittest.TestCase):
    def test_registered_live_but_never_hard_and_polite(self):
        feed = FEEDS[SRC]
        self.assertTrue(feed['enabled'])
        self.assertFalse(feed['approved'])
        self.assertEqual(feed['license'], 'CC-BY')
        self.assertTrue(feed['url'].startswith('https://nap.dgt.es/'))
        self.assertGreaterEqual(feed['interval'], 600)
        self.assertEqual(selected_feeds(FEEDS, [SRC])[SRC].headers, (('accept-encoding', 'gzip'),))

    def test_point_closure_soft_with_road_code_only(self):
        [row] = parse(SRC, document(record()), NOW)
        self.assertEqual((row['kind'], row['hard'], row['direction'], row['road']), ('closure', False, 'both', 'A-99'))
        self.assertEqual(row['geometry'], [[-3.7, 40.1]])
        self.assertIs(row['possible_closure'], True)
        self.assertEqual((row['valid_from'], row['valid_until']), (NOW - 3600, NOW + 7200))
        self.assertTrue(row['id'].startswith('es-') and 'synthetic' not in row['id'])
        [normal] = normalize_events([row], selected_feeds(FEEDS, [SRC])[SRC])
        self.assertFalse(normal['hard'])
        for private in ('Invented', 'INVENTADA', 'AUTOVIA', '12.3'):
            self.assertNotIn(private, repr(normal))

    def test_canary_islands_inside_scope(self):
        [row] = parse(SRC, document(record(where=single(CANARY))), NOW)
        self.assertEqual(row['geometry'], [[-16.5, 28.3]])

    def test_published_at_and_staleness(self):
        self.assertEqual(published_at(SRC, document(record()), NOW), NOW - 60)
        age = FEEDS[SRC]['max_publication_age']
        self.assertEqual(len(parse(SRC, document(record(), published=NOW - age + 1), NOW)), 1)
        for bad in (dict(published=NOW - age), dict(published=NOW + 5)):
            with self.assertRaisesRegex(ValueError, 'stale'):
                parse(SRC, document(record(), **bad), NOW)
        with self.assertRaisesRegex(ValueError, 'namespace'):
            parse(SRC, document(record(), root='http://datex2.eu/schema/3/d2Payload'), NOW)
        with self.assertRaisesRegex(ValueError, 'SituationPublication'):
            parse(SRC, document(record(), typ='sit:ElaboratedDataPublication'), NOW)

    def test_short_section_is_chord_long_section_two_markers(self):
        [row] = parse(SRC, document(record(where=linear(A, B_NEAR))), NOW)
        self.assertEqual(row['geometry'], [[-3.7, 40.1], [-3.69, 40.11]])
        self.assertEqual((row['direction'], row['road']), ('unknown', 'N-999'))
        rows = parse(SRC, document(record(where=linear(A, B_FAR))), NOW)
        self.assertEqual(sorted(r['geometry'] for r in rows), [[[-3.7, 40.1]], [[-3.7, 40.4]]])
        self.assertEqual(len({r['id'] for r in rows}), 2)

    def test_kinds(self):
        rows = {r['id']: r for r in parse(SRC, document(
            record('lanes', action='laneClosures'),
            record('other', action='laneClosures', cause='vehicleObstruction'),
            record('carriage', action='carriagewayClosures'),
            record('maint', typ='MaintenanceWorks'),
            record('stuck', typ='GenericSituationRecord', cause='vehicleObstruction'),
            record('accident', typ='GeneralObstruction', cause='accident')), NOW)}
        self.assertEqual(sorted(r['kind'] for r in rows.values()),
                         ['closure', 'incident', 'incident', 'restriction', 'works', 'works'])

    def test_conditional_or_partial_closures_stay_restrictions(self):
        variants = [record('advisory', compliance='advisory', cause='accident'),
                    record('probable', probability='probable', cause='accident'),
                    record('wide', cause='accident', vehicles='<sit:vehicleType>anyVehicle</sit:vehicleType>'
                           '<sit:vehicleCharacteristicsExtension/><sit:comparisonOperator>greaterThan</sit:comparisonOperator>'
                           '<sit:vehicleWidth>2.5</sit:vehicleWidth>'),
                    record('lorry', cause='accident', vehicles='<sit:vehicleType>lorry</sit:vehicleType>'),
                    record('ramp', cause='accident', where=single(A, carriageway='exitSlipRoad')),
                    record('lane', cause='accident', where=single(A, lane='rightLane')),
                    record('night', cause='accident', extra='<sit:validPeriod/>')]
        rows = parse(SRC, document(*variants), NOW)
        self.assertEqual([r['kind'] for r in rows], ['restriction'] * len(variants))
        self.assertFalse(any(r['hard'] for r in rows))

    def test_nested_extension_does_not_count_as_second_value(self):
        ext = ('<sit:_roadOrCarriagewayOrLaneManagementExtension><sit:roadOrCarriagewayOrLaneManagementType>'
               'other</sit:roadOrCarriagewayOrLaneManagementType></sit:_roadOrCarriagewayOrLaneManagementExtension>')
        [row] = parse(SRC, document(record(extension=ext)), NOW)
        self.assertEqual(row['kind'], 'closure')

    def test_skipped_suspended_risk_and_ended_not_emitted(self):
        rows = parse(SRC, document(
            record('keep'), record('queue', typ='AbnormalTraffic'), record('fog', typ='PoorEnvironmentConditions'),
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
            parse(SRC, document(record(typ='GenericSituationRecord', cause='unknownCause')), NOW)
        with self.assertRaisesRegex(ValueError, 'only rejected'):
            parse(SRC, document(record(where=single((60.0, 20.0)))), NOW)
        with self.assertRaises(ValueError):
            parse(SRC, b'<!DOCTYPE x [<!ENTITY a "b">]>' + document(record()), NOW)
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            parse(SRC, document(record(extra='<sit:complianceOption>advisory</sit:complianceOption>')), NOW)

    def test_rejected_rows_tolerated_beside_emitted_rows(self):
        rows = parse(SRC, document(record('ok'), record('outside', where=single((60.0, 20.0))),
                                   record('future', typ='UnknownFutureType')), NOW)
        self.assertEqual(len(rows), 1)

    def test_only_contract_fields_leave_the_adapter(self):
        [row] = parse(SRC, document(record(typ='GenericSituationRecord', cause='accident')), NOW)
        self.assertEqual(set(row), {'id', 'source', 'kind', 'direction', 'geometry', 'valid_from', 'valid_until',
                                    'hard', 'road', 'title'})


if __name__ == '__main__':
    unittest.main()
