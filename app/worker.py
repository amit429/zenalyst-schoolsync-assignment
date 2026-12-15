"""Background build workers: threads inside the service process (architecture decision D5).

Each thread loops: claim the oldest queued job (FOR UPDATE SKIP LOCKED) -> run it -> repeat. When the
queue is empty it sleeps until woken (POST /builds wakes it right after committing a job) or for at most
one second (a fallback that also picks up jobs queued by other processes). Every so often one thread also
cleans up superseded builds.

Production note (ADR): the same claim loop can run as a separate worker process, or be replaced by a
managed queue, without changing the build code.
"""
from __future__ import annotations

import logging
import threading
import time

from psycopg_pool import ConnectionPool

from app.config import Settings
from app.db import jobs_repo
from app.db.tenancy import worker_transaction
from app.services import builds

logger = logging.getLogger(__name__)
POLL_SECONDS = 1.0
CLEANUP_EVERY_SECONDS = 30.0


class BuildWorker:
    def __init__(self, pool: ConnectionPool, settings: Settings):
        self.pool = pool
        self.settings = settings
        self.threads: list[threading.Thread] = []
        self._wakeup = threading.Event()
        self._stopping = threading.Event()
        self._last_cleanup = 0.0
        self._cleanup_lock = threading.Lock()

    def start(self) -> None:
        builds.recover_interrupted(self.pool)
        for n in range(self.settings.worker_threads):
            thread = threading.Thread(target=self._run, name=f"build-worker-{n}", daemon=True)
            thread.start()
            self.threads.append(thread)
        logger.info("build workers started", extra={"threads": len(self.threads)})

    def wake(self) -> None:
        self._wakeup.set()

    def stop(self, timeout: float = 30.0) -> None:
        self._stopping.set()
        self._wakeup.set()
        for thread in self.threads:
            thread.join(timeout)
        logger.info("build workers stopped")

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                with worker_transaction(self.pool) as conn:
                    job = jobs_repo.claim_next(conn)
                if job is not None:
                    builds.run_build(self.pool, job)
                    continue                      # there may be more work: don't sleep
                self._maybe_cleanup()
                self._wakeup.wait(POLL_SECONDS)
                if not self._stopping.is_set():   # once stopping, leave it set so every thread exits at once
                    self._wakeup.clear()
            except Exception:  # noqa: BLE001 - a worker thread must survive any single failure
                logger.exception("build worker error")
                self._stopping.wait(POLL_SECONDS)

    def _maybe_cleanup(self) -> None:
        if time.monotonic() - self._last_cleanup < CLEANUP_EVERY_SECONDS or not self._cleanup_lock.acquire(False):
            return
        try:
            self._last_cleanup = time.monotonic()
            builds.cleanup(self.pool, self.settings.build_cleanup_grace_seconds)
        finally:
            self._cleanup_lock.release()
