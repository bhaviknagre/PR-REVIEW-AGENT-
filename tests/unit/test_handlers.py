import asyncio
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from pr_review.core.settings import WorkerConfig
from pr_review.jobs import queue, runner, state
from pr_review.jobs.handlers import HANDLERS, Handler, JobContext, ReviewHandler
from pr_review.store.models import Base
from pr_review.store.repositories import JobRepository


def test_registry_maps_review_to_review_handler() -> None:
    assert set(HANDLERS) == {"review"}
    h: Handler = HANDLERS["review"]
    assert isinstance(h, ReviewHandler) and h.kind == "review"


def test_role_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert WorkerConfig(_env_file=None).role == "all"  # type: ignore[call-arg]
    monkeypatch.setenv("ROLE", "worker")
    assert WorkerConfig(_env_file=None).role == "worker"  # type: ignore[call-arg]
    monkeypatch.setenv("ROLE", "bogus")
    with pytest.raises(ValueError):
        WorkerConfig(_env_file=None)  # type: ignore[call-arg]


def test_runner_claims_only_enabled_kinds_and_dispatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = sessionmaker(create_engine(f"sqlite:///{tmp_path / 'h.db'}"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    with factory() as s:
        repo = JobRepository(s)
        a = repo.create("o/r", 1, "a", 1, kind="review").id
        b = repo.create("o/r", 2, "b", 1, kind="other").id
        s.commit()
    ran: list[uuid.UUID] = []

    class Fake:
        kind = "review"

        async def run(self, ctx: JobContext, job: object) -> None:
            ran.append(job.id)  # type: ignore[attr-defined]
            stop.set()

    monkeypatch.setitem(HANDLERS, "review", Fake())
    stop = asyncio.Event()

    # sqlite has no FOR UPDATE/LISTEN; claim works there, and the loop never waits here.
    ctx = JobContext(factory, "w", {})
    asyncio.run(runner.worker_loop(ctx, None, stop))  # type: ignore[arg-type]
    assert ran == [a]
    with factory() as s:
        assert state.claim(s, b, "x", queue.timedelta(minutes=1))  # "other" was left queued
