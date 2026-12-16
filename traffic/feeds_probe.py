"""One-shot, bounded, no-redirect audit of licensed public feeds."""

import argparse
import collections
from datetime import datetime, timezone
import hashlib
import json
import time

from .feeds import FEEDS, parse, published_at
from .core import Feed, normalize_events
from .collector import fetch


def probe(source, *, daily_preview=False):
    spec = FEEDS[source]
    if not spec['enabled'] and not (daily_preview and spec.get('cadence') == 'daily'):
        raise ValueError('disabled feed is out of probe scope')
    feed = Feed.from_entry(source, spec)
    started = time.monotonic()
    wire = fetch(feed)
    data = wire.data
    fetched = datetime.now(timezone.utc)
    now = int(fetched.timestamp())
    stamp = wire.representation_at
    events = normalize_events(parse(source, data, now, representation_at=stamp,
                                   **({'supplement': wire.auxiliary['proofs']} if wire.auxiliary is not None else {})), feed)
    publication = stamp or published_at(source, data, now)
    active = [e for e in events if (not e['valid_from'] or e['valid_from'] <= now)
              and (not e['valid_until'] or now < e['valid_until'])]
    return {'source': source, 'url': spec['url'], 'license': spec['license'], 'attribution': spec['attribution'],
            'fetched_at': fetched.isoformat(), 'cadence': feed.cadence, 'live_enabled': feed.enabled,
            'last_modified': wire.last_modified, 'publication_epoch': publication,
            'observed_publication_lag_s': now - publication if publication else None,
            'fetch_and_parse_seconds': round(time.monotonic() - started, 4),
            'transfer_bytes': wire.transfer_bytes,
            'raw_bytes': len(data), 'raw_sha256': hashlib.sha256(data).hexdigest(),
            'normalized_events': len(events), 'kinds': dict(collections.Counter(e['kind'] for e in events)),
            'active_events': len(active), 'active_kinds': dict(collections.Counter(e['kind'] for e in active)),
            'possible_closures': sum(e.get('possible_closure', False) for e in active),
            'hard_candidates': sum(e['hard'] for e in active)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', nargs='*', choices=list(FEEDS))
    parser.add_argument('--daily-preview', action='store_true', help='explicit separate daily-source diagnostic only')
    opts = parser.parse_args()
    sources = opts.sources or [source for source, spec in FEEDS.items() if spec['enabled']]
    result = []
    for source in sources:
        try:
            result.append(probe(source, daily_preview=opts.daily_preview))
        except Exception as exc:
            result.append({'source': source, 'error_type': type(exc).__name__})
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(1 if any('error_type' in row for row in result) else 0)


if __name__ == '__main__':
    main()
