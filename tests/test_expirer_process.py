"""Exercise the real independent expiry process with an invented short event."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from traffic.core import Feed, STATE_FILE, normalize_events, write_snapshot
from traffic.feeds import FEEDS


class ExpiryProcessTest(unittest.TestCase):
    def test_running_process_physically_deletes_after_end_and_restart_keeps_it_gone(self):
        with tempfile.TemporaryDirectory(prefix='synthetic-expiry-') as name:
            root = Path(name).resolve()
            feed = Feed.from_entry('de-be-berlin', FEEDS['de-be-berlin'])
            now = int(time.time())
            end = now + 2
            row = {'id': 'synthetic-expiry-only', 'source': feed.id, 'kind': 'closure',
                   'direction': 'unknown', 'geometry': [[13.4, 52.5]], 'road': 'Example Road',
                   'hard': False, 'valid_from': now - 1, 'valid_until': end}
            write_snapshot(root, {'schema': 1, 'created_at': now, 'sources': {feed.id: {
                'policy': feed.fingerprint, 'status': 'ready', 'checked_at': now,
                'published_at': now, 'fresh_until': now + 60,
                'events': normalize_events([row], feed)}}})
            command = [sys.executable, '-B', '-m', 'traffic.expirer', '--state-dir', str(root), '--source', feed.id]
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    state = json.loads((root / STATE_FILE).read_bytes())
                    if not state['sources'][feed.id]['events']:
                        break
                    time.sleep(0.1)
                else:
                    self.fail('expiry daemon did not physically remove synthetic event')
                self.assertLessEqual(time.time() - end, 1.5)
                self.assertNotIn(b'synthetic-expiry-only', (root / STATE_FILE).read_bytes())
            finally:
                process.terminate()
                out, errors = process.communicate(timeout=3)
            self.assertEqual((out, errors, process.returncode), (b'', b'', 0))
            restart = subprocess.run(command + ['--once'], capture_output=True, timeout=3)
            self.assertEqual(restart.returncode, 0)
            self.assertNotIn(b'synthetic-expiry-only', (root / STATE_FILE).read_bytes())
