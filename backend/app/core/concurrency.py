"""Single-process concurrency budget for expensive repository operations."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from app.core.exceptions import ServiceBusyError


class HeavyJobLimiter:
    """Non-blocking, single-process concurrency semaphore for heavy write/compute jobs.

    Does not throttle health checks or read-only API endpoints, and never builds an
    unbounded queue in worker threads. Multi-worker process deployments are outside
    this coordination scope.
    """

    def __init__(self, *, max_concurrent: int = 3) -> None:
        self.max_concurrent = max(1, max_concurrent)
        self._semaphore = threading.BoundedSemaphore(self.max_concurrent)
        self._lock = threading.Lock()
        self._active_count = 0

    @property
    def active_count(self) -> int:
        """Return number of currently active heavy jobs."""
        with self._lock:
            return self._active_count

    @contextmanager
    def acquire_slot(self, *, operation: str = "repository job") -> Iterator[None]:
        """Try acquiring a non-blocking slot or raise 503 ServiceBusyError immediately."""
        acquired = self._semaphore.acquire(blocking=False)
        if not acquired:
            raise ServiceBusyError(
                f"Server concurrency budget ({self.max_concurrent}) is saturated; "
                f"please retry {operation} shortly."
            )
        with self._lock:
            self._active_count += 1
        try:
            yield
        finally:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
            self._semaphore.release()
