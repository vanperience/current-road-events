"""Provider adapter fixtures, without network access."""

import copy
import json
import unittest

from traffic.feeds import FEEDS, berlin_road, berlin_time, parse, published_at, ramersdorf_probe, strict_json

NOW = 1797356079
VIZ_MODIFIED = 1797354327


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode()


def viz_record():
    return {
        'type': 'Feature',
        'properties': {
            'id': 'synthetic-viz-line', 'severity': 'Vollsperrung', 'direction': 'Beidseitig',
            'street': 'Beispielstraße (Mitte)',
            'section': 'in beiden Richtungen zwischen Beispielweg und Musterweg',
            'total_lanes': 2, 'closed_lanes': 2, 'subtype': 'Sperrung', 'objectState': 'modified',
            'content': 'Leitungsarbeiten, Vollsperrung für den Kfz-Verkehr',
            'tstore': '2026-12-15T17:00:00Z',
            'validity': {'from': '2025-11-04T07:00', 'to': '2026-12-18T17:00'},
        },
        'geometry': {'type': 'GeometryCollection', 'geometries': [{
            'type': 'LineString', 'coordinates': [
                [13.4000, 52.5000], [13.4001, 52.5001], [13.4002, 52.5002],
                [13.4003, 52.5003], [13.4004, 52.5004], [13.4005, 52.5005], [13.4006, 52.5006],
            ],
        }]},
    }


def geo(*features, counted=False):
    payload = {'type': 'FeatureCollection', 'features': list(features)}
    if counted:
        payload.update(numberMatched=len(features), numberReturned=len(features), totalFeatures=len(features),
                       timeStamp='2026-12-15T17:34:38Z',
                       crs={'properties': {'name': 'urn:ogc:def:crs:EPSG::4326'}})
    return payload


def lyon_record(key=43):
    p = {'gid': key, 'typeperturbation': 'Circulation interdite', 'debutchantier': '2026-12-14Z',
         'finchantier': '2026-12-17Z'}
    ring = [[4.83, 45.75], [4.84, 45.75], [4.84, 45.76], [4.83, 45.75]]
    return {'type': 'Feature', 'properties': p, 'geometry': {'type': 'MultiPolygon', 'coordinates': [[ring]]}}


def nrw_xml(coordinates, *, action='roadClosed', validity_extension='', published='2026-12-15T18:30:15+01:00'):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
        <d2LogicalModel xmlns="http://datex2.eu/schema/2/2_0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
          <payloadPublication xsi:type="SituationPublication"><publicationTime>{published}</publicationTime>
            <situation id="nrw"><situationRecord id="nrw1" xsi:type="RoadOrCarriagewayOrLaneManagement">
              <validity><validityStatus>definedByValidityTimeSpec</validityStatus><validityTimeSpecification>
                <overallStartTime>2026-12-15T16:30:00Z</overallStartTime>
                <overallEndTime>2026-12-15T20:30:00Z</overallEndTime>{validity_extension}
              </validityTimeSpecification></validity>
              <groupOfLocations xsi:type="Linear"><linearExtension><linearExtended><gmlLineString>
                <srsName>WGS84 EPSG 4326</srsName><posList>{coordinates}</posList>
                <roadInformation><roadNumber>A 562</roadNumber></roadInformation>
              </gmlLineString></linearExtended></linearExtension></groupOfLocations>
              <roadOrCarriagewayOrLaneManagementType>{action}</roadOrCarriagewayOrLaneManagementType>
            </situationRecord></situation>
          </payloadPublication></d2LogicalModel>'''.encode()


def cita_xml(coords='49.6 6.1 49.61 6.11'):
    return f'''<payload xmlns="http://datex2.eu/schema/3/d2Payload"
              xmlns:sit="http://datex2.eu/schema/3/situation" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
              xsi:type="sit:SituationPublication">
        <publicationTime>2026-12-15T17:30:01Z</publicationTime>
        <sit:situation id="1"><sit:situationRecord id="a" xsi:type="sit:RoadOrCarriagewayOrLaneManagement">
          <validityStatus>active</validityStatus><gmlLineString srsName="urn:ogc:def:crs:EPSG::4326" srsDimension="2">
          <posList>{coords}</posList></gmlLineString></sit:situationRecord></sit:situation></payload>'''.encode()


class ProviderAdapters(unittest.TestCase):
    def verify_berlin(self, record, modified=VIZ_MODIFIED, now=NOW):
        [row] = parse('de-be-berlin', encoded(geo(record)), now, representation_at=modified)
        return row

    def test_exact_berlin_both_line(self):
        row = self.verify_berlin(viz_record())
        self.assertEqual((row['hard'], row['direction'], row['road']), (True, 'both', 'Beispielstraße'))
        self.assertEqual((len(row['geometry']), row['valid_from'], row['valid_until']), (7, 1762236000, 1797609600))

    def test_berlin_soft_when_any_required_fact_missing(self):
        cases = {
            'severity': 'Fahrtrichtungssperrung', 'direction': 'Einseitig', 'subtype': 'Baustelle',
            'closed_lanes': 1, 'total_lanes': True, 'tstore': '2026-12-15T18:00:00Z',
            'section': 'Richtung Spandau zwischen zwei Knoten',
            'content': 'Leitungsarbeiten, Vollsperrung für den Kfz-Verkehr nur nachts',
            'validity': {'from': '2025-11-04T07:00', 'to': '2026-10-25T02:30'},
        }
        for field, altered in cases.items():
            with self.subTest(field=field):
                record = viz_record()
                record['properties'][field] = altered
                row = self.verify_berlin(record)
                self.assertEqual((row['hard'], row['direction']), (False, 'unknown'))
        point = {'type': 'Point', 'coordinates': [13.1787, 52.55]}
        record = viz_record()
        record['geometry'] = point
        self.assertFalse(self.verify_berlin(record)['hard'])
        record = viz_record()
        record['geometry']['geometries'].append(copy.deepcopy(record['geometry']['geometries'][0]))
        self.assertFalse(self.verify_berlin(record)['hard'])

    def test_berlin_representation_age_and_replay_stability(self):
        record = viz_record()
        record['properties']['validity']['to'] = '2026-12-15T18:35'
        self.assertEqual(self.verify_berlin(record), self.verify_berlin(record, now=NOW + 90))
        self.assertFalse(self.verify_berlin(record, modified=None)['hard'])
        for modified in (NOW + 1, NOW - 3900):
            with self.assertRaisesRegex(ValueError, 'Last-Modified'):
                self.verify_berlin(record, modified=modified)
        self.assertEqual(berlin_time('2026-03-29T02:30'), 0)

    def test_two_of_two_applies_only_to_an_unconditional_both_way_closure(self):
        for text in ('Bauarbeiten, Vollsperrung für den Kfz- und Radverkehr',
                     'Leitungsbau, Vollsperrung für Kfz-Verkehr. Im Anschluss folgen weitere Arbeiten',
                     'Brückenneubau, Vollsperrung für den Kfz-Verkehr. Radfahrende und zu Fuß Gehende können die Brücke passieren'):
            item = viz_record()
            item['properties']['content'] = text
            self.assertTrue(self.verify_berlin(item)['hard'])
            for extra in (' nur nachts', ' außer Anwohner', ', Zufahrt frei', ' ab Montag', '. Freitags offen'):
                item['properties']['content'] = text + extra
                self.assertFalse(self.verify_berlin(item)['hard'])
        for field, value in (('direction', 'Einseitig'), ('severity', 'Fahrtrichtungssperrung'),
                             ('section', 'Richtung Halensee'), ('content', 'Bauarbeiten, Fahrtrichtung gesperrt'),
                             ('street', 'Straße A - Straße B (Mitte)'), ('street', 'A 100 (Stadtring)')):
            item = viz_record()
            item['properties'][field] = value
            self.assertFalse(self.verify_berlin(item)['hard'])

    def test_explicit_motor_vehicle_full_closure_without_census_and_counterexamples(self):
        item = viz_record()
        props = item['properties']
        del props['total_lanes'], props['closed_lanes']
        self.assertTrue(self.verify_berlin(item)['hard'])
        props['content'] = 'Havarie, Vollsperrung'
        self.assertFalse(self.verify_berlin(item)['hard'])
        props['content'] = 'Havarie, Vollsperrung für Kfz-Verkehr'
        props['closed_lanes'] = 1
        self.assertFalse(self.verify_berlin(item)['hard'])
        self.assertEqual(berlin_time('2026-10-25T02:30'), 0)

    def test_only_verified_terminal_berlin_district_is_removed(self):
        self.assertEqual(berlin_road('Flohrstraße (Reinickendorf)'), 'Flohrstraße')
        for original in ('A 100 (Stadtring)', 'B 96 (ehem. A105)', 'Flohrstraße (Reinickendorf/Tegel)',
                         'Straße A / Straße B (Mitte)', 'Straße (Mitte) / Straße B', 'Straße (B 2) (Mitte)'):
            with self.subTest(original=original):
                self.assertEqual(berlin_road(original), original)

    def test_invalid_or_partial_snapshots_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'completion counter'):
            parse('de-be-berlin', encoded(geo()), NOW)
        for key, value in (('numberMatched', 2), ('numberReturned', 2), ('totalFeatures', 2),
                           ('timeStamp', '2026-12-15T16:30:00Z'), ('links', [{'rel': 'next'}])):
            with self.subTest(key=key):
                payload = geo(lyon_record(), counted=True)
                payload[key] = value
                with self.assertRaises(ValueError):
                    parse('fr-lyon', encoded(payload), NOW)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            strict_json(b'{"features":[],"features":[]}')
        self.assertEqual(parse('fr-lyon', encoded(geo(counted=True)), NOW), [])

    def test_lyon_polygon_and_bad_civil_dates(self):
        valid, invalid = lyon_record(), lyon_record(44)
        invalid['properties']['finchantier'] = '2026-12-01Z'
        [row] = parse('fr-lyon', encoded(geo(valid, invalid, counted=True)), NOW)
        self.assertEqual((row['hard'], row['direction'], row['valid_until']), (False, 'unknown', 0))
        self.assertEqual(row['geometry'], [[4.83, 45.75]])
        self.assertEqual(row['valid_until_day'], '2026-12-17')
        with self.assertRaisesRegex(ValueError, 'invalid civil dates'):
            parse('fr-lyon', encoded(geo(invalid, counted=True)), NOW)

    def test_aachen_points_soft_and_disabled(self):
        feature = {'type': 'Feature', 'properties': {'gid': 3, 'strassen': 'Hauptstraße',
                   'symbol': 'Vollsperrung - aktiv', 'von': '2026-12-14', 'bis': '2026-12-16'},
                   'geometry': {'type': 'MultiPoint', 'coordinates': [[6.1, 50.75], [6.11, 50.751]]}}
        [row] = parse('de-nw-aachen', encoded(geo(feature, counted=True)), NOW)
        self.assertFalse(FEEDS['de-nw-aachen']['enabled'])
        self.assertFalse(row['hard'])
        self.assertEqual(row['geometry'], [[6.1, 50.75]])

    def test_cita_has_its_own_clock_and_lat_lon_axes(self):
        document = cita_xml()
        [row] = parse('lu-cita', document, NOW)
        self.assertEqual(published_at('lu-cita', document, NOW), 1797355801)
        self.assertEqual(row['geometry'], [[6.1, 49.6], [6.11, 49.61]])
        self.assertFalse(row['hard'])
        with self.assertRaisesRegex(ValueError, 'stale'):
            parse('lu-cita', document, NOW+30)
        for mutation in (b'<!DOCTYPE example>' + document, ('<!DOCTYPE example>' + document.decode()).encode('utf-16')):
            with self.assertRaises((ValueError, UnicodeError)):
                parse('lu-cita', mutation, NOW)
        with self.assertRaisesRegex(ValueError, 'outside'):
            parse('lu-cita', cita_xml('6.1 49.6 6.11 49.61'), NOW)

    def test_nrw_mixed_axes_and_daily_source_policy(self):
        expected = [[7.1, 50.7], [7.101, 50.7001]]
        for coords in ('50.7000 7.1000 50.7001 7.1010', '7.1000 50.7000 7.1010 50.7001'):
            [row] = parse('de-nw-works', nrw_xml(coords), NOW)
            self.assertEqual((row['geometry'], row['hard'], row['direction']), (expected, False, 'unknown'))
            self.assertEqual(row['kind'], 'closure')
        document = nrw_xml('7.1000 50.7000 7.1010 50.7001', validity_extension='<validPeriod/>')
        [row] = parse('de-nw-works', document, NOW)
        self.assertEqual(row['kind'], 'restriction')
        self.assertTrue(row['possible_closure'])
        with self.assertRaisesRegex(ValueError, 'stale'):
            parse('de-nw-works', document, NOW + 1800)
        with self.assertRaisesRegex(ValueError, 'rejected'):
            parse('de-nw-works', nrw_xml('2.7 48.8 2.71 48.81'), NOW)

    def test_bonn_additional_restriction_is_a_warning_not_an_inferred_hard_closure(self):
        base = nrw_xml('7.1000 50.7000 7.1010 50.7001', action='laneClosures',
                       published='2026-12-15T04:00:44+01:00')
        base = base.replace(b'RoadOrCarriagewayOrLaneManagement', b'MaintenanceWorks')
        for value, expected in (
            ('Vollsperrung der Fahrbahn', True),
            ('Vollsperrung der Fahrbahn, Vollsperrung der Fahrbahn', True),
            ('Sperrung einer Fahrtrichtung', True),
            ('Teilsperrung der Fahrbahn', False), ('Vollsperrung des Gehwegs', False),
            ('Keine Vollsperrung der Fahrbahn', False),
        ):
            with self.subTest(value=value):
                comment = ('<generalPublicComment><comment><values><value lang="de">'
                           + value + '</value></values></comment>'
                           '<commentType2>additionalRestriction</commentType2></generalPublicComment>')
                body = base.replace(b'<validity>', comment.encode() + b'<validity>')
                [row] = parse('de-nw-bonn-works', body, NOW)
                self.assertEqual(row['kind'], 'closure' if expected else 'works')
                self.assertEqual(row.get('possible_closure', False), expected)
                self.assertFalse(row['hard'])
                self.assertEqual(row['direction'], 'unknown')
                if expected:
                    limited = body.replace(b'</overallEndTime>', b'</overallEndTime><validPeriod/>')
                    [conditional] = parse('de-nw-bonn-works', limited, NOW)
                    self.assertEqual(conditional['kind'], 'restriction')
                    self.assertTrue(conditional['possible_closure'])
        spec = FEEDS['de-nw-bonn-works']
        self.assertEqual(spec['cadence'], 'daily')
        self.assertLessEqual(spec['interval'], spec['ttl'])
        self.assertFalse(spec['enabled'])
        self.assertFalse(spec['approved'])
        with self.assertRaisesRegex(ValueError, 'stale'):
            parse('de-nw-bonn-works', body, 1797303644 + 36 * 3600)

    def test_ordinary_or_partial_nrw_works_are_not_possible_full_closures(self):
        for action in ('laneClosures', 'narrowLanes', 'useOfSpecifiedLanesOrCarriagewaysAllowed'):
            [row] = parse('de-nw-works', nrw_xml('7.1000 50.7000 7.1010 50.7001',
                            action=action, validity_extension='<validPeriod/>'), NOW)
            self.assertNotIn('possible_closure', row)

    def test_bonn_ramersdorf_string_false_and_unbound_end(self):
        [record] = [{
            'identifier': 'synthetic-ramp-warning', 'display_type': 'CLOSURE_ENTRY_EXIT', 'isBlocked': 'false',
            'startTimestamp': '2026-12-14T09:00:00+01:00', 'description': ['Ende: 19.12.26 um 19:00 Uhr'],
            'geometry': {'type': 'LineString', 'coordinates': [[7.101, 50.701], [7.102, 50.702]]},
        }]
        row = ramersdorf_probe(encoded([record]), NOW)
        self.assertEqual((row['kind'], row['road'], row['valid_until'], row['direction'], row['hard']),
                         ('restriction', 'A 562', 0, 'unknown', False))
        record['isBlocked'] = False
        with self.assertRaisesRegex(ValueError, 'unknown A562 fixture'):
            ramersdorf_probe(encoded([record]), NOW)


if __name__ == '__main__':
    unittest.main()
