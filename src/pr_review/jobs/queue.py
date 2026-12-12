"""Postgres job queue (enqueue, claim, wait_for_work) and the pipeline wiring shared by workers.

The Postgres lease (state.claim) is the guard, so a lost or duplicated wake-up can never cause
double processing."""

import asyncio
import logging
import os
import socket
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from pr_review.core.logging import bind
from pr_review.core.metrics import observe_stage, record_job_finished
from pr_review.core.settings import WorkerConfig
from pr_review.jobs import lease, retry, state
from pr_review.jobs.supersede import is_cancelled
from pr_review.store.models import Job
from pr_review.store.repositories import JobRepository

log = logging.getLogger(__name__)

Stage = Callable[[uuid.UUID], Awaitable[None]]
# Failure hook: (job_id, stage, reason) after a job is dead-lettered; posts the partial summary.
OnFailure = Callable[[uuid.UUID, str, str], Awaitable[None]]
# Filled by on_startup with pipeline.stages.Pipeline.handlers(); run_job takes any mapping.
STAGE_HANDLERS: dict[str, Stage] = {}
FAILURE_POST_TIMEOUT_S = 120.0

CFG = WorkerConfig()


NOTIFY_CHANNEL = "jobs_ready"
WAIT_POLL_S = 30.0  # fallback poll: covers a NOTIFY missed while not listening


async def enqueue(
    db: Session, kind: str, payload: dict[str, Any], dedupe_key: str, delay_s: float = 0
) -> uuid.UUID:
    """Insert a queued job and NOTIFY jobs_ready in one transaction. A repeated ``dedupe_key``
    returns the existing job's id and inserts nothing. Review jobs carry repo, pr_number,
    head_sha and installation_id in ``payload``; other kinds may omit them."""
    run_after = datetime.now(UTC) + timedelta(seconds=delay_s) if delay_s > 0 else None
    try:
        with db.begin_nested():
            job = JobRepository(db).create(
                payload.get("repo", ""),
                payload.get("pr_number", 0),
                payload.get("head_sha", dedupe_key[:64]),
                payload.get("installation_id", 0),
                kind=kind,
                payload=payload,
                dedupe_key=dedupe_key,
                run_after=run_after,
            )
    except IntegrityError:  # lost the race on dedupe_key (or the review identity)
        existing = db.scalar(select(Job.id).where(Job.dedupe_key == dedupe_key))
        if existing is None:
            raise
        db.commit()
        return existing
    db.execute(text("SELECT pg_notify(:c, :p)"), {"c": NOTIFY_CHANNEL, "p": kind})
    job_id = job.id
    db.commit()
    return job_id


async def claim(
    db: Session,
    owner: str,
    kinds: set[str],
    ttl: timedelta = timedelta(seconds=CFG.worker_lease_seconds),
) -> Job | None:
    """Lease the oldest ready job of one of ``kinds`` (FOR UPDATE SKIP LOCKED), or None."""
    now = datetime.now(UTC)
    job = db.scalar(
        select(Job)
        .where(state.ready(now), Job.kind.in_(kinds))
        .order_by(Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        db.rollback()
        return None
    state.lease_job(db, job, owner, ttl, now)
    return job


async def wait_for_work(conn: psycopg.AsyncConnection[Any], timeout_s: float = WAIT_POLL_S) -> bool:
    """LISTEN jobs_ready; True when a notification arrived, False after ``timeout_s``."""
    await conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
    async for _ in conn.notifies(timeout=timeout_s, stop_after=1):
        return True
    return False


class PgEnqueuer:
    """Webhook/admin Enqueuer: the job row is already persisted as queued (the queue), so waking
    the workers is a NOTIFY. Workers also poll, so a lost NOTIFY only delays the job."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    async def enqueue(self, job_id: uuid.UUID, defer_by: float | None = None) -> None:
        with self._factory() as db:
            db.execute(text("SELECT pg_notify(:c, 'review')"), {"c": NOTIFY_CHANNEL})
            db.commit()


async def run_workers(settings: Any, stop: asyncio.Event) -> None:
    """Start the worker loops and periodic duties until ``stop`` is set (see jobs.runner)."""
    from pr_review.jobs.runner import run_workers as run

    await run(settings, stop)


async def run_job(
    factory: sessionmaker[Session],
    stages: dict[str, Stage],
    job_id: uuid.UUID,
    owner: str,
    cfg: WorkerConfig = CFG,
    enqueue: lease.Enqueue | None = None,
    clock: Callable[[], datetime] = lease.utcnow,
    on_failure: OnFailure | None = None,
) -> str:
    """Claim and run the remaining stages. Returns the job status or 'skipped' if not claimed.
    Retries re-enqueue via ``enqueue``; without it the stale-queued sweeper picks the job up."""
    with factory() as session:
        if not state.claim(session, job_id, owner, timedelta(seconds=cfg.worker_lease_seconds)):
            log.info("job not claimable, skipping", extra={"job": str(job_id)})
            return "skipped"
        return await run_leased(
            factory, session, stages, job_id, owner, cfg, enqueue, clock, on_failure
        )


async def run_leased(
    factory: sessionmaker[Session],
    session: Session,
    stages: dict[str, Stage],
    job_id: uuid.UUID,
    owner: str,
    cfg: WorkerConfig = CFG,
    enqueue: lease.Enqueue | None = None,
    clock: Callable[[], datetime] = lease.utcnow,
    on_failure: OnFailure | None = None,
) -> str:
    """Run the remaining stages of a job already leased to ``owner`` (heartbeat while running)."""
    ttl = timedelta(seconds=cfg.worker_lease_seconds)
    # ponytail: sync DB calls on the event loop; they are short, move to a thread pool if needed.
    bind(job_id=str(job_id))
    lost = asyncio.Event()

    async def beat() -> None:
        while True:
            await asyncio.sleep(ttl.total_seconds() / 3)
            with factory() as s:
                if not state.heartbeat(s, job_id, owner, ttl):
                    lost.set()
                    return

    beater = asyncio.create_task(beat())
    try:
        return await _run_stages(session, stages, job_id, lost, cfg, enqueue, clock, on_failure)
    finally:
        beater.cancel()
        bind(job_id=None, stage=None)


async def _run_stages(
    session: Session,
    stages: dict[str, Stage],
    job_id: uuid.UUID,
    lost: asyncio.Event,
    cfg: WorkerConfig,
    enqueue: lease.Enqueue | None,
    clock: Callable[[], datetime],
    on_failure: OnFailure | None = None,
) -> str:
    done = state.completed_stages(session, job_id)
    for name in state.STAGES:
        if name in done:
            continue
        if lost.is_set() or is_cancelled(session, job_id):
            return "stopped"
        remaining = lease.deadline_remaining(session, job_id, cfg, clock())
        if remaining <= 0:
            outcome = lease.dead_letter_deadline(session, job_id)
            if outcome == state.DEAD_LETTER:
                await _report_failure(on_failure, job_id, name, lease.DEADLINE_REASON)
            return outcome
        bind(stage=name)
        started = time.perf_counter()
        attempt = state.start_stage(session, job_id, name)
        try:
            handler = stages.get(name)
            if handler is None:
                raise LookupError(f"no handler registered for stage {name!r}")
            async with asyncio.timeout(lease.stage_timeout(name, cfg, remaining)):
                await handler(job_id)
        except Exception as exc:
            elapsed = time.perf_counter() - started
            observe_stage(name, elapsed)
            decision = retry.handle_failure(session, job_id, attempt, exc, int(elapsed * 1000))
            if decision.action == "dead_letter":
                await _report_failure(on_failure, job_id, name, decision.reason)
                return state.DEAD_LETTER
            if decision.action != "retry":
                return "stopped"
            if enqueue is not None:
                try:
                    await enqueue(job_id, decision.delay)
                except Exception:  # job is queued in Postgres; the sweeper re-enqueues it
                    log.exception("retry enqueue failed", extra={"job": str(job_id)})
            return state.QUEUED
        elapsed = time.perf_counter() - started
        observe_stage(name, elapsed)
        state.finish_stage(session, attempt, None, int(elapsed * 1000))
    return _finish(session, job_id, state.SUCCEEDED)


async def _report_failure(
    on_failure: OnFailure | None, job_id: uuid.UUID, stage: str, reason: str
) -> None:
    """Best effort: the job is already dead-lettered, so a failed summary post is only logged."""
    if on_failure is None:
        return
    try:
        async with asyncio.timeout(FAILURE_POST_TIMEOUT_S):
            await on_failure(job_id, stage, reason)
    except Exception:
        log.exception("failure summary not posted", extra={"job": str(job_id), "stage": stage})


def _finish(session: Session, job_id: uuid.UUID, status: str, reason: str = "") -> str:
    try:
        state.transition(session, job_id, state.RUNNING, status, reason)
    except state.TransitionError:  # superseded/cancelled while running: that outcome stands
        return "stopped"
    record_job_finished(status)
    return status


async def on_startup(ctx: dict[str, Any]) -> None:
    """One DB engine, HTTP client, breaker registry and LLM Provider per worker process, reused
    by every job."""
    from pr_review.core.redaction import register_settings
    from pr_review.core.settings import get_settings
    from pr_review.jobs.stages import Pipeline
    from pr_review.llm.budget import provider_hooks
    from pr_review.llm.provider import Provider
    from pr_review.llm.resilience import BreakerRegistry

    settings = get_settings()
    register_settings(settings)
    engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    factory = sessionmaker(engine, expire_on_commit=False)
    http = httpx.AsyncClient()
    provider = Provider(settings, breakers=BreakerRegistry(), **provider_hooks(factory))
    pipeline = Pipeline(settings, factory, provider, http)
    STAGE_HANDLERS.update(pipeline.handlers())
    ctx.update(
        settings=settings,
        engine=engine,
        http=http,
        provider=provider,
        session_factory=factory,
        on_failure=pipeline.post_failure,
        owner=f"{socket.gethostname()}:{os.getpid()}",
    )


async def on_shutdown(ctx: dict[str, Any]) -> None:
    if "http" in ctx:
        await ctx["http"].aclose()
    if "engine" in ctx:
        ctx["engine"].dispose()
