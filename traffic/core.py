"""Registry, event and immutable snapshot contracts for the road-report service."""
from __future__ import annotations

import hashlib
import contextlib
import fcntl
import json
import os
import re
import stat
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

MAX_BODY = 8 * 1024**2
MAX_STATE = 12 * 1024**2
MAX_EVENTS = 4_096
MAX_SOURCES = 64
MAX_EPOCH = 253_402_300_799
MIN_CHECK_SECONDS = 30
MAX_TTL_SECONDS = 7_200
MAX_DAILY_PUBLICATION_AGE = 36 * 3_600
CACHE_SECONDS = 60
STATE_FILE = "closures-v1.json"
_FEED_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
_EVENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}")
_ROAD_PUNCTUATION = " ._/-()’'–"
_TITLES = {"closure": "Straße gesperrt", "works": "Baustelle",
           "restriction": "Verkehrsbeschränkung", "incident": "Verkehrsmeldung"}
_DIRECTIONS = {"forward", "both", "unknown"}
_STATUSES = {"ready", "unavailable", "stale", "blocked"}


class DataError(ValueError):
    """The snapshot or feed does not satisfy the public contract."""


def json_bytes(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def epoch(value, *, optional=False) -> int:
    if type(value) is not int or not (0 if optional else 1) <= value <= MAX_EPOCH:
        raise DataError("invalid timestamp")
    return value


def coordinate(value, low: int, high: int) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise DataError("invalid coordinate")
    return float(value)


@dataclass(frozen=True)
class Bounds:
    west: float
    south: float
    east: float
    north: float

    @classmethod
    def from_values(cls, values, *, corridor=False) -> Bounds:
        if not isinstance(values, (tuple, list)) or len(values) != 4:
            raise DataError("invalid bounding box")
        west, south, east, north = (
            coordinate(value, -limit, limit) for value, limit in zip(values, (180, 90, 180, 90))
        )
        if west >= east or south >= north:
            raise DataError("invalid bounding box")
        # A tiny allowance is only for binary representation of decimal boundaries.
        if corridor and (east - west > 1 + 1e-12 or north - south > 1 + 1e-12):
            raise DataError("bounding box too wide")
        return cls(west, south, east, north)

    def contains(self, point) -> bool:
        lon, lat = point
        return self.west <= lon <= self.east and self.south <= lat <= self.north

    def overlaps(self, other: Bounds) -> bool:
        return (self.west <= other.east and other.west <= self.east
                and self.south <= other.north and other.south <= self.north)

    def intersects_geometry(self, points) -> bool:
        if any(self.contains(point) for point in points):
            return True
        return any(self._segment_intersects(start, end) for start, end in zip(points, points[1:]))

    def _segment_intersects(self, start, end) -> bool:
        # Liang–Barsky line clipping, including a segment touch on the boundary.
        a, b = 0.0, 1.0
        dx, dy = end[0] - start[0], end[1] - start[1]
        for p, q in ((-dx, start[0] - self.west), (dx, self.east - start[0]),
                     (-dy, start[1] - self.south), (dy, self.north - start[1])):
            if p == 0:
                if q < 0:
                    return False
                continue
            ratio = q / p
            if p < 0:
                a = max(a, ratio)
            else:
                b = min(b, ratio)
            if a > b:
                return False
        return True


def _text(value, maximum):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or not value.isprintable()):
        raise DataError("invalid public source metadata")
    return value.strip()


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise DataError("invalid source bound")
    return value


@dataclass(frozen=True)
class Feed:
    id: str
    url: str
    attribution: str
    license: str
    interval: int
    ttl: int
    enabled: bool
    approved: bool
    bounds: Bounds
    max_bytes: int
    representation_header: str | None
    max_publication_age: int
    cadence: str
    headers: tuple[tuple[str, str], ...]
    fingerprint: str

    @classmethod
    def from_entry(cls, source_id, entry):
        if not isinstance(source_id, str) or not _FEED_ID.fullmatch(source_id) or not isinstance(entry, dict):
            raise DataError("invalid fixed source")
        url = _text(entry.get("url"), 1024)
        try:
            target = urlsplit(url)
            host = target.hostname
            safe_url = (target.scheme == "https" and host and "." in host
                        and re.fullmatch(r"[a-z0-9.-]+", host) is not None
                        and target.username is None and target.password is None
                        and target.port in (None, 443) and not target.fragment
                        and not any(char.isspace() for char in url) and "\\" not in url)
        except ValueError:
            safe_url = False
        if not safe_url:
            raise DataError("fixed HTTPS source required")
        headers = entry.get("headers", {})
        if not isinstance(headers, dict) or any(
            not isinstance(key, str) or key.lower() not in ("accept", "accept-language", "user-agent", "accept-encoding", "digitraffic-user")
            for key in headers
        ):
            raise DataError("unsupported fixed source header")
        headers = tuple(sorted((key.lower(), _text(value, 256)) for key, value in headers.items()))
        if len(dict(headers)) != len(headers):
            raise DataError("duplicate fixed source header")
        if dict(headers).get("accept-encoding", "identity") not in ("gzip", "identity"):
            raise DataError("unsupported fixed transfer encoding")
        enabled, approved = entry.get("enabled", False), entry.get("approved")
        if type(enabled) is not bool or type(approved) is not bool:
            raise DataError("invalid source approval")
        interval = _integer(entry.get("interval"), MIN_CHECK_SECONDS, 86_400)
        ttl = _integer(entry.get("ttl"), MIN_CHECK_SECONDS, MAX_TTL_SECONDS)
        max_bytes = _integer(entry.get("max_bytes", MAX_BODY), 1, MAX_BODY)
        representation = entry.get("representation_header")
        if representation not in (None, "Last-Modified"):
            raise DataError("unknown source publication marker")
        cadence = entry.get("cadence", "live")
        if cadence not in ("live", "daily") or cadence == "daily" and approved:
            raise DataError("daily sources must remain warnings")
        publication_limit = MAX_DAILY_PUBLICATION_AGE if cadence == "daily" else MAX_TTL_SECONDS
        max_publication_age = _integer(entry.get("max_publication_age", ttl), MIN_CHECK_SECONDS, publication_limit)
        bounds = Bounds.from_values(entry.get("bbox"))
        attribution = _text(entry.get("attribution"), 256)
        license = _text(entry.get("license"), 256)
        policy = [source_id, url, attribution, license, interval, ttl, enabled, approved,
                  vars(bounds), max_bytes, representation, max_publication_age, cadence, headers]
        return cls(source_id, url, attribution, license, interval, ttl, enabled, approved,
                   bounds, max_bytes, representation, max_publication_age, cadence, headers,
                   hashlib.sha256(json_bytes(policy)).hexdigest())


def selected_feeds(registry, ids) -> dict[str, Feed]:
    if len(ids) > 16 or len(set(ids)) != len(ids):
        raise DataError("invalid source selection")
    feeds = {}
    for source_id in ids:
        if source_id not in registry:
            raise DataError("unknown source selection")
        feed = Feed.from_entry(source_id, registry[source_id])
        if not feed.enabled:
            raise DataError("source is disabled")
        feeds[source_id] = feed
    return feeds


def _public_road_label(value) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 80:
        return ""
    value = unicodedata.normalize("NFC", value)
    if (not value[0].isalnum() or re.search(r"\d{7,}", value)
            or not all(char.isalpha() or char in "0123456789" or char in _ROAD_PUNCTUATION
                       for char in value)):
        return ""
    return value.rstrip()


def normalize_events(raw, feed: Feed) -> list[dict]:
    if not isinstance(raw, list) or len(raw) > MAX_EVENTS:
        raise DataError("invalid or oversized event set")
    events, known_ids = [], set()
    for entry in raw:
        if not isinstance(entry, dict) or entry.get("source") != feed.id:
            raise DataError("unbound source event")
        native_id, kind, direction = entry.get("id"), entry.get("kind"), entry.get("direction")
        if (not isinstance(native_id, str) or not _EVENT_ID.fullmatch(native_id)
                or native_id in known_ids):
            raise DataError("invalid or duplicate source event id")
        known_ids.add(native_id)
        if not isinstance(kind, str) or kind not in _TITLES or not isinstance(direction, str) or direction not in _DIRECTIONS:
            raise DataError("invalid event classification")
        points = entry.get("geometry")
        if not isinstance(points, list) or not 1 <= len(points) <= 512:
            raise DataError("invalid event geometry")
        geometry = []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise DataError("invalid geometry point")
            lon, lat = coordinate(point[0], -180, 180), coordinate(point[1], -90, 90)
            if geometry and abs(lon - geometry[-1][0]) > 180:
                raise DataError("antimeridian line needs explicit splitting")
            geometry.append([lon, lat])
        if not feed.bounds.intersects_geometry(geometry):
            raise DataError("event is outside its registered source area")
        valid_from = epoch(entry.get("valid_from"), optional=True)
        valid_until = epoch(entry.get("valid_until"), optional=True)
        if valid_from and valid_until and valid_from >= valid_until:
            raise DataError("empty event validity interval")
        candidate = entry.get("hard")
        if type(candidate) is not bool:
            raise DataError("invalid hard-closure marker")
        possible = entry.get("possible_closure", False)
        if type(possible) is not bool:
            raise DataError("invalid possible-closure marker")
        event_status = entry.get("status")
        if event_status is not None and (event_status != "ongoing" or kind != "closure" or valid_until != 0 or not valid_from):
            raise DataError("invalid ongoing closure status")
        road = _public_road_label(entry.get("road"))
        hard = (candidate and kind == "closure" and direction in ("forward", "both") and bool(road)
                and any(point != geometry[0] for point in geometry[1:]) and bool(valid_from)
                and bool(valid_until or event_status == "ongoing" and direction == "both"))
        # Upstream free text, participant references and extra fields never reach state or HTTP.
        events.append({"id": native_id, "source": feed.id, "kind": kind, "direction": direction,
                       "geometry": geometry, "valid_from": valid_from, "valid_until": valid_until,
                       "hard": hard, "road": road, "title": _TITLES[kind],
                       **({"status": "ongoing"} if event_status == "ongoing" else {}),
                       **({"possible_closure": True} if possible else {})})
    return sorted(events, key=lambda event: event["id"])


def state_root(path: Path) -> Path:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise DataError("snapshot directory must be a physical absolute path")
    metadata = path.stat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o022:
        raise DataError("snapshot directory is not privately controlled")
    return path


def _unique_pairs(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise DataError("duplicate snapshot field")
        result[name] = value
    return result


def read_snapshot(root: Path) -> dict | None:
    try:
        fd = os.open(root / STATE_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as file:
        metadata = os.fstat(file.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o022 or metadata.st_size > MAX_STATE):
            raise DataError("invalid snapshot file")
        data = file.read(MAX_STATE + 1)
    if len(data) > MAX_STATE:
        raise DataError("oversized snapshot")
    try:
        snapshot = json.loads(data, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise DataError("unreadable snapshot") from None
    if (not isinstance(snapshot, dict) or type(snapshot.get("schema")) is not int or snapshot["schema"] != 1
            or not isinstance(snapshot.get("sources"), dict) or len(snapshot["sources"]) > MAX_SOURCES):
        raise DataError("unrecognized snapshot")
    epoch(snapshot.get("created_at"))
    return snapshot


def write_snapshot(root: Path, snapshot: dict) -> None:
    if len(snapshot["sources"]) > MAX_SOURCES:
        raise DataError("too many stored sources")
    payload = json_bytes(snapshot)
    if len(payload) > MAX_STATE:
        raise DataError("oversized snapshot")
    fd, path = tempfile.mkstemp(prefix=".closures-", dir=root)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, root / STATE_FILE)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.lexists(path):
            os.unlink(path)


@contextlib.contextmanager
def snapshot_lock(root: Path):
    """Lock only a short state transaction, never an upstream network call."""
    fd = os.open(root / ".state.lock", os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise DataError("unsafe snapshot lock")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def prune_snapshot(snapshot: dict, feeds: dict[str, Feed], now: int) -> int:
    """Physically remove expired events from the one current state in memory."""
    removed = 0
    for source_id, state in snapshot["sources"].items():
        feed = feeds.get(source_id)
        events = state.get("events", [])
        if not isinstance(events, list):
            raise DataError("invalid retained events")
        cutoff = state.get("fresh_until", 0)
        publication = state.get("published_at", 0)
        keep = (feed and state.get("policy") == feed.fingerprint and now < cutoff
                and (not publication or now < publication + feed.max_publication_age))
        retained = [e for e in events if keep and (not e.get("valid_until") or now < e["valid_until"])]
        removed += len(events) - len(retained)
        state["events"] = retained
        auxiliary = state.get("auxiliary")
        if isinstance(auxiliary, dict) and isinstance(auxiliary.get("proofs"), dict):
            current_ids = {e["id"].rsplit("-", 1)[0] for e in retained}
            selected = {key: value for key, value in auxiliary["proofs"].items() if key in current_ids}
            if selected != auxiliary["proofs"]:
                auxiliary["proofs"] = selected
                auxiliary["status"] = "stale"
        if not keep and state.get("status") == "ready":
            state["status"] = "stale"
    return removed


def expire_state(root: Path, feeds: dict[str, Feed], now: int) -> int:
    root = state_root(root)
    epoch(now)
    with snapshot_lock(root):
        # A killed writer can leave one temporary body. It is not a generation
        # or backup and must disappear on the next maintenance tick.
        for path in root.glob(".closures-*"):
            metadata = path.lstat()
            if stat.S_ISREG(metadata.st_mode) and metadata.st_uid == os.getuid():
                path.unlink()
        try:
            snapshot = read_snapshot(root)
            if snapshot is None:
                return 0
            if snapshot["created_at"] > now:
                raise DataError("snapshot from future")
            removed = prune_snapshot(snapshot, feeds, now)
        except (DataError, KeyError, TypeError, ValueError):
            # Corrupt state is discarded without retaining an event archive.
            (root / STATE_FILE).unlink(missing_ok=True)
            return 0
        if removed:
            snapshot["created_at"] = now
            write_snapshot(root, snapshot)
        return removed


def empty_response(now: int) -> dict:
    return {"schema": 1, "as_of": now, "valid_until": now, "complete": False, "sources": [], "events": []}


def _state_times(state, feed, now):
    if not isinstance(state, dict) or state.get("policy") != feed.fingerprint:
        return "missing", 0, 0, 0, 0
    if not isinstance(state.get("status"), str) or state["status"] not in _STATUSES:
        raise DataError("invalid source state")
    checked = epoch(state.get("checked_at"), optional=True)
    until = epoch(state.get("fresh_until"), optional=True)
    published = epoch(state.get("published_at"), optional=True)
    if (until and not checked or published and not checked or checked > now or published > checked
            or until > checked + feed.ttl or published and until > published + feed.max_publication_age):
        raise DataError("invalid source freshness binding")
    if not checked or not until:
        return state["status"] if state["status"] != "ready" else "missing", checked, until, published, 0
    if until <= now:
        return "blocked" if state["status"] == "blocked" else "stale", checked, until, published, 0
    return state["status"], checked, until, published, until


def corridor_snapshot(snapshot: dict, feeds: dict[str, Feed], corridor: Bounds, now: int) -> dict:
    result = empty_response(now)
    deadlines = []
    for source_id, feed in sorted(feeds.items()):
        if not feed.bounds.overlaps(corridor):
            continue
        state = snapshot["sources"].get(source_id)
        status, checked, until, published, valid_hint_until = _state_times(state, feed, now)
        source = {"id": source_id, "checked_at": checked, "fresh_until": until,
                  "attribution": feed.attribution, "license": feed.license, "status": status,
                  "cadence": feed.cadence}
        if published:
            source["published_at"] = published
        result["sources"].append(source)
        if not valid_hint_until:
            continue
        deadlines.append(valid_hint_until)
        for event in normalize_events(state.get("events"), feed):
            if not corridor.intersects_geometry(event["geometry"]):
                continue
            start, end = event["valid_from"], event["valid_until"]
            if end and end <= now:
                continue
            if start and start > now:
                deadlines.append(start)
                continue
            if end:
                deadlines.append(end)
            event["hard"] = event["hard"] and feed.approved and status == "ready" and bool(published)
            # Clients bind a positive event to the source/snapshot expiry as well.
            result["events"].append(event)
    if deadlines:
        result["valid_until"] = min(now + CACHE_SECONDS, *deadlines)
    return result
