"""Slow password guessing to a crawl.

Five wrong passwords for one address within a quarter of an hour, and that
address is refused -- right password or wrong -- until the quarter hour is
over. Counted per address whether or not it has an account, so a refusal
never says which addresses exist. The count lives in this process: enough
for one API behind one proxy, which is how this is deployed.

The price of counting per address: someone who knows an address can keep its
owner locked out by guessing wrong on purpose. Single sign-on is not affected.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

MAX_FAILURES = 5
WINDOW_SECONDS = 15 * 60
MAX_TRACKED = 10_000  # addresses remembered before the expired ones are swept out
MAX_ADDRESS_CHARS = 320  # the longest an email address can be


class LoginGuard:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _recent(self, email: str) -> list[float]:
        since = self.clock() - WINDOW_SECONDS
        kept = [at for at in self._failures.get(email, []) if at > since]
        if kept:
            self._failures[email] = kept
        else:
            self._failures.pop(email, None)
        return kept

    def enter(self, email: str) -> int:
        """Count an attempt and say how long this address must wait; 0 when
        it may try. Counted before the password is checked, under one lock:
        attempts sent together are each counted, not all let through."""
        with self._lock:
            recent = self._recent(email)
            if len(recent) >= MAX_FAILURES:
                return int(recent[0] + WINDOW_SECONDS - self.clock()) + 1
            if not recent and len(self._failures) >= MAX_TRACKED:
                for address in list(self._failures):
                    self._recent(address)  # drops the ones whose window is over
                if len(self._failures) >= MAX_TRACKED:
                    # still full: forget the address with the fewest misses. A
                    # new one is neither waved through uncounted nor refused,
                    # and pushing out an address that is locked would take
                    # five misses on every other one first
                    fewest = min(self._failures, key=lambda a: len(self._failures[a]))
                    del self._failures[fewest]
            self._failures[email] = [*recent, self.clock()]
            return 0

    def closed(self, email: str) -> bool:
        """Did the attempt just counted use up the address's last try?"""
        with self._lock:
            return len(self._failures.get(email, [])) == MAX_FAILURES

    def succeeded(self, email: str) -> None:
        with self._lock:
            self._failures.pop(email, None)
