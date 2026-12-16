"""Cancellation and throttling for long-running scans."""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional


class ScanCancelled(Exception):
    pass


class _Limiter:
    """Paces `units` per second; returns how long the caller must wait."""

    def __init__(self, rate: Optional[float], clock: Callable[[], float]):
        self.rate = rate if rate and rate > 0 else None
        self.clock = clock
        self.due = 0.0

    BURST = 0.05  # seconds of slack so tiny reads do not each trigger a sleep

    def delay(self, units: float) -> float:
        if not self.rate:
            return 0.0
        now = self.clock()
        self.due = max(self.due, now) + units / self.rate
        return max(0.0, self.due - now - self.BURST)


class ScanControl:
    """Thread-safe handle: call cancel() from any thread; the scan loop calls check()."""

    def __init__(self, max_files_per_sec: Optional[float] = None,
                 max_mb_per_sec: Optional[float] = None, *,
                 sleep: Optional[Callable[[float], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._event = threading.Event()
        self._sleep = sleep
        self._files = _Limiter(max_files_per_sec, clock)
        self._bytes = _Limiter(max_mb_per_sec * 1024 * 1024 if max_mb_per_sec else None, clock)

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise ScanCancelled()

    def _wait(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if self._sleep:
            self._sleep(seconds)
        else:
            self._event.wait(seconds)  # wakes immediately on cancel
        self.check()

    def throttle_file(self) -> None:
        self.check()
        self._wait(self._files.delay(1))

    def throttle_bytes(self, n: int) -> None:
        self.check()
        self._wait(self._bytes.delay(n))
