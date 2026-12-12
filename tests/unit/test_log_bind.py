"""Correlation IDs: run_job binds job_id, and each stage binds stage, into the JSON log output."""

import asyncio
import json
import logging
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from pr_review.core.logging import JsonFormatter
from pr_review.jobs import queue, state
from pr_review.store.models import Base
from pr_review.store.repositories import JobRepository


@pytest.fixture
def factory() -> Iterator[sessionmaker[Session]]:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    yield sessionmaker(engine, expire_on_commit=False)


def test_job_and_stage_ids_in_log_lines(factory: sessionmaker[Session]) -> None:
    with factory() as s:
        job_id = JobRepository(s).create("o/r", 1, uuid.uuid4().hex, 7).id
        s.commit()
    lines: list[dict[str, object]] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(json.loads(JsonFormatter().format(record)))

    log = logging.getLogger("test_log_bind")
    log.setLevel(logging.INFO)
    h = Capture()
    log.addHandler(h)

    def stage(name: str):  # type: ignore[no-untyped-def]
        async def run(_job: uuid.UUID) -> None:
            log.info("in %s", name)

        return run

    handlers = {n: stage(n) for n in state.STAGES}
    try:
        assert asyncio.run(queue.run_job(factory, handlers, job_id, "w")) == "succeeded"
    finally:
        log.removeHandler(h)
    assert [(ln["job_id"], ln["stage"]) for ln in lines] == [(str(job_id), n) for n in state.STAGES]
