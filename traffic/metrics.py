"""Anonymous current health counters; never emits event IDs or geometries."""
import argparse
import json
import time
from pathlib import Path

from .core import DataError, _state_times, read_snapshot, selected_feeds, state_root


def metrics(snapshot, feeds, now):
    result = {"as_of": now, "complete": False, "sources": []}
    for source_id, feed in sorted(feeds.items()):
        state = snapshot["sources"].get(source_id, {}) if snapshot else {}
        status, checked, until, published, valid = _state_times(state, feed, now)
        events = state.get("events", []) if valid else []
        first_seen = state.get("first_observed_at", 0)
        result["sources"].append({
            "source": source_id, "cadence": feed.cadence, "status": status,
            "published_at": published, "checked_at": checked, "fresh_until": until,
            "publication_age_s": now - published if published else None,
            "observed_publication_lag_s": first_seen - published if first_seen and published else None,
            "current_events": len(events), "last_http_status": state.get("last_http_status"),
            "last_transfer_bytes": state.get("last_transfer_bytes", 0),
            "last_generation_counts": state.get("delta", {}),
        })
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state-dir", type=Path, required=True)
    cli.add_argument("--source", action="append", required=True)
    args = cli.parse_args(argv)
    from .feeds import FEEDS
    try:
        feeds = selected_feeds(FEEDS, args.source)
        result = metrics(read_snapshot(state_root(args.state_dir)), feeds, int(time.time()))
    except (DataError, OSError):
        print('{"error":"state_unavailable"}')
        return 78
    print(json.dumps(result, sort_keys=True))
    return 0 if all(s["status"] == "ready" for s in result["sources"]) else 69


if __name__ == "__main__":
    raise SystemExit(main())
