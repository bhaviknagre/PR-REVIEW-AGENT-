"""Feed a benchmark PR to today's v1 review path and emit Martian-format candidates (FR-43).

v1 path reused through its public functions, unmodified: chunk_diff -> attach_context ->
analyze_chunk (all configured categories, severity floor INFO) via the real litellm Provider.
Static checks and the test run are not part of the baseline: they need a sandbox.
"""

import asyncio
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pr_review.core.repo_config import RepoConfig
from pr_review.core.settings import Settings
from pr_review.engine.analyze import analyze_chunk
from pr_review.llm.provider import BudgetExceeded, Provider
from pr_review.engine.chunker import chunk_diff
from pr_review.engine.context import attach_context
from pr_review.engine.models import FailedChunk, Finding

DIFF_CACHE = Path("~/.cache/pr-review-eval/diffs").expanduser()
MAX_CONTEXT_FILES = 40


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def fetch_diff(repo: str, number: int, cache: Path = DIFF_CACHE) -> str:
    f = cache / f"{repo.replace('/', '__')}#{number}.diff"
    if not f.exists():
        cache.mkdir(parents=True, exist_ok=True)
        f.write_text(_gh("pr", "diff", str(number), "--repo", repo))
    return f.read_text()


def fetch_files(repo: str, number: int, paths: Sequence[str], dest: Path) -> int:
    """Best effort: changed files at the PR head, so attach_context can add enclosing scopes.
    A file that cannot be fetched (deleted, binary, too large) just gets no context."""
    sha = _gh(
        "pr", "view", str(number), "--repo", repo, "--json", "headRefOid", "-q", ".headRefOid"
    )
    got = 0
    for path in list(dict.fromkeys(paths))[:MAX_CONTEXT_FILES]:
        try:
            body = _gh(
                "api", "-H", "Accept: application/vnd.github.raw",
                f"repos/{repo}/contents/{path}?ref={sha.strip()}",
            )  # fmt: skip
        except subprocess.CalledProcessError:
            continue
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
        got += 1
    return got


def make_provider(model: str, ollama_api_base: str = "http://localhost:11434") -> Provider:
    """Settings.model_construct skips the GitHub/DB fields the baseline never touches."""
    s = Settings.model_construct(
        llm_review_model=model, llm_fallback_models=[], llm_api_key=None,
        ollama_api_base=ollama_api_base, llm_job_budget_usd=1e9, llm_daily_budget_usd=1e9,
    )  # fmt: skip
    return Provider(s)


async def review(
    provider: Provider, diff: str, workspace: Path | None = None
) -> tuple[list[Finding], dict[str, Any]]:
    cfg = RepoConfig()
    plan = chunk_diff(diff, ignore=cfg.ignore)
    chunks = list(plan.chunks)
    if workspace is not None:
        chunks = await asyncio.to_thread(attach_context, chunks, workspace)
    found: list[Finding] = []
    failed = 0
    for chunk in chunks:
        try:
            res = await analyze_chunk(provider, chunk, cfg.categories, None)
        except BudgetExceeded:
            break
        if isinstance(res, FailedChunk):
            failed += 1
        else:
            found += res.findings
    return found, {"chunks": len(chunks), "failed_chunks": failed, "omitted": plan.omitted_chunks}


def to_candidates(findings: Sequence[Finding]) -> list[dict[str, Any]]:
    """Martian candidate: {"text": ...}; path/line are extra and ignored by the judge."""
    return [
        {
            "text": f"[{f.severity}/{f.category}] {f.file_path}:{f.line_start}: {f.summary}. "
            f"{' '.join(f.rationale.split())}",
            "path": f.file_path,
            "line": f.line_start,
        }
        for f in findings
    ]
