"""Postgres job queue on real Postgres: SKIP LOCKED claims, run_after, dedupe, LISTEN/NOTIFY."""

import asyncio
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_recovery import _PR, _run_threads, engine, factory  # noqa: F401

from pr_review.jobs import queue, retry, runner, state
from pr_review.jobs.supersede import supersede_older
from pr_review.store.models import Job, StageAttempt
from pr_review.store.repositories import JobRepository

pytestmark = pytest.mark.docker


def _payload() -> dict[str, object]:
    return {"repo": "o/r", "pr_number": next(_PR), "head_sha": uuid.uuid4().hex}


def _enqueue(f: sessionmaker[Session], kind: str = "review", delay: float = 0) -> uuid.UUID:
    with f() as s:
        return asyncio.run(queue.enqueue(s, kind, _payload(), uuid.uuid4().hex, delay))


def _claim(f: sessionmaker[Session], owner: str, kinds: set[str]) -> uuid.UUID | None:
    with f() as s:
        job = asyncio.run(queue.claim(s, owner, kinds))
        return job.id if job else None


def test_concurrent_workers_claim_each_job_once(factory: sessionmaker[Session]) -> None:  # noqa: F811
    kind = f"once-{uuid.uuid4().hex[:6]}"
    ids = {_enqueue(factory, kind) for _ in range(20)}
    got: list[uuid.UUID] = []
    lock = threading.Lock()

    def worker(name: str) -> None:
        while (jid := _claim(factory, name, {kind})) is not None:
            with lock:
                got.append(jid)

    _run_threads([threading.Thread(target=worker, args=(f"w{i}",)) for i in range(6)])
    assert sorted(got) == sorted(ids)


def test_claim_respects_kinds(factory: sessionmaker[Session]) -> None:  # noqa: F811
    kind, other = (f"k-{uuid.uuid4().hex[:6]}" for _ in range(2))
    jid = _enqueue(factory, kind)
    assert _claim(factory, "w", {other}) is None
    assert _claim(factory, "w", {kind}) == jid


def test_run_after_in_future_is_not_claimed_until_due(factory: sessionmaker[Session]) -> None:  # noqa: F811
    kind = f"later-{uuid.uuid4().hex[:6]}"
    jid = _enqueue(factory, kind, delay=3600)
    assert _claim(factory, "w", {kind}) is None
    with factory() as s:
        assert not state.claim(s, jid, "w", timedelta(minutes=5))
        s.execute(update(Job).where(Job.id == jid).values(run_after=datetime.now(UTC)))
        s.commit()
    assert _claim(factory, "w", {kind}) == jid


def test_sweeper_does_not_requeue_before_run_after(factory: sessionmaker[Session]) -> None:  # noqa: F811
    jid = _enqueue(factory, delay=3600)
    sent: list[uuid.UUID] = []

    async def notify(job_id: uuid.UUID, defer_by: float | None = None) -> None:
        sent.append(job_id)

    asyncio.run(runner.sweep(factory, notify))
    assert jid not in sent
    with factory() as s:
        assert asyncio.run(queue.claim(s, "w1", {"review"})) is None
        assert s.get(Job, jid).status == state.QUEUED  # type: ignore[union-attr]
        s.execute(
            update(Job)
            .where(Job.id == jid)
            .values(run_after=datetime.now(UTC) - timedelta(seconds=1))
        )
        s.commit()
    with factory() as s:
        job = asyncio.run(queue.claim(s, "w1", {"review"}))
        assert job is not None and job.id == jid


def test_retry_backoff_sets_run_after(factory: sessionmaker[Session]) -> None:  # noqa: F811
    jid = _enqueue(factory)
    with factory() as s:
        assert state.claim(s, jid, "w", timedelta(minutes=5))
        attempt = state.start_stage(s, jid, "fetch")
        assert isinstance(attempt, StageAttempt)
        d = retry.handle_failure(s, jid, attempt, TimeoutError("x"), 1, rng=lambda: 1.0)
        assert d.action == "retry" and d.delay > 0
        run_after = s.scalar(select(Job.run_after).where(Job.id == jid))
        assert run_after is not None
        assert _claim(factory, "w2", {"review"}) != jid  # not due yet


def test_duplicate_dedupe_key_returns_existing_job(factory: sessionmaker[Session]) -> None:  # noqa: F811
    key = uuid.uuid4().hex
    with factory() as s:
        first = asyncio.run(queue.enqueue(s, "reply", {"x": 1}, key))
    with factory() as s:
        second = asyncio.run(queue.enqueue(s, "reply", {"x": 2}, key))
        n = s.scalar(select(func.count()).select_from(Job).where(Job.dedupe_key == key))
    assert first == second and n == 1


def test_new_sha_supersedes_only_older_review_jobs(factory: sessionmaker[Session]) -> None:  # noqa: F811
    pr = next(_PR)
    with factory() as s:
        repo = JobRepository(s)
        old = repo.create("o/sup", pr, "a", 7)
        reply = repo.create("o/sup", pr, "b", 7, kind="reply", dedupe_key=uuid.uuid4().hex)
        new = repo.create("o/sup", pr, "c", 7)
        assert supersede_older(s, new) == [old.id]
        s.commit()
        assert reply.status == "queued" and new.status == "queued"


def test_notify_wakes_wait_for_work_and_timeout_returns(engine: Engine) -> None:  # noqa: F811
    dsn = engine.url.render_as_string(hide_password=False).replace("+psycopg", "")
    sessions = sessionmaker(engine, expire_on_commit=False)

    async def run() -> tuple[bool, float, bool]:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
            t0 = time.monotonic()
            quiet = await queue.wait_for_work(conn, timeout_s=0.5)
            assert not quiet and time.monotonic() - t0 >= 0.4
            waiter = asyncio.create_task(queue.wait_for_work(conn, timeout_s=10))
            await asyncio.sleep(0.3)
            t1 = time.monotonic()
            await asyncio.to_thread(_enqueue, sessions)
            woke = await waiter
            return woke, time.monotonic() - t1, quiet

    woke, elapsed, quiet = asyncio.run(run())
    assert woke and elapsed < 1 and not quiet
