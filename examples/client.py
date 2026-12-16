"""Minimal anonymous current-state client. Prints counts, never road events."""
import argparse
import json
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen


class CurrentState:
    def __init__(self):
        self.clear()

    def clear(self):
        self.events = []
        self.expires_at = 0

    def replace(self, payload, now):
        self.clear()
        if payload.get("schema") != 1 or type(payload.get("valid_until")) is not int:
            raise ValueError("unsupported response")
        deadline = payload["valid_until"]
        if deadline <= now or deadline > now + 60:
            return
        sources = {s["id"]: s for s in payload["sources"]}
        accepted = []
        for event in payload["events"]:
            s = sources.get(event["source"], {})
            if s.get("cadence") == "daily":
                continue
            expiry = min(deadline, s.get("fresh_until", 0), event.get("valid_until") or deadline)
            if expiry <= now or event.get("valid_from", 0) > now:
                continue
            warning = event.get("kind") == "closure" or event.get("possible_closure") is True
            if warning:
                accepted.append((event, expiry))
        self.events = accepted
        self.expires_at = deadline

    def current(self, now):
        self.events = [(event, end) for event, end in self.events if now < end]
        return [event for event, _end in self.events]


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url", default="http://127.0.0.1:8123")
    cli.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("W", "S", "E", "N"))
    args = cli.parse_args(argv)
    target = urlsplit(args.base_url)
    if (target.username or target.password or target.query or target.fragment
            or target.path not in ("", "/") or not (target.scheme == "https"
            or target.scheme == "http" and target.hostname in ("localhost", "127.0.0.1"))):
        cli.error("use HTTPS, or HTTP on localhost, without credentials")
    url = args.base_url.rstrip('/') + '/v1/navigation/traffic/closures?' + urlencode(dict(zip(('west', 'south', 'east', 'north'), args.bbox)))
    state = CurrentState()
    try:
        with urlopen(url, timeout=5) as response:
            body = response.read(12 * 1024**2 + 1)
        if len(body) > 12 * 1024**2:
            raise ValueError("response too large")
        state.replace(json.loads(body), int(time.time()))
    except Exception:
        state.clear()
        print('{"status":"unknown","warnings":0}')
        return 1
    print(json.dumps({"status": "partial" if state.expires_at > time.time() else "unknown",
                      "warnings": len(state.current(int(time.time())))}))
    # No disk cache. Integrators clear on errors and replace on every response.
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
