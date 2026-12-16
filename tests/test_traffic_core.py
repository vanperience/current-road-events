"""Network-free tests of the immutable snapshot, collector, HTTP and transport rules."""
import gzip
import io
import json
import os
import tempfile
import urllib.error
import unittest
from email.message import Message
from email.utils import formatdate
from pathlib import Path
from unittest.mock import patch

from traffic import collector, core, http_service

NOW = 1_798_000_000
CLOSES = http_service.PATH + "?west=7.1&south=50.7&east=7.2&north=50.8"
AREA = core.Bounds.from_values([7.1, 50.7, 7.2, 50.8], corridor=True)


def entry(**updates):
    return {"url": "https://official.example.invalid/data", "attribution": "Public agency",
            "license": "Example open license", "interval": 30, "ttl": 120,
            "enabled": True, "approved": True, "bbox": [6.9, 50.0, 7.9, 51.0], **updates}


def source(source_id="de-fixture", **updates):
    return core.Feed.from_entry(source_id, entry(**updates))


def event(source_id="de-fixture", **updates):
    return {"id": "public-closure", "source": source_id, "kind": "closure", "direction": "forward",
            "geometry": [[7.0, 50.75], [7.3, 50.75]], "valid_from": NOW - 60,
            "valid_until": NOW + 600, "hard": True, "road": "A 562", **updates}


class DownloadTests(unittest.TestCase):
    class Response:
        def __init__(self, value, headers=None, status=200):
            self.status = status
            self.headers = Message()
            for key, content in headers or [("Content-Length", str(len(value)))]:
                self.headers[key] = content
            self.body = io.BytesIO(value)

        def read1(self, maximum):
            return self.body.read(maximum)

    def decode(self, value, headers=None, case=None, status=200):
        return collector.read_response(self.Response(value, headers, status), case or source(),
                                       deadline=100, monotonic=lambda: 0)

    def test_exact_or_chunked_framing(self):
        for headers in [None, [("Transfer-Encoding", "chunked")]]:
            self.assertEqual(self.decode(b"[]", headers).data, b"[]")

    def test_ambiguous_partial_empty_and_duplicate_transport_rejected(self):
        for data, headers, status in (
            (b"[]", [("Content-Length", "3")], 200),
            (b"[]", [("Content-Length", "2"), ("Content-Length", "2")], 200),
            (b"[]", [("Content-Length", "2"), ("Transfer-Encoding", "chunked")], 200),
            (b"[]", [("Content-Type", "application/json")], 200),
            (b"", None, 200),
            (b"[]", None, 206),
            (b"[]", [("Content-Length", "2"), ("Content-Range", "bytes 0-1/5")], 200),
        ):
            with self.subTest(headers=headers, status=status):
                with self.assertRaises(core.DataError):
                    self.decode(data, headers, status=status)

    def test_provider_stop_codes(self):
        for status in (401, 403, 429):
            with self.subTest(status=status), self.assertRaises(collector.Blocked):
                self.decode(b"abcd", status=status)

    def test_http_age_and_snapshot_timestamp_are_not_response_date(self):
        marker = formatdate(NOW - 12, usegmt=True)
        feed = source(representation_header="Last-Modified")
        result = self.decode(b"[]", [("Content-Length", "2"), ("Age", "20"),
                                      ("Last-Modified", marker), ("Date", formatdate(NOW, usegmt=True))], feed)
        self.assertEqual(result.representation_at, NOW - 12)
        self.assertEqual(result.age, 20)
        with self.assertRaises(collector.Stale):
            self.decode(b"[]", [("Content-Length", "2"), ("Age", "120")])
        with self.assertRaises(core.DataError):
            self.decode(b"[]", [("Content-Length", "2"), ("Date", marker)], feed)

    def test_gzip_requires_explicit_support_crc_eof_and_both_limits(self):
        compressed = gzip.compress(b'["official"]')
        gzip_feed = source(max_bytes=96, headers={"Accept-Encoding": "gzip"})
        def headers(value):
            return [("Content-Length", str(len(value))), ("Content-Encoding", "gzip")]
        self.assertEqual(self.decode(compressed, headers(compressed), gzip_feed).data, b'["official"]')
        with self.assertRaises(core.DataError):
            self.decode(compressed, headers(compressed))
        corrupt = compressed[:-8] + bytes(8)
        for data in (compressed[:-1], corrupt, compressed + b"oops", gzip.compress(b"x" * 300)):
            with self.subTest(length=len(data)), self.assertRaises(core.DataError):
                self.decode(data, headers(data), gzip_feed)
        with self.assertRaises(core.DataError):
            self.decode(b"x" * 97, case=gzip_feed)

    def test_fixed_source_registry_rejects_urls_headers_and_disabled_sources(self):
        for link in ("http://example.invalid", "https://user@example.invalid/path",
                     "https://example.invalid/path#fragment", "https://example.invalid:999/path",
                     "https://example.invalid/unsafe path"):
            with self.subTest(link=link), self.assertRaises(core.DataError):
                source(url=link)
        with self.assertRaises(core.DataError):
            source(headers={"Authorization": "never"})
        with self.assertRaises(core.DataError):
            core.selected_feeds({"a": entry(enabled=False)}, ["a"])
        self.assertEqual(list(core.selected_feeds({"a": entry()}, ["a"])), ["a"])

    def test_real_transport_sends_validator_and_requires_periodic_full_fetch(self):
        case = source()
        headers = Message()
        headers['ETag'] = '"generation-1"'
        prior = {"status": "ready", "etag": '"generation-1"', "full_checked_at": NOW}
        with patch('traffic.collector.time.time', return_value=NOW + 31), patch('traffic.collector.urllib.request.build_opener') as build:
            build.return_value.open.side_effect = urllib.error.HTTPError(case.url, 304, 'Not Modified', headers, None)
            result = collector.fetch(case, prior)
            self.assertTrue(result.not_modified)
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header('If-none-match'), '"generation-1"')
        with patch('traffic.collector.time.time', return_value=NOW + 3600), patch('traffic.collector.urllib.request.build_opener') as build:
            build.return_value.open.side_effect = urllib.error.HTTPError(case.url, 304, 'Not Modified', headers, None)
            with self.assertRaises(core.DataError):
                collector.fetch(case, prior)
            self.assertIsNone(build.return_value.open.call_args.args[0].get_header('If-none-match'))

    def test_304_rejects_duplicate_or_unsafe_http_validators(self):
        for etag in ('not-quoted', '"bad\r\nheader"', '"' + 'x'*257 + '"'):
            with self.assertRaises(core.DataError):
                self.decode(b'', [('ETag', etag)], status=304)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="traffic-core-fixture-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.feed = source()
        self.feeds = {self.feed.id: self.feed}
        self.now = NOW
        self.downloads = []
        self.parse_calls = []
        self.items = [event()]
        self.wire = collector.Download(b"opaque fixture bytes")
        self.publication = NOW - 10

    def _parse(self, source_id, data, now, **kwargs):
        self.parse_calls.append((source_id, data, now, kwargs))
        if isinstance(self.items, Exception):
            raise self.items
        return [{**item, "source": source_id} for item in self.items]

    def _download(self, feed):
        self.downloads.append(feed.id)
        if isinstance(self.wire, Exception):
            raise self.wire
        return self.wire

    def run_collect(self, *, verification=True):
        return collector.collect(self.root, self.feeds, self._parse, download=self._download,
                                 published_at=(lambda *_args: self.publication) if verification else None,
                                 clock=lambda: self.now)

    def get(self, url=CLOSES):
        return http_service.response_for("GET", url, self.root, self.feeds, self.now)

    def test_known_hard_line_and_validity_boundaries(self):
        self.items = [event(valid_until=NOW + 17)]
        self.assertEqual(self.run_collect()["sources"], {self.feed.id: "ready"})
        status, response = self.get()
        self.assertEqual(status, 200)
        self.assertFalse(response["complete"])
        self.assertEqual(response["valid_until"], NOW + 17)
        self.assertTrue(response["events"][0]["hard"])
        self.assertEqual(response["sources"][0]["published_at"], self.publication)
        self.now = NOW + 17
        self.assertEqual(self.get()[1]["events"], [])

    def test_daily_warning_keeps_real_publication_and_short_response_expiry(self):
        daily = source(cadence="daily", approved=False, interval=3600, ttl=7200,
                       max_publication_age=36 * 3600)
        self.feeds = {daily.id: daily}
        self.publication = NOW - 24 * 3600
        self.items = [event(kind="restriction", possible_closure=True, valid_until=NOW + 100_000)]
        self.run_collect()
        response = self.get()[1]
        self.assertEqual(response["valid_until"], NOW + 60)
        self.assertEqual(response["sources"][0]["cadence"], "daily")
        self.assertEqual(response["sources"][0]["published_at"], NOW - 24 * 3600)
        self.assertTrue(response["events"][0]["possible_closure"])
        self.assertFalse(response["events"][0]["hard"])
        self.now += 11 * 3600
        self.run_collect()
        self.assertEqual(self.get()[1]["sources"][0]["fresh_until"], self.publication + 36 * 3600)
        self.now = self.publication + 36 * 3600
        self.assertEqual(self.get()[1]["events"], [])
        with self.assertRaises(core.DataError):
            source(cadence="daily", approved=True)
        with self.assertRaises(core.DataError):
            source(max_publication_age=36 * 3600)

    def test_possible_closure_marker_must_be_boolean(self):
        for value in ("true", 1, None):
            with self.assertRaises(core.DataError):
                core.normalize_events([event(possible_closure=value)], self.feed)

    def test_agreed_ongoing_candidate_has_no_invented_end_and_is_source_response_bounded(self):
        self.items = [event(valid_until=0, status="ongoing", direction="both")]
        self.run_collect()
        response = self.get()[1]
        [item] = response["events"]
        self.assertEqual((item["hard"], item["valid_until"], item["status"]), (True, 0, "ongoing"))
        [unbound] = core.normalize_events([event(valid_until=0, status="ongoing", direction="forward")], self.feed)
        self.assertFalse(unbound["hard"])
        self.assertEqual(response["valid_until"], NOW + 60)
        self.now += 31; self.wire = OSError("network unavailable")
        self.run_collect()
        self.assertFalse(self.get()[1]["events"][0]["hard"])
        self.assertEqual(core.expire_state(self.root, self.feeds, NOW + 110), 1)
        self.assertEqual(core.read_snapshot(self.root)["sources"][self.feed.id]["events"], [])
        for bad in (event(valid_until=1, status="ongoing"), event(status="ended"),
                    event(valid_until=0, valid_from=0, status="ongoing")):
            with self.assertRaises(core.DataError):
                core.normalize_events([bad], self.feed)

    def test_single_failed_fetch_keeps_unit_green_until_failure_alarm(self):
        self.run_collect()
        self.wire = OSError("network unavailable")
        codes = []
        for _ in range(collector.FAILURE_ALARM):
            self.now += self.feed.interval
            report = self.run_collect()
            self.assertEqual(report["sources"], {self.feed.id: "unavailable"})
            codes.append(collector.exit_status(report))
        self.assertEqual(codes, [0] * (collector.FAILURE_ALARM - 1) + [69])
        self.assertEqual(report["failures"], {self.feed.id: collector.FAILURE_ALARM})
        self.wire = collector.Download(b"opaque fixture bytes")
        self.publication = self.now + self.feed.interval - 10
        self.now += self.feed.interval
        report = self.run_collect()
        self.assertEqual((report["sources"], collector.exit_status(report)), ({self.feed.id: "ready"}, 0))
        self.assertNotIn("failures", report)
        self.assertNotIn("failures", core.read_snapshot(self.root)["sources"][self.feed.id])
        self.wire = OSError("network unavailable")
        self.now += self.feed.interval
        self.assertEqual(collector.exit_status(self.run_collect()), 0)

    def test_access_stop_and_unknown_streak_fail_immediately(self):
        self.assertEqual(collector.exit_status({"sources": {"a": "held"}}), 69)
        self.assertEqual(collector.exit_status({"sources": {"a": "blocked", "b": "ready"}}), 69)
        self.assertEqual(collector.exit_status({"sources": {"a": "unavailable"}}), 69)
        self.assertEqual(collector.exit_status({"sources": {"a": "stale"}, "failures": {"a": 1}}), 0)
        self.assertEqual(collector.exit_status({"sources": {"a": "ready", "b": "not_due"}}), 0)
        self.assertEqual(collector._failed(self.feed, {"failures": "x"}, NOW, "stale")["failures"], 1)

    def test_end_time_is_physically_deleted_without_network_or_reader(self):
        self.items = [event(valid_until=NOW + 17)]
        self.run_collect()
        self.assertIn(b'public-closure', (self.root / core.STATE_FILE).read_bytes())
        self.assertEqual(core.expire_state(self.root, self.feeds, NOW + 17), 1)
        self.assertNotIn(b'public-closure', (self.root / core.STATE_FILE).read_bytes())
        self.now += 31
        self.wire = OSError("network off")
        self.run_collect()
        self.assertEqual(core.read_snapshot(self.root)["sources"][self.feed.id]["events"], [])
        self.assertEqual(len(self.downloads), 2)

    def test_source_expiry_physically_deletes_unknown_end_and_forces_full_recovery(self):
        self.items = [event(valid_until=0, hard=False)]
        self.run_collect()
        self.assertEqual(core.expire_state(self.root, self.feeds, NOW + 110), 1)
        state = core.read_snapshot(self.root)["sources"][self.feed.id]
        self.assertEqual(state["events"], [])
        self.assertEqual(state["status"], "stale")
        self.assertEqual(core.expire_state(self.root, self.feeds, NOW + 500), 0)

    def test_complete_replacement_physically_withdraws_missing_event(self):
        self.run_collect()
        self.now += 31
        self.publication += 31
        self.wire = collector.Download(b"verified empty generation")
        self.items = []
        self.run_collect()
        state = core.read_snapshot(self.root)["sources"][self.feed.id]
        self.assertEqual(state["delta"]["withdrawn"], 1)
        self.assertNotIn(b'public-closure', (self.root / core.STATE_FILE).read_bytes())

    def test_expiry_runs_even_while_collector_waits_for_network(self):
        self.items = [event(valid_until=NOW + 17)]
        self.run_collect()
        with collector.collector_lock(self.root):
            self.assertEqual(core.expire_state(self.root, self.feeds, NOW + 17), 1)
        # A collected generation must be pruned again immediately before commit.
        self.now += 31
        self.publication += 31
        self.wire = collector.Download(b"older already ended record still upstream")
        self.run_collect()
        self.assertNotIn(b'public-closure', (self.root / core.STATE_FILE).read_bytes())

    def test_expiry_removes_crashed_writer_body_and_corrupt_state_on_restart(self):
        self.run_collect()
        orphan = self.root / ".closures-fixture"
        orphan.write_bytes(b"orphan event body")
        (self.root / core.STATE_FILE).write_bytes(b"corrupt fixture")
        core.expire_state(self.root, self.feeds, NOW)
        self.assertFalse(orphan.exists())
        self.assertFalse((self.root / core.STATE_FILE).exists())
        self.assertEqual(self.get()[0], 503)

    def test_304_revalidates_without_parsing_or_changing_publication(self):
        self.feeds = {self.feed.id: source(ttl=120, max_publication_age=300)}
        self.wire = collector.Download(b"initial generation", etag='"generation-1"')
        self.run_collect()
        self.now += 31
        self.wire = collector.Download(b"", etag='"generation-1"', not_modified=True)
        self.run_collect()
        response = self.get()[1]
        self.assertEqual(len(self.parse_calls), 1)
        self.assertEqual(response["sources"][0]["published_at"], NOW - 10)
        self.assertEqual(response["sources"][0]["checked_at"], NOW + 31)
        self.assertTrue(response["events"][0]["hard"])
        self.now = self.publication + 300
        self.assertEqual(self.run_collect()["sources"][self.feed.id], "stale")
        self.assertEqual(self.get()[1]["events"], [])
        self.assertNotIn(b'public-closure', (self.root / core.STATE_FILE).read_bytes())

    def test_304_without_verified_state_or_with_changed_validator_fails(self):
        self.wire = collector.Download(b"", etag='"unbound"', not_modified=True)
        self.assertEqual(self.run_collect()["sources"][self.feed.id], "unavailable")
        self.now += 31
        self.wire = collector.Download(b"generation", etag='"generation-1"')
        self.run_collect()
        self.now += 31
        self.wire = collector.Download(b"", etag='"generation-2"', not_modified=True)
        self.assertEqual(self.run_collect()["sources"][self.feed.id], "stale")
        self.assertFalse(self.get()[1]["events"][0]["hard"])

    def test_published_from_is_inclusive_and_future_closure_does_not_apply(self):
        self.items = [event(valid_from=NOW + 12)]
        self.run_collect()
        self.assertEqual(self.get()[1]["events"], [])
        self.assertEqual(self.get()[1]["valid_until"], NOW + 12)
        self.now += 12
        self.assertTrue(self.get()[1]["events"][0]["hard"])

    def test_unproven_publication_never_becomes_hard(self):
        self.run_collect(verification=False)
        _, result = self.get()
        self.assertNotIn("published_at", result["sources"][0])
        self.assertFalse(result["events"][0]["hard"])
        self.now += 40
        self.run_collect(verification=False)
        self.assertEqual(self.get()[1]["sources"][0]["fresh_until"], NOW + 120)
        self.now = NOW + 121
        self.assertEqual(self.run_collect(verification=False)["sources"], {self.feed.id: "stale"})
        self.assertEqual(self.get()[1]["events"], [])

    def test_approvals_and_context_invalidate_cached_hard_clearance(self):
        self.run_collect()
        changed = source(approved=False)
        self.feeds = {changed.id: changed}
        _, result = self.get()
        self.assertEqual(result["events"], [])
        self.assertEqual(result["sources"][0]["status"], "missing")
        self.run_collect()
        self.assertFalse(self.get()[1]["events"][0]["hard"])

    def test_soft_only_direction_point_classification_time_or_road(self):
        self.items = [
            event(id="both-proven", direction="both"),
            event(id="both-unproven", direction="both", hard=False),
            event(id="unknown", direction="unknown"),
            event(id="one-point", geometry=[[7.11, 50.75]]), event(id="works", kind="works"),
            event(id="no-time", valid_from=0), event(id="no-road", road=None),
        ]
        self.run_collect()
        self.assertEqual(len(self.get()[1]["events"]), 7)
        self.assertEqual([item["id"] for item in self.get()[1]["events"] if item["hard"]], ["both-proven"])

    def test_source_geometry_intersection_filters_corridor_and_no_data_not_clear(self):
        self.items = [event(id="crosses"),
                      event(id="bbox-only", geometry=[[7.0, 50.76], [7.16, 50.9]])]
        self.run_collect()
        self.assertEqual([it["id"] for it in self.get()[1]["events"]], ["crosses"])
        status, result = self.get(http_service.PATH + "?west=0&south=40&east=1&north=41")
        self.assertEqual(status, 200)
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["valid_until"], NOW)
        self.assertFalse(result["complete"])

    def test_confirmed_empty_differs_from_missing_or_corrupt_snapshot(self):
        self.assertEqual(self.get()[0], 503)
        self.items = []
        self.run_collect()
        status, response = self.get()
        self.assertEqual(status, 200)
        self.assertEqual(response["sources"][0]["status"], "ready")
        self.assertFalse(response["complete"])
        self.assertEqual(response["events"], [])
        (self.root / core.STATE_FILE).write_text('{"schema": 1, "schema": 1}')
        self.assertEqual(self.get()[0], 503)

    def test_parse_failure_preserves_old_records_as_hints_only_and_expires(self):
        self.run_collect()
        self.now += 31
        self.items = ValueError("untrusted provider response with private fields")
        out = self.run_collect()
        self.assertEqual(out["sources"], {self.feed.id: "unavailable"})
        self.assertNotIn("private fields", (self.root / core.STATE_FILE).read_text())
        result = self.get()[1]
        self.assertEqual(result["sources"][0]["checked_at"], NOW)
        self.assertFalse(result["events"][0]["hard"])
        self.now = NOW + 110
        self.assertEqual(self.get()[1]["sources"][0]["status"], "stale")
        self.assertEqual(self.get()[1]["events"], [])

    def test_older_or_mutated_publication_cannot_replace_known_events(self):
        self.run_collect()
        for change in (-1, 0):
            self.now += 31
            self.publication = NOW - 10 + change
            self.items = [event(id="unexpected-replacement")]
            self.wire = collector.Download(b"modified fixture body")
            self.assertEqual(self.run_collect()["sources"], {self.feed.id: "stale"})
            self.assertEqual([item["id"] for item in self.get()[1]["events"]], ["public-closure"])

    def test_same_published_body_can_advance_time_based_parsing_without_refreshing_publication(self):
        self.run_collect()
        original = self.get()[1]["sources"][0]
        self.now += 31
        self.items = []  # Time-dependent adapter removes an expired event from the same raw body.
        self.assertEqual(self.run_collect()["sources"], {self.feed.id: "ready"})
        response = self.get()[1]
        self.assertEqual(response["events"], [])
        self.assertEqual(response["sources"][0]["published_at"], original["published_at"])
        self.assertEqual(response["sources"][0]["fresh_until"], original["fresh_until"])

    def test_public_unicode_street_keeps_hard_both_but_sensitive_or_markup_text_never_does(self):
        road = "Westerwaldstraße (Falkenhagener Feld)"
        self.items = [event(id="valid-unicode", road=road, direction="both"),
                      event(id="untrusted-markup", road="<script>"),
                      event(id="untrusted-contact", road="019876543210"),
                      event(id="untrusted-control", road="Rijeka\u202e nešto")]
        self.run_collect()
        result = {item["id"]: item for item in self.get()[1]["events"]}
        self.assertEqual(result["valid-unicode"]["road"], road)
        self.assertTrue(result["valid-unicode"]["hard"])
        for invalid in ("untrusted-markup", "untrusted-contact", "untrusted-control"):
            self.assertEqual(result[invalid]["road"], "")
            self.assertFalse(result[invalid]["hard"])

    def test_validation_is_complete_and_source_regions_are_enforced(self):
        self.run_collect()
        for invalid in (
            [event(id="x"), event(id="x")],
            [event(id="x"), event(id="outside", geometry=[[6.0, 50.75]])],
            [event(id="x"), event(id="unknown-direction", direction="backward")],
            [event(id="x"), event(id="invalid-point", geometry=[[7.1, float("nan")]])],
        ):
            with self.subTest(invalid=invalid):
                self.now += 31
                self.publication = self.now - 4
                self.items = invalid
                self.assertEqual(self.run_collect()["sources"], {self.feed.id: "unavailable"})
                # The last good event survives validation errors only until its
                # original source deadline; after that the new retention rule
                # requires physical deletion even if every next feed is bad.
                expected = ["public-closure"] if self.now < NOW + 110 else []
                self.assertEqual([it["id"] for it in core.read_snapshot(self.root)["sources"][self.feed.id]["events"]], expected)
        state = core.read_snapshot(self.root)
        self.assertEqual(state["sources"][self.feed.id]["events"], [])

    def test_rate_limit_stops_current_run_and_blocks_future_automatic_fetch(self):
        second = source("zz-fixture")
        self.feeds[second.id] = second
        self.wire = collector.Blocked("rate limited")
        self.assertEqual(self.run_collect()["sources"], {self.feed.id: "blocked"})
        self.assertEqual(self.downloads, [self.feed.id])
        changed = source(ttl=180)
        self.feeds[changed.id] = changed
        self.now += 31
        self.wire = collector.Download(b"a valid transport")
        self.publication = self.now - 1
        self.assertEqual(self.run_collect()["sources"], {self.feed.id: "held", second.id: "ready"})
        self.assertEqual(self.downloads, [self.feed.id, second.id])

    def test_interval_and_cancelled_transaction(self):
        self.run_collect()
        old = (self.root / core.STATE_FILE).read_bytes()
        self.now += 29
        self.assertEqual(self.run_collect()["sources"], {self.feed.id: "not_due"})
        self.assertEqual(self.downloads, [self.feed.id])
        self.now += 2
        self.wire = collector.Deadline("cancelled")
        with self.assertRaises(collector.Deadline):
            self.run_collect()
        self.assertEqual((self.root / core.STATE_FILE).read_bytes(), old)

    def test_write_failure_and_symlink_are_fail_closed(self):
        self.run_collect()
        state = self.root / core.STATE_FILE
        old = state.read_bytes()
        self.now += 31
        self.publication += 31
        with patch("traffic.core.os.replace", side_effect=OSError("cannot commit")):
            with self.assertRaises(OSError):
                self.run_collect()
        self.assertEqual(state.read_bytes(), old)
        state.unlink()
        state.symlink_to(self.root / ".collect.lock")
        self.assertEqual(self.get()[0], 503)

    def test_single_writer_lock_preserves_old_generation(self):
        with collector.collector_lock(self.root):
            with self.assertRaises(collector.Busy):
                self.run_collect()
        self.assertFalse(self.downloads)

    def test_adapter_representation_time_is_separate_and_retained_in_wire(self):
        feed = source(representation_header="Last-Modified", max_publication_age=3_900)
        self.feeds = {feed.id: feed}
        self.wire = collector.Download(b"known snapshot", representation_at=NOW - 1800)
        self.run_collect(verification=False)
        self.assertEqual(self.parse_calls[0][3], {"representation_at": NOW - 1800})
        self.assertEqual(self.get()[1]["sources"][0]["published_at"], NOW - 1800)
        self.assertTrue(self.get()[1]["events"][0]["hard"])

    def test_anonymous_response_never_echoes_query_or_upstream_free_text(self):
        self.items = [event(title="person@example.invalid", contact="private fixture")]
        self.run_collect()
        actual = json.dumps(self.get()[1])
        self.assertIn("Straße gesperrt", json.loads(actual)["events"][0]["title"])
        self.assertNotIn("person@", actual)
        self.assertNotIn("contact", actual)
        for bad in (
            "west=7.1&south=50.7&east=8.2&north=50.8",
            "west=7.1&south=50.7&east=7.2&north=xxxxxxxx",
            "west=7.1&south=50.7&east=7.2&west=7.3",
            "west=NaN&south=50.7&east=7.2&north=50.8",
            "west=7.1&south=50.7&east=7.2&north=50.8&private=fixture",
        ):
            self.assertEqual(self.get(http_service.PATH + "?" + bad), (400, {"error": "invalid_bbox"}))
        self.assertEqual(http_service.response_for("POST", CLOSES, self.root, self.feeds, self.now)[0], 405)


if __name__ == "__main__":
    unittest.main()
