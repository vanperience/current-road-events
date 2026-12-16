"""Loopback HTTP reader. Never fetches or refreshes an upstream source."""
from __future__ import annotations

import argparse
import re
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from .rate_limit import RateLimit, CLIENT_HEADER

from .core import (
    Bounds, DataError, corridor_snapshot, empty_response, epoch, json_bytes, read_snapshot,
    selected_feeds, state_root,
)

PATH = "/v1/navigation/traffic/closures"
_KEYS = ("west", "south", "east", "north")
_DECIMAL = re.compile(r"[+-]?[0-9]{1,3}(?:\.[0-9]{1,15})?")


def parse_corridor(query: str) -> Bounds:
    try:
        fields = parse_qsl(query, strict_parsing=True, max_num_fields=4, encoding="ascii", errors="strict")
    except (ValueError, UnicodeError):
        raise DataError("invalid corridor") from None
    values = dict(fields)
    if len(fields) != 4 or set(values) != set(_KEYS) or any(
        _DECIMAL.fullmatch(value) is None for value in values.values()
    ):
        raise DataError("invalid corridor")
    return Bounds.from_values([float(values[key]) for key in _KEYS], corridor=True)


def response_for(method: str, target: str, root: Path, feeds, now: int) -> tuple[int, dict]:
    epoch(now)
    if method != "GET":
        return 405, {"error": "method_not_allowed"}
    if (len(target) > 512 or not target.startswith("/") or target.startswith("//")
            or any(ord(char) < 33 or ord(char) > 126 for char in target)):
        return 400, {"error": "invalid_request"}
    try:
        parts = urlsplit(target)
    except ValueError:
        return 400, {"error": "invalid_request"}
    if parts.scheme or parts.netloc or parts.fragment:
        return 400, {"error": "invalid_request"}
    if parts.path != PATH:
        return 404, {"error": "not_found"}
    try:
        corridor = parse_corridor(parts.query)
    except DataError:
        return 400, {"error": "invalid_bbox"}
    try:
        snapshot = read_snapshot(state_root(root))
        if snapshot is None or snapshot["created_at"] > now:
            raise DataError("snapshot unavailable")
        return 200, corridor_snapshot(snapshot, feeds, corridor, now)
    except (DataError, OSError):
        return 503, {**empty_response(now), "error": "snapshot_unavailable"}


class _Reader(HTTPServer):
    def __init__(self, *args, **kwargs):
        self.request_limit = RateLimit()
        super().__init__(*args, **kwargs)

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(3)
        return client, address

    def service_actions(self):
        # Called by serve_forever on every poll, so idle peer hashes expire
        # without another request. Same thread as the handler: no race.
        try:
            self.request_limit.prune()
        except Exception:
            pass

    def handle_error(self, _request, _client_address):
        # BaseServer would write the peer address to stderr.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "Vanperience-Traffic"
    sys_version = ""

    def log_message(self, _format, *_args):
        # No client address, URI, coordinates, user agent or body in any path.
        pass

    def _emit(self, status, value, *, body=True):
        self.close_connection = True
        payload = json_bytes(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(payload)))
        if status == 405:
            self.send_header("Allow", "GET")
        if status == 429:
            self.send_header("Retry-After", "1")
        self.end_headers()
        if body:
            try:
                self.wfile.write(payload)
            except (OSError, TimeoutError):
                pass

    def do_GET(self):
        if not self.server.request_limit.allow(self.headers.get(CLIENT_HEADER)):
            self._emit(429, {"error": "request_rate_limited"})
            return
        status, value = response_for("GET", self.path, self.server.state_dir, self.server.feeds, int(time.time()))
        self._emit(status, value)

    def send_error(self, code, message=None, explain=None):
        # Do not echo malformed requests or method text from the stdlib handler.
        body = getattr(self, "command", "") != "HEAD"
        status = 405 if code == 501 else code
        self._emit(status, {"error": "method_not_allowed" if status == 405 else "invalid_request"}, body=body)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state-dir", type=Path, required=True)
    cli.add_argument("--port", type=int, default=8123)
    cli.add_argument("--source", action="append", required=True, help="an explicitly enabled source id; repeat as needed")
    args = cli.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        cli.error("use an unprivileged loopback port")
    from . import feeds as adapters
    try:
        root = state_root(args.state_dir)
        feeds = selected_feeds(adapters.FEEDS, args.source)
    except (DataError, OSError):
        cli.error("invalid private snapshot directory or source selection")
    with _Reader(("127.0.0.1", args.port), Handler) as server:
        server.state_dir, server.feeds = root, feeds
        server.serve_forever()


if __name__ == "__main__":
    main()
