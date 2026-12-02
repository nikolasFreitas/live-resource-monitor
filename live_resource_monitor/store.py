"""Time-bounded history: a deque of samples that expire after a TTL.

Pure Python, no I/O. The clock is injectable so tests can control time.
"""

import collections
import threading
import time
from typing import Any


class TtlStore:
    """Opaque items kept for ttl_s seconds, at most max_items of them (oldest dropped first).

    An item is live while its age is <= ttl_s and expires once its age is greater than ttl_s.
    Expired items are removed on every append and every read. Items are stored, never inspected.
    """

    def __init__(self, ttl_s: float = 3600.0, max_items: int = 14500, clock=time.monotonic) -> None:
        if not ttl_s > 0:  # also rejects NaN
            raise ValueError("ttl_s must be positive")
        if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items <= 0:
            raise ValueError("max_items must be a positive int")
        self._ttl_s = float(ttl_s)
        self._max_items = max_items
        self._clock = clock
        self._items: collections.deque[tuple[float, Any]] = collections.deque()  # (stored_at, item), oldest first
        self._lock = threading.Lock()

    def append(self, item) -> None:
        with self._lock:
            now = self._clock()
            self._expire(now)
            self._items.append((now, item))
            while len(self._items) > self._max_items:
                self._items.popleft()

    def items(self) -> list:
        """Live items, oldest first, as a new list."""
        with self._lock:
            self._expire(self._clock())
            return [item for _, item in self._items]

    def recent(self, seconds: float) -> list:
        """Live items appended at most `seconds` ago, oldest first, as a new list.

        Walks from the newest item backwards and stops at the first one that is too old,
        so the cost is O(number returned), not O(size of the store).
        """
        with self._lock:
            now = self._clock()
            self._expire(now)
            newest_first = []
            for stored_at, item in reversed(self._items):
                if not now - stored_at <= seconds:
                    break
                newest_first.append(item)
            newest_first.reverse()
            return newest_first

    def __len__(self) -> int:
        with self._lock:
            self._expire(self._clock())
            return len(self._items)

    def _expire(self, now: float) -> None:
        # Stored times never decrease, so the expired items are always at the left end.
        while self._items and now - self._items[0][0] > self._ttl_s:
            self._items.popleft()
