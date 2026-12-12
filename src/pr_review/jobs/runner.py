"""Worker loops: claim a ready job of an enabled kind, run its handler, else wait for NOTIFY.

``python -m pr_review.jobs.runner`` runs workers only (ROLE=worker); with ROLE=all the web app
starts the same loops in its lifespan."""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from pr_review.core.metrics import set_queue_gauges
from pr_review.jobs import lease, queue, state
from pr_review.jobs.handlers import HANDLERS, JobContext
from pr_review.store.models import Job
from pr_review.store.retention import run_retention

log = logging.getLogger(__name__)


async def worker_loop(
    ctx: JobContext,
    conn: psycopg.AsyncConnection[Any],
    stop: asyncio.Event,
    kinds: set[str] | None = None,
    wait_s: float = queue.WAIT_POLL_S,
) -> None:
    kinds = kinds if kinds is not None else set(HANDLERS)
    while not stop.is_set():
        try:
            with ctx.factory() as db:
                job = await queue.claim(db, ctx.owner, kinds)
            if job is not None:
                await HANDLERS[job.kind].run(ctx, job)
                continue
            await queue.wait_for_work(conn, wait_s)
        except Exception:
            log.exception("worker loop error")
            await asyncio.sleep(1)


async def sweep(factory: sessionmaker[Session], enqueue: lease.Enqueue) -> int:
    """Set queue gauges and recover running jobs whose lease expired."""
    with factory() as s:
        queued = s.scalar(
            select(func.count()).select_from(Job).where(state.ready(datetime.now(UTC)))
        )
        dead = s.scalar(
            select(func.count()).select_from(Job).where(Job.status == state.DEAD_LETTER)
        )
        set_queue_gauges(queued or 0, dead or 0)
    return await lease.recover_expired(factory, enqueue, queue.CFG)


async def periodic(settings: Any, ctx: JobContext, stop: asyncio.Event, every: float) -> None:
    """Sweep every ``every`` seconds; run retention once per day at ``retention_hour_utc``."""
    notify = queue.PgEnqueuer(ctx.factory).enqueue
    root = Path(settings.workspace_root) if settings.workspace_root else None
    last_retention = None
    while not stop.is_set():
        try:
            await sweep(ctx.factory, notify)
            now = datetime.now(UTC)
            if now.hour == settings.retention_hour_utc and last_retention != now.date():
                last_retention = now.date()
                await asyncio.to_thread(run_retention, ctx.factory, settings, workspace_root=root)
        except Exception:
            log.exception("periodic duty failed")
        try:
            await asyncio.wait_for(stop.wait(), every)
        except TimeoutError:
            pass


async def run_workers(settings: Any, stop: asyncio.Event) -> None:
    """Build the pipeline once, then run ``worker_max_jobs`` loops plus the periodic duties."""
    boot: dict[str, Any] = {}
    await queue.on_startup(boot)
    ctx = JobContext(
        boot["session_factory"], boot["owner"], queue.STAGE_HANDLERS, settings,
        boot["on_failure"],
    )  # fmt: skip
    dsn = settings.database_url.get_secret_value().replace("+psycopg", "", 1)
    conns = [
        await psycopg.AsyncConnection.connect(dsn, autocommit=True)
        for _ in range(settings.worker_max_jobs)
    ]
    tasks = [asyncio.create_task(worker_loop(ctx, c, stop)) for c in conns]
    tasks.append(
        asyncio.create_task(periodic(settings, ctx, stop, settings.sweep_interval_seconds))
    )
    try:
        await stop.wait()
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for c in conns:
            await c.close()
        await queue.on_shutdown(boot)


def main() -> None:
    from pr_review.core.logging import configure_logging
    from pr_review.core.redaction import register_settings
    from pr_review.core.settings import get_settings

    settings = get_settings()
    configure_logging()
    register_settings(settings)
    asyncio.run(run_workers(settings, asyncio.Event()))


if __name__ == "__main__":
    main()
