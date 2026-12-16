"""Invented Fintraffic-profile records, never recorded traffic events."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from traffic.finland import SOURCE, FEED, parse, publication
from traffic.core import Feed, normalize_events, read_snapshot
from traffic.collector import collect, Download

NOW = 1_798_000_000


def stamp(offset=0):
    return datetime.fromtimestamp(NOW + offset, timezone.utc).isoformat()


def record():
    return {'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': [[24.9, 60.1], [24.91, 60.11]]},
            'properties': {'situationId': 'invented-finnish-closure', 'situationType': 'traffic announcement',
                           'trafficAnnouncementType': 'general', 'version': 1, 'versionTime': stamp(-10),
                           'dataUpdatedTime': stamp(-10), 'releaseTime': stamp(-20),
                           'contact': {'name': 'synthetic-private', 'phone': 'synthetic-contact'},
                           'announcements': [{'language': 'fi', 'sender': 'synthetic', 'title': 'synthetic-private-title',
                              'timeAndDuration': {'startTime': stamp(-30), 'endTime': stamp(600)},
                              'features': [{'name': 'Tie on suljettu liikenteeltä'}],
                              'locationDetails': {'roadAddressLocation': {'direction': 'both',
                                 'primaryPoint': {'roadAddress': {'road': 42}},
                                 'secondaryPoint': {'roadAddress': {'road': 42}}}}}]}}


def document(*records, published=-5):
    return json.dumps({'type': 'FeatureCollection', 'dataUpdatedTime': stamp(published), 'features': list(records)}, ensure_ascii=False).encode()


class FinlandTests(unittest.TestCase):
    def test_explicit_closed_road_with_both_label_and_real_end_can_be_a_hard_candidate(self):
        [e] = parse(document(record()), NOW)
        self.assertEqual((e['kind'], e['possible_closure'], e['direction'], e['road'], e['hard']),
                         ('closure', True, 'both', '42', True))
        normalized = normalize_events([e], Feed.from_entry(SOURCE, FEED))
        body = json.dumps(normalized)
        self.assertNotIn('synthetic-private', body)
        self.assertNotIn('contact', body)
        self.assertEqual(publication(document(record()), NOW), NOW - 5)

    def test_road_address_pos_and_neg_do_not_prove_line_orientation(self):
        for direction in ('pos', 'neg', 'unknown'):
            row = record(); row['properties']['announcements'][0]['locationDetails']['roadAddressLocation']['direction'] = direction
            self.assertEqual(parse(document(row), NOW)[0]['direction'], 'unknown')
            self.assertFalse(parse(document(row), NOW)[0]['hard'])

    def test_lane_closure_accident_or_free_text_does_not_close_whole_road(self):
        for name in ('Ajokaista suljettu liikenteeltä', 'Ajokaistoja suljettu liikenteeltä',
                     'Onnettomuus', 'Tie ei ole suljettu liikenteeltä'):
            row = record(); row['properties']['announcements'][0]['features'] = [{'name': name}]
            row['properties']['announcements'][0]['title'] = 'Tie on suljettu liikenteeltä'
            [e] = parse(document(row), NOW)
            self.assertEqual(e['kind'], 'incident')
            self.assertNotIn('possible_closure', e)

    def test_feature_validity_and_unconfirmed_report_remain_conditional(self):
        row = record(); a = row['properties']['announcements'][0]
        a['features'][0]['timeAndDuration'] = {'startTime': stamp(60), 'endTime': stamp(120)}
        [e] = parse(document(row), NOW)
        self.assertEqual((e['kind'], e['possible_closure']), ('restriction', True))
        a['features'][0]['timeAndDuration'] = {'startTime': stamp(-60), 'endTime': stamp(-1)}
        self.assertNotIn('possible_closure', parse(document(row), NOW)[0])
        row = record(); row['properties']['trafficAnnouncementType'] = 'unconfirmed observation'
        self.assertEqual(parse(document(row), NOW)[0]['kind'], 'restriction')

    def test_multipart_roads_are_split_without_invented_connectors(self):
        row = record(); lines = [[[24.9, 60.1], [24.91, 60.11]], [[25.0, 60.2], [25.01, 60.21]]]
        row['geometry'] = {'type': 'MultiLineString', 'coordinates': lines}
        result = parse(document(row), NOW)
        self.assertEqual([e['geometry'] for e in result], lines)
        self.assertEqual(len({e['id'] for e in result}), 2)
        self.assertTrue(all(e['hard'] for e in result))

    def test_hard_candidates_reject_unproven_end_road_scope_exemptions_or_working_periods(self):
        for variant in ('different_roads', 'unknown_feature', 'access_exception', 'work_phase', 'preliminary'):
            with self.subTest(variant=variant):
                row = record(); p = row['properties']; a = p['announcements'][0]
                if variant == 'different_roads': a['locationDetails']['roadAddressLocation']['secondaryPoint']['roadAddress']['road'] = 43
                elif variant == 'unknown_feature': a['features'].append({'name': 'synthetic unknown vehicle qualification'})
                elif variant == 'access_exception': a['additionalInformation'] = 'paitsi linja-autot'
                elif variant == 'work_phase': a['roadWorkPhases'] = [{'synthetic': True}]
                elif variant == 'preliminary': p['trafficAnnouncementType'] = 'preliminary accident report'
                [e] = parse(document(row), NOW)
                self.assertTrue(e['possible_closure'])
                self.assertFalse(e['hard'])

    def test_explicit_ongoing_both_closure_keeps_unknown_agency_end_and_can_be_candidate(self):
        row = record(); a = row['properties']['announcements'][0]
        del a['timeAndDuration']['endTime']
        [e] = parse(document(row), NOW)
        self.assertEqual((e['status'], e['valid_until'], e['hard']), ('ongoing', 0, True))
        a['locationDetails']['roadAddressLocation']['direction'] = 'unknown'
        self.assertFalse(parse(document(row), NOW)[0]['hard'])
        row = record()
        self.assertNotIn('status', parse(document(row), NOW)[0])

    def test_feature_windows_outside_the_situation_do_not_create_a_closure(self):
        row = record(); a = row['properties']['announcements'][0]
        a['features'][0]['timeAndDuration'] = {'startTime': stamp(700), 'endTime': stamp(900)}
        self.assertNotIn('possible_closure', parse(document(row), NOW)[0])
        a['features'] = [{'name': 'Tie on suljettu liikenteeltä', 'timeAndDuration': {'startTime': stamp(-10), 'endTime': stamp(20)}},
                         {'name': 'Tie on suljettu liikenteeltä', 'timeAndDuration': {'startTime': stamp(30), 'endTime': stamp(40)}}]
        [e] = parse(document(row), NOW)
        self.assertEqual((e['kind'], e['valid_until']), ('restriction', NOW + 40))

    def test_area_reports_are_points_and_unknown_end_is_source_bounded(self):
        row = record(); row['geometry'] = {'type': 'Polygon', 'coordinates': [[[24.9, 60.1], [25.0, 60.1], [25.0, 60.2], [24.9, 60.1]]]}
        del row['properties']['announcements'][0]['timeAndDuration']['endTime']
        [e] = parse(document(row), NOW)
        self.assertEqual((len(e['geometry']), e['valid_until'], e['hard']), (1, 0, False))

    def test_explicit_ending_retraction_early_closing_and_exact_end_remove_records(self):
        for state in ('ended', 'retracted'):
            row = record(); row['properties']['trafficAnnouncementType'] = state
            self.assertEqual(parse(document(row), NOW), [])
        for state in ('closed', 'canceled'):
            row = record(); row['properties']['announcements'][0]['earlyClosing'] = state
            self.assertEqual(parse(document(row), NOW), [])
        row = record(); row['properties']['announcements'][0]['timeAndDuration']['endTime'] = stamp()
        self.assertEqual(parse(document(row), NOW), [])

    def test_complete_retracted_generation_physically_replaces_prior_closure(self):
        feed = Feed.from_entry(SOURCE, FEED)
        now = NOW; body = document(record())
        with tempfile.TemporaryDirectory(prefix='synthetic-finland-') as name:
            root = Path(name).resolve()
            def parser(_sid, data, at): return parse(data, at)
            def publisher(_sid, data, at): return publication(data, at)
            kwargs = {'download': lambda _: Download(body), 'clock': lambda: now, 'published_at': publisher}
            collect(root, {SOURCE: feed}, parser, **kwargs)
            self.assertEqual(len(read_snapshot(root)['sources'][SOURCE]['events']), 1)
            row = record(); row['properties'].update(trafficAnnouncementType='retracted', version=2, versionTime=stamp(60))
            now += 61; body = document(row, published=60)
            collect(root, {SOURCE: feed}, parser, **kwargs)
            self.assertEqual(read_snapshot(root)['sources'][SOURCE]['events'], [])

    def test_unreliable_shape_or_generation_cannot_establish_an_empty_feed(self):
        self.assertEqual(parse(document(), NOW), [])
        for body in (document(record(), published=-7200), document(record(), published=1),
                     document(record(), record()), b'{"type":"FeatureCollection","type":"FeatureCollection"}'):
            with self.assertRaises((ValueError, KeyError)):
                parse(body, NOW)
        for field, value in (('version', True), ('trafficAnnouncementType', 'unknown-new-state')):
            row = record(); row['properties'][field] = value
            with self.assertRaises(ValueError):
                parse(document(row), NOW)
        row = record(); row['geometry']['coordinates'][0] = [7.1, 50.7]
        with self.assertRaises(ValueError):
            parse(document(row), NOW)


if __name__ == '__main__':
    unittest.main()
