"""Job handlers by kind. Only ``review`` has resumable stages; it wraps the seven stages as-is."""

import logging
from dataclasses import dataclass, field
from typing import ClassVar, Protocol

from sqlalchemy.orm import Session, sessionmaker

from pr_review.core.settings import WorkerConfig
from pr_review.jobs import queue
from pr_review.store.models import Job

log = logging.getLogger(__name__)


@dataclass
class JobContext:
    factory: sessionmaker[Session]
    owner: str
    stages: dict[str, queue.Stage]
    cfg: WorkerConfig = field(default_factory=lambda: queue.CFG)
    on_failure: queue.OnFailure | None = None


class Handler(Protocol):
    kind: ClassVar[str]

    async def run(self, ctx: JobContext, job: Job) -> None: ...


class ReviewHandler:
    kind: ClassVar[str] = "review"

    async def run(self, ctx: JobContext, job: Job) -> None:
        """The job is already leased by the runner. Retry/backoff/dead-letter are decided per
        stage attempt by retry.handle_failure; a retry leaves the job queued with run_after."""
        with ctx.factory() as session:
            status = await queue.run_leased(
                ctx.factory, session, ctx.stages, job.id, ctx.owner, ctx.cfg,
                on_failure=ctx.on_failure,
            )  # fmt: skip
        log.info("job finished", extra={"job": str(job.id), "kind": job.kind, "status": status})


HANDLERS: dict[str, Handler] = {ReviewHandler.kind: ReviewHandler()}
