"""Only invented coordinates, names and identifiers; no real closure samples."""
import unittest
from traffic.geojson import feature_collection
from traffic.metrics import metrics
from examples.client import CurrentState


def fixture():
    return {"schema": 1, "as_of": 100, "valid_until": 130, "complete": False,
            "sources": [{"id": "synthetic", "cadence": "live", "status": "ready", "fresh_until": 125,
                         "published_at": 90, "attribution": "Synthetic source", "license": "synthetic"}],
            "events": [{"id": "invented", "source": "synthetic", "kind": "restriction",
                        "possible_closure": True, "hard": False, "direction": "unknown", "road": "Example Road",
                        "valid_from": 95, "valid_until": 120, "geometry": [[7.1, 50.7], [7.2, 50.8]]}]}


class InteroperabilityTests(unittest.TestCase):
    def test_geojson_retains_uncertainty_direction_provenance_and_short_expiry(self):
        view = feature_collection(fixture(), 100)
        [feature] = view['features']
        self.assertEqual(feature['geometry']['type'], 'LineString')
        p = feature['properties']
        self.assertTrue(p['possible_closure'])
        self.assertFalse(p['hard'])
        self.assertEqual((p['direction'], p['expires_at'], p['license']), ('unknown', 120, 'synthetic'))
        self.assertEqual(feature_collection(fixture(), 120)['features'], [])

    def test_client_replacement_withdrawal_and_offline_expiry(self):
        client = CurrentState()
        client.replace(fixture(), 100)
        self.assertEqual(len(client.current(119)), 1)
        self.assertEqual(client.current(120), [])
        client.replace(fixture(), 100)
        empty = fixture(); empty['events'] = []
        client.replace(empty, 101)
        self.assertEqual(client.current(101), [])
        client.replace(fixture(), 100)
        client.clear()  # network error must discard all dependent state
        self.assertEqual(client.current(100), [])

    def test_daily_preview_never_becomes_a_live_geojson_or_client_closure(self):
        payload = fixture(); payload['sources'][0]['cadence'] = 'daily'
        self.assertEqual(feature_collection(payload, 100)['features'], [])
        client = CurrentState(); client.replace(payload, 100)
        self.assertEqual(client.current(100), [])

    def test_empty_health_report_has_no_events_or_locations(self):
        self.assertEqual(metrics(None, {}, 100), {'as_of': 100, 'complete': False, 'sources': []})


if __name__ == '__main__':
    unittest.main()
