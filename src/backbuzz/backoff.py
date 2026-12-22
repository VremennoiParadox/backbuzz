"""Crash-restart policy: wait longer after each failure, give up after too many."""

from __future__ import annotations

from collections import deque

DELAYS = (10, 30, 60, 120, 300)  # seconds before restart attempt n
MAX_FAILURES = 5  # within WINDOW → give up (Error state)
WINDOW = 30 * 60


class Backoff:
    def __init__(self) -> None:
        self._failures: deque[float] = deque()

    def _trim(self, now: float) -> None:
        while self._failures and now - self._failures[0] > WINDOW:
            self._failures.popleft()

    def record_failure(self, now: float) -> float | None:
        """Register a crash. Returns seconds to wait before restarting, or None
        if there were too many crashes recently and we should stop trying."""
        self._trim(now)
        self._failures.append(now)
        n = len(self._failures)
        if n > MAX_FAILURES:
            return None
        return float(DELAYS[min(n, len(DELAYS)) - 1])

    def failures(self, now: float) -> int:
        self._trim(now)
        return len(self._failures)

    def reset(self) -> None:
        self._failures.clear()
