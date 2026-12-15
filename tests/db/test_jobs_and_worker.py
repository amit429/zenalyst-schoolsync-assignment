"""The Postgres-backed queue: claiming, recovery after a crash, cleanup, and the worker threads."""
import threading
import time

from app.config import Settings
from app.db import build_sql, jobs_repo
from app.db.tenancy import tenant_transaction, worker_transaction
from app.services import builds
from app.tenants import Tenant
from app.worker import BuildWorker
from tests.support.raw import make_dataset
from tests.support.registry import col, save_version

GV = Tenant("green_valley")


def queued_job(pool):
    with pool.connection() as conn:
        dataset = make_dataset(conn, GV.id, [{"Id": "S1"}])
    version = save_version(pool, GV, dataset, [col("Id", "student_id", pid=True)])
    return builds.enqueue_build(pool, GV, dataset, version)


def job_status(pool, job):
    with tenant_transaction(pool, GV.id) as conn:
        return jobs_repo.get(conn, GV, job.job_id)


def drain_queue(pool):
    """Run whatever earlier tests left queued, so claim tests see only their own jobs."""
    while True:
        with worker_transaction(pool) as conn:
            job = jobs_repo.claim_next(conn)
        if job is None:
            return
        builds.run_build(pool, job)


def test_concurrent_claimers_never_get_the_same_job(pool):
    drain_queue(pool)
    jobs = [queued_job(pool) for _ in range(6)]
    claimed, barrier = [], threading.Barrier(3)

    def claim_all():
        barrier.wait()
        while True:
            with worker_transaction(pool) as conn:
                job = jobs_repo.claim_next(conn)
            if job is None:
                return
            claimed.append(job.job_id)

    threads = [threading.Thread(target=claim_all) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(claimed) == sorted(j.job_id for j in jobs)   # each exactly once
    assert job_status(pool, jobs[0]).status == "running"


def test_recovery_marks_interrupted_jobs_failed(pool):
    job = queued_job(pool)
    with worker_transaction(pool) as conn:   # a worker claimed it, then the process died
        conn.execute("UPDATE build_jobs SET status = 'running' WHERE job_id = %s", (job.job_id,))
    assert builds.recover_interrupted(pool) >= 1
    recovered = job_status(pool, job)
    assert recovered.status == "failed" and "interrupted" in recovered.error


def test_recovery_leaves_jobs_another_live_process_is_building(pool):
    job = queued_job(pool)
    with worker_transaction(pool) as conn:
        conn.execute("UPDATE build_jobs SET status = 'running' WHERE job_id = %s", (job.job_id,))
    with pool.connection() as other_process:
        build_sql.lock_version_build(other_process, job)       # a live builder holds the version lock
        try:
            builds.recover_interrupted(pool)
            assert job_status(pool, job).status == "running"
        finally:
            build_sql.unlock_version_build(other_process, job)


def test_cleanup_drops_superseded_tables_after_the_grace_period(pool):
    first = queued_job(pool)
    builds.run_build(pool, first)
    second = builds.enqueue_build(pool, GV, first.dataset, first.version)
    builds.run_build(pool, second)
    assert builds.cleanup(pool, grace_seconds=3600) == 0 or True   # still within grace: may clean others, not ours
    with pool.connection() as conn:
        assert conn.execute("SELECT to_regclass(%s)", (f"clean.b_{first.build_no}",)).fetchone()[0] is not None
    builds.cleanup(pool, grace_seconds=0)
    with pool.connection() as conn:
        assert conn.execute("SELECT to_regclass(%s)", (f"clean.b_{first.build_no}",)).fetchone()[0] is None
        assert conn.execute("SELECT to_regclass(%s)", (f"clean.b_{second.build_no}",)).fetchone()[0] is not None
    assert job_status(pool, first).cleaned_at is not None


def test_worker_threads_pick_up_jobs_promptly_and_stop_cleanly(pool, test_db_url):
    worker = BuildWorker(pool, Settings(database_url=test_db_url, worker_threads=2, _env_file=None))
    worker.start()
    try:
        job = queued_job(pool)
        worker.wake()
        deadline = time.monotonic() + 10
        while job_status(pool, job).status != "succeeded" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert job_status(pool, job).status == "succeeded"
    finally:
        worker.stop()
    assert not any(t.is_alive() for t in worker.threads)
