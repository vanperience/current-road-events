"""Independent physical expiry; no network, event logs, history or backups."""
import argparse
import signal
import time
from pathlib import Path

from .core import DataError, expire_state, selected_feeds, state_root


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state-dir", type=Path, required=True)
    cli.add_argument("--source", action="append", required=True)
    cli.add_argument("--once", action="store_true")
    args = cli.parse_args(argv)
    from .feeds import FEEDS
    try:
        root = state_root(args.state_dir)
        feeds = selected_feeds(FEEDS, args.source)
    except (DataError, OSError):
        return 78
    running = True

    def stop(_signal, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while running:
        try:
            expire_state(root, feeds, int(time.time()))
        except (DataError, OSError):
            # Report only a fixed error category. The service manager restarts.
            print('{"error":"expiry_storage_failure"}', flush=True)
            return 78
        if args.once:
            break
        time.sleep(0.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
