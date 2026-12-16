"""Bounded volatile request limits. No addresses, routes or client logs persist."""
from collections import OrderedDict
import hashlib
import ipaddress
import os
import time

CLIENT_HEADER = 'X-Traffic-Peer'


class RateLimit:
    def __init__(self, *, rate=2.0, burst=6, total_rate=100.0, total_burst=600,
                 maximum=8192, ttl=10.0, clock=time.monotonic):
        self.rate, self.burst = rate, burst
        self.total_rate, self.total_burst = total_rate, total_burst
        self.maximum, self.ttl, self.clock = maximum, ttl, clock
        self.clients = OrderedDict()
        self.secret = os.urandom(16)
        self.total = (float(total_burst), clock())

    @staticmethod
    def _take(bucket, rate, capacity, now):
        tokens, previous = bucket
        tokens = min(float(capacity), tokens + max(0, now - previous) * rate)
        allowed = tokens >= 1
        return allowed, (tokens - 1 if allowed else tokens, now)

    def prune(self, now=None):
        """Physically drop peer hashes idle for ttl seconds; no tokens change."""
        now = self.clock() if now is None else now
        while self.clients and next(iter(self.clients.values()))[1] + self.ttl <= now:
            self.clients.popitem(last=False)

    def allow(self, value):
        now = self.clock()
        self.prune(now)
        try:
            address = str(ipaddress.ip_address(value)) if isinstance(value, str) and len(value) <= 64 else 'anonymous'
        except ValueError:
            address = 'anonymous'
        key = hashlib.blake2s(address.encode(), key=self.secret, digest_size=16).digest()
        bucket = self.clients.pop(key, None)
        if bucket is None:
            if len(self.clients) >= self.maximum:
                return False
            bucket = (float(self.burst), now)
        allowed, bucket = self._take(bucket, self.rate, self.burst, now)
        self.clients[key] = bucket
        if not allowed:
            return False
        allowed, self.total = self._take(self.total, self.total_rate, self.total_burst, now)
        return allowed
