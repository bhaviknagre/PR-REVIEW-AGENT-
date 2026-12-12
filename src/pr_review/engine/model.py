"""The model interface the engine depends on. llm.provider.Provider satisfies it structurally."""

import uuid
from typing import Literal, Protocol


class ModelResult(Protocol):
    @property
    def text(self) -> str: ...


class ModelClient(Protocol):
    async def complete(
        self,
        role: Literal["review"],
        messages: list[dict[str, str]],
        *,
        job_id: uuid.UUID | None = None,
        max_tokens: int | None = None,
        timeout: float = ...,
    ) -> ModelResult: ...
