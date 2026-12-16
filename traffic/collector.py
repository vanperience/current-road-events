"""One bounded traffic collection. Never starts a schedule or an HTTP server."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import re
import signal
import ssl
import stat
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

from .core import (
    DataError, Feed, epoch, json_bytes, normalize_events, read_snapshot, selected_feeds,
    state_root, write_snapshot, snapshot_lock, prune_snapshot,
)

LOCK_FILE = ".collect.lock"
BLOCKED_CODES = {401, 403, 429}
NETWORK_SECONDS = 12
RUN_SECONDS = 90
# A single failed fetch is normal for public sources; only a run of failures
# of the same source, or any access stop, fails the systemd unit.
FAILURE_ALARM = 3
CHUNK = 65_536


class Busy(DataError):
    """Owner already running another collection."""


class Blocked(DataError):
    """Access restriction or rate limit. Leave the source on hold."""


class Stale(DataError):
    """Response could not establish a newer/fresh publication."""


class Deadline(DataError):
    """Bounded collection ending without partial publication."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


@dataclass(frozen=True)
class Download:
    data: bytes
    age: int = 0
    representation_at: int | None = None
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    transfer_bytes: int | None = None
    auxiliary: dict | None = None


def _header(headers, name):
    values = headers.get_all(name, [])
    if len(values) > 1:
        raise DataError("duplicate HTTP metadata")
    return values[0].strip() if values else None


def _http_integer(value):
    if re.fullmatch(r"[0-9]{1,14}", value) is None:
        raise DataError("invalid HTTP numeric metadata")
    return int(value)


def _validators(headers):
    etag, modified = _header(headers, "ETag"), _header(headers, "Last-Modified")
    if etag is not None and (len(etag) > 256 or re.fullmatch(r'(?:W/)?"[\x21\x23-\x7e]*"', etag) is None):
        raise DataError("invalid HTTP validator")
    if modified is not None:
        try:
            stamp = parsedate_to_datetime(modified)
            if len(modified) > 64 or stamp.utcoffset() is None or any(ord(c) < 32 or ord(c) > 126 for c in modified):
                raise ValueError
            epoch(int(stamp.timestamp()))
        except (ValueError, OverflowError, TypeError):
            raise DataError("invalid HTTP validator") from None
    return etag, modified


def read_response(response, feed: Feed, *, deadline: float, monotonic=time.monotonic) -> Download:
    if response.status in BLOCKED_CODES:
        raise Blocked("provider access stopped")
    if response.status == 304:
        etag, modified = _validators(response.headers)
        age_text = _header(response.headers, "Age")
        age = _http_integer(age_text) if age_text is not None else 0
        if age >= feed.ttl or _header(response.headers, "Content-Range") is not None:
            raise Stale("invalid cached revalidation")
        marker = int(parsedate_to_datetime(modified).timestamp()) if modified and feed.representation_header else None
        return Download(b"", age, marker, etag, modified, True, 0)
    if response.status != 200 or _header(response.headers, "Content-Range") is not None:
        raise DataError("incomplete or unsuccessful source response")
    length = _header(response.headers, "Content-Length")
    transfer = _header(response.headers, "Transfer-Encoding")
    if length is None and (transfer is None or transfer.lower() != "chunked") or length is not None and transfer:
        raise DataError("ambiguous response framing")
    expected = _http_integer(length) if length is not None else None
    if expected is not None and not 0 < expected <= feed.max_bytes:
        raise DataError("empty or oversized source transport")
    age_text = _header(response.headers, "Age")
    age = _http_integer(age_text) if age_text is not None else 0
    if age >= feed.ttl:
        raise Stale("HTTP cache age exceeds TTL")
    encoding = (_header(response.headers, "Content-Encoding") or "identity").lower()
    if encoding not in ("identity", "gzip") or (
        encoding == "gzip" and dict(feed.headers).get("accept-encoding") != "gzip"
    ):
        raise DataError("unapproved source encoding")
    raw = bytearray()
    while True:
        if monotonic() >= deadline:
            raise DataError("source transport deadline")
        block = response.read1(min(CHUNK, feed.max_bytes + 1 - len(raw)))
        if not block:
            break
        raw.extend(block)
        if len(raw) > feed.max_bytes:
            raise DataError("oversized source transport")
    if monotonic() >= deadline:
        raise DataError("source transport deadline")
    if not raw or expected is not None and expected != len(raw):
        raise DataError("partial or empty source transport")
    if encoding == "gzip":
        try:
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            body = decoder.decompress(raw, feed.max_bytes + 1)
        except zlib.error:
            raise DataError("invalid gzip stream") from None
        if not decoder.eof or decoder.unused_data or len(body) > feed.max_bytes:
            raise DataError("incomplete or oversized gzip stream")
    else:
        body = bytes(raw)
    if not body:
        raise DataError("empty source transport")
    marker = None
    if feed.representation_header:
        value = _header(response.headers, feed.representation_header)
        try:
            stamp = parsedate_to_datetime(value) if value else None
            if stamp is None or stamp.utcoffset() is None:
                raise ValueError
            marker = epoch(int(stamp.timestamp()))
        except (ValueError, OverflowError, TypeError):
            raise DataError("missing or invalid source publication header") from None
    etag, modified = _validators(response.headers)
    return Download(body, age, marker, etag, modified, False, len(raw))


def fetch_single(feed: Feed, prior=None) -> Download:
    headers = {"Accept-Encoding": "identity", "User-Agent": "Vanperience-Traffic/1.0"}
    headers.update({key.title(): value for key, value in feed.headers})
    prior = prior or {}
    now = int(time.time())
    # A full body is required after failures, policy changes and periodically,
    # even if a provider keeps returning a validator indefinitely.
    reconcile = 86_400 if feed.cadence == "daily" else 3_600
    full_checked = prior.get("full_checked_at", 0)
    if prior.get("status") == "ready" and 0 <= now - full_checked < reconcile:
        if prior.get("etag"):
            headers["If-None-Match"] = prior["etag"]
        elif prior.get("last_modified"):
            headers["If-Modified-Since"] = prior["last_modified"]
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    request = urllib.request.Request(feed.url, headers=headers, method="GET")
    deadline = time.monotonic() + NETWORK_SECONDS
    try:
        with opener.open(request, timeout=NETWORK_SECONDS) as response:
            if response.geturl() != feed.url:
                raise DataError("unexpected source URL")
            return read_response(response, feed, deadline=deadline)
    except urllib.error.HTTPError as error:
        if error.code in BLOCKED_CODES:
            raise Blocked("provider access stopped") from None
        if error.code == 304 and ("If-None-Match" in headers or "If-Modified-Since" in headers):
            return read_response(error, feed, deadline=deadline)
        raise DataError("upstream HTTP failure") from None
    except (OSError, http.client.HTTPException):
        raise DataError("upstream transport failure") from None


def fetch(feed: Feed, prior=None) -> Download:
    if feed.id == "fi-traffic-announcements":
        from .finland_references import download
        return download(feed, prior or {}, fetch_single)
    return fetch_single(feed, prior)


@contextlib.contextmanager
def collector_lock(root: Path):
    fd = os.open(root / LOCK_FILE, os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
            raise DataError("unsafe collection lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy("collector already active") from None
        yield
    finally:
        os.close(fd)


def _success(feed, wire, now, prior, parse, published_at):
    if wire.not_modified:
        if (prior.get("status") != "ready" or not prior.get("body_digest")
                or not prior.get("full_checked_at") or not (prior.get("etag") or prior.get("last_modified"))):
            raise DataError("unbound HTTP revalidation")
        if (wire.etag and wire.etag != prior.get("etag")
                or wire.last_modified and wire.last_modified != prior.get("last_modified")):
            raise Stale("HTTP revalidation changed generation")
        marker = prior.get("published_at", 0)
        if wire.representation_at is not None and wire.representation_at != marker:
            raise Stale("HTTP revalidation changed publication")
        until = min(now + feed.ttl - wire.age,
                    marker + feed.max_publication_age if marker else prior.get("fresh_until", 0))
        if not marker or marker > now or until <= now:
            raise Stale("HTTP revalidation cannot refresh unknown or expired publication")
        normalize_events(prior.get("events"), feed)
        return {**prior, "attempted_at": now, "checked_at": now, "fresh_until": until,
                "last_http_status": 304, "last_transfer_bytes": wire.transfer_bytes or 0,
                **({"auxiliary": wire.auxiliary} if wire.auxiliary is not None else {})}
    if feed.representation_header:
        marker = epoch(wire.representation_at)
        if marker > now or marker + feed.max_publication_age <= now:
            raise Stale("source publication out of range")
        items = parse(feed.id, wire.data, now, representation_at=marker)
    else:
        marker = published_at(feed.id, wire.data, now) if published_at else None
        if marker is not None:
            marker = epoch(marker)
            if marker > now or marker + feed.max_publication_age <= now:
                raise Stale("source publication out of range")
        items = parse(feed.id, wire.data, now, **({"supplement": wire.auxiliary["proofs"]} if wire.auxiliary is not None else {}))
    events = normalize_events(items, feed)
    digest = hashlib.sha256(json_bytes(events)).hexdigest()
    body_digest = hashlib.sha256(wire.data).hexdigest()
    epoch(wire.age, optional=True)
    prior_marker = prior.get("published_at", 0)
    prior_body = prior.get("body_digest")
    # Fintraffic's default active-window endpoint drops old/ended rows as
    # wall time advances, while dataUpdatedTime correctly remains unchanged.
    # Permit byte drift only when every current normalized routing field is
    # identical. New/changed live events still need a newer publication.
    same_current_fi = (feed.id == 'fi-traffic-announcements' and events == [e for e in prior.get('events', [])
                       if not e.get('valid_until') or now < e['valid_until']])
    if marker is not None and (prior_marker > marker
            or prior_marker == marker and prior_body != body_digest and not same_current_fi):
        raise Stale("source publication regressed or changed under same generation")
    if marker is None and prior_marker:
        raise Stale("source lost established publication binding")
    content_since = (
        min(prior.get("content_since", now), now - wire.age)
        if prior.get("event_digest") == digest and marker is None else now - wire.age
    )
    if marker is None:
        until = content_since + feed.ttl
    else:
        until = min(now + feed.ttl - wire.age, marker + feed.max_publication_age)
    if until <= now:
        raise Stale("source freshness expired")
    previous = {e["id"]: e for e in prior.get("events", [])}
    current = {e["id"]: e for e in events}
    generation_changed = marker != prior_marker or body_digest != prior_body
    return {"policy": feed.fingerprint, "status": "ready", "attempted_at": now, "checked_at": now,
            "fresh_until": until, "published_at": marker or 0, "content_since": content_since,
            "event_digest": digest, "body_digest": body_digest, "events": events,
            "etag": wire.etag, "last_modified": wire.last_modified, "full_checked_at": now,
            "first_observed_at": now if generation_changed else prior.get("first_observed_at", now),
            "last_http_status": 200,
            "last_transfer_bytes": wire.transfer_bytes if wire.transfer_bytes is not None else len(wire.data),
            **({"auxiliary": wire.auxiliary} if wire.auxiliary is not None else {}),
            "delta": {"added": len(current.keys() - previous.keys()),
                      "withdrawn": len(previous.keys() - current.keys()),
                      "changed": sum(current[k] != previous[k] for k in current.keys() & previous.keys())}}


def _failed(feed, prior, now, status):
    if not prior:
        prior = {"policy": feed.fingerprint, "checked_at": 0, "fresh_until": 0, "published_at": 0, "events": []}
    failures = prior.get("failures", 0)
    if type(failures) is not int or failures < 0:
        failures = 0
    return {**prior, "status": status, "attempted_at": now, "failures": failures + 1}


def exit_status(report: dict) -> int:
    """69 for access stops and for repeated failures of one source, else 0."""
    if any(state in ("blocked", "held") for state in report["sources"].values()):
        return 69
    failures = report.get("failures", {})
    return 69 if any(failures.get(source_id, FAILURE_ALARM) >= FAILURE_ALARM
                     for source_id, state in report["sources"].items()
                     if state in ("stale", "unavailable")) else 0


def collect(root: Path, feeds: dict[str, Feed], parse, *, download=None, published_at=None, clock=time.time, control_dir=None) -> dict:
    root = state_root(root)
    if control_dir is not None:
        control_dir = state_root(control_dir)
        if control_dir == root:
            raise DataError('access holds need a separate persistent directory')
    from . import controls
    with collector_lock(root):
        with snapshot_lock(root):
            stored = read_snapshot(root)
        beginning = epoch(int(clock()))
        if stored and stored["created_at"] > beginning:
            raise DataError("system time predates stored snapshot")
        states = dict(stored["sources"]) if stored else {}
        results = {}
        failures = {}
        dirty = False
        for source_id, feed in sorted(feeds.items()):
            old = states.get(source_id)
            persistent_hold = control_dir is not None and controls.held(control_dir, source_id)
            if persistent_hold or isinstance(old, dict) and old.get("status") == "blocked":
                # Changing approval, TTL, or restarting the process cannot clear an access hold.
                if control_dir is not None:
                    controls.hold(control_dir, source_id)
                if persistent_hold and (not isinstance(old, dict) or old.get('status') != 'blocked'):
                    prior = old if isinstance(old, dict) and old.get('policy') == feed.fingerprint else {}
                    states[source_id] = _failed(feed, prior, epoch(int(clock())), 'blocked')
                    dirty = True
                results[source_id] = "held"
                continue
            prior = old if isinstance(old, dict) and old.get("policy") == feed.fingerprint else {}
            now = epoch(int(clock()))
            if prior and now < epoch(prior.get("attempted_at")) + feed.interval:
                results[source_id] = "not_due"
                continue
            try:
                wire = fetch(feed, prior) if download is None else download(feed)
                now = epoch(int(clock()))
                if now < beginning:
                    raise Deadline("system clock regressed")
                states[source_id] = _success(feed, wire, now, prior, parse, published_at)
                status = "ready"
            except Blocked:
                if control_dir is not None:
                    controls.hold(control_dir, source_id)
                status = "blocked"
                states[source_id] = _failed(feed, prior, epoch(int(clock())), status)
            except Stale:
                status = "stale"
                states[source_id] = _failed(feed, prior, epoch(int(clock())), status)
            except Deadline:
                # A cancelled or overlong job never advances its generation.
                raise
            except Exception:
                # Parser internals and provider exceptions are never journaled.
                status = "unavailable"
                states[source_id] = _failed(feed, prior, epoch(int(clock())), status)
            dirty = True
            results[source_id] = status
            if status in ("stale", "unavailable"):
                failures[source_id] = states[source_id]["failures"]
            if status == "blocked":
                break
        if dirty:
            finished = epoch(int(clock()))
            if finished < beginning:
                raise Deadline("system clock regressed")
            with snapshot_lock(root):
                snapshot = {"schema": 1, "created_at": finished, "sources": states}
                prune_snapshot(snapshot, feeds, finished)
                write_snapshot(root, snapshot)
        return {"published": dirty, "sources": results, **({"failures": failures} if failures else {})}


def _abort(_signal, _frame):
    raise Deadline("one-shot process interrupted")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state-dir", type=Path, required=True)
    cli.add_argument("--control-dir", type=Path, required=True, help="private persistent provider-hold directory; no event data")
    cli.add_argument("--source", action="append", required=True, help="an explicitly enabled source id; repeat as needed")
    args = cli.parse_args(argv)
    from . import feeds as adapters

    signal.signal(signal.SIGTERM, _abort)
    signal.signal(signal.SIGINT, _abort)
    signal.signal(signal.SIGALRM, _abort)
    signal.setitimer(signal.ITIMER_REAL, RUN_SECONDS)
    try:
        report = collect(args.state_dir, selected_feeds(adapters.FEEDS, args.source), adapters.parse,
                         published_at=getattr(adapters, "published_at", None), control_dir=args.control_dir)
    except Busy:
        print(json.dumps({"error": "collector_busy"}))
        return 75
    except Deadline:
        print(json.dumps({"error": "collector_aborted"}))
        return 124
    except (DataError, OSError):
        print(json.dumps({"error": "collector_input_or_storage"}))
        return 78
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(report, sort_keys=True))
    return exit_status(report)


if __name__ == "__main__":
    raise SystemExit(main())
