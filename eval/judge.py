"""Martian-method judge for the offline eval (FR-43): dedup, match, score.

Dedup prompt and match/score definitions are copied from withmartian/code-review-benchmark
(offline/code_review_benchmark/step2_5_dedup_candidates.py, step3_judge_comments.py and
offline/analysis/score_profiles.py), MIT licence. The match criteria are Martian's, but the
pairwise prompt is batched (one call per golden listing all candidates) to fit Groq's free-tier
limits; transport is litellm + Groq instead of Martian's OpenAI-compatible gateway.

The judge only ever receives public benchmark PRs and our comments on them.
"""

import asyncio
import json
import os
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import litellm

# --- prompts: verbatim from Martian (MIT) ---------------------------------------------------
DEDUP_PROMPT = """You are identifying duplicate code review comments.

Below is a numbered list of issues extracted from an AI tool's code review.
Some tools post the same issue in both a summary comment and an inline comment,
creating near-identical duplicates. Your job is to find those duplicates.

Two candidates are duplicates ONLY IF:
- They describe the same problem AND
- A single code change would fix both (i.e., they would be one bug report)

Two candidates are NOT duplicates if:
- They describe the same TYPE of bug but in different files, functions, or
  classes (e.g., "negative slicing in OptimizedCursorPaginator" vs "negative
  slicing in BasePaginator" are separate issues — fixing one does not fix
  the other)
- They describe related but distinct problems (e.g., "returns wrong type" vs
  "caller crashes because of wrong type" are separate issues)

When in doubt, keep candidates separate — it is better to leave a duplicate
ungrouped than to incorrectly merge two distinct issues.

Candidates:
{candidates}

Return ONLY a JSON object where each group is a list of 0-based indices.
Singletons (no duplicate) must still appear as single-element groups.

Example for 4 candidates where 0 and 2 are duplicates:
{{"groups": [[0, 2], [1], [3]]}}

Your response:"""

JUDGE_PROMPT = """You are evaluating AI code review tools.
Determine which candidate issues match the golden (expected) comment.

Golden Comment (the issue we're looking for):
{golden_comment}

Candidate Issues (from the tool's review), numbered:
{candidates}

Instructions:
- A candidate matches if it identifies the SAME underlying issue as the golden comment
- Accept semantic matches - different wording is fine if it's the same problem
- Focus on whether they point to the same bug, concern, or code issue
- List only candidates that match; if none match, return an empty list

Respond with ONLY a JSON object:
{{"matches": [{{"candidate": 0, "reasoning": "brief explanation", "confidence": 0.0-1.0}}]}}"""

DEDUP_SYSTEM = "You group duplicate code review comments. Always respond with valid JSON only."
JUDGE_SYSTEM = "You are a precise code review evaluator. Always respond with valid JSON."

PROFILES: dict[str, frozenset[str]] = {
    "strict": frozenset({"bug", "security", "concurrency", "data", "api"}),
    "core": frozenset(
        {"bug", "security", "concurrency", "data", "api", "perf", "test_gap", "doc_defect"}
    ),
    "all": frozenset(
        {
            "bug", "security", "concurrency", "data", "api",
            "perf", "test_gap", "doc_defect", "style", "speculative",
        }
    ),
}  # fmt: skip
MAX_TRIES = 8
CONCURRENCY = 4
MAX_TOKENS = 1500
TOKEN_BUDGET = 7000  # Groq free tier: 8000 tokens/min for gpt-oss-120b
METHOD = "Martian criteria, batched per golden (free-tier adaptation)"


# --- pure parts -----------------------------------------------------------------------------
def litellm_model(provider: str, model: str) -> str:
    return f"{provider}/openai/{model}" if model.startswith("gpt-oss") else f"{provider}/{model}"


def load_key(env_name: str, key_file: Path | None, env: Mapping[str, str] = os.environ) -> str:
    """Env var first, else NAME=value from key_file. Errors name the variable, never the value."""
    if env.get(env_name):
        return env[env_name]
    if key_file is not None and key_file.is_file():
        for line in key_file.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == env_name and value.strip():
                return value.strip().strip("'\"")
    raise RuntimeError(f"judge API key not found: set {env_name} or add it to the key file")


def _json_text(content: str) -> str:
    m = re.search(r"```(?:json)?\s*(.*?)```", content, re.S)
    return (m.group(1) if m else content).strip()


def _first_object(content: str) -> Any:
    text = _json_text(content)
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                return json.JSONDecoder().raw_decode(text, i)[0]
            except ValueError:
                continue
    return None


def parse_matches(content: str, n: int) -> dict[int, dict[str, Any]] | None:
    """{candidate index: {confidence, reasoning}} for the matched candidates, or None if bad."""
    d = _first_object(content)
    items = d.get("matches") if isinstance(d, dict) else None
    if not isinstance(items, list):
        return None
    out: dict[int, dict[str, Any]] = {}
    for it in items:
        c = it.get("candidate") if isinstance(it, dict) else None
        if not isinstance(c, int) or isinstance(c, bool) or not 0 <= c < n:
            return None
        out[c] = {"confidence": it.get("confidence"), "reasoning": it.get("reasoning")}
    return out


def parse_groups(content: str, n: int) -> list[list[int]] | None:
    d = _first_object(content)
    groups = d.get("groups") if isinstance(d, dict) else None
    if not isinstance(groups, list):
        return None
    seen: list[int] = []
    for g in groups:
        if not isinstance(g, list) or not all(isinstance(i, int) for i in g):
            return None
        seen += g
    return groups if sorted(seen) == list(range(n)) else None


def _fbeta(p: float, r: float, beta: float = 1.0) -> float:
    b2 = beta * beta
    return (1 + b2) * p * r / (b2 * p + r) if b2 * p + r > 0 else 0.0


def _rates(tp: int, fp: int, fn: int) -> dict[str, Any]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": _fbeta(p, r)}


def score(
    goldens: Sequence[Mapping[str, Any]],
    candidates: Sequence[str],
    matches: Mapping[tuple[int, int], Mapping[str, Any]],
    groups: Sequence[Sequence[int]] | None,
    profile: str,
) -> dict[str, Any]:
    """Martian step3 + score_profiles. matches is keyed (golden index, candidate index)."""
    cats = PROFILES[profile]
    hit_cands = {ci for (_, ci), v in matches.items() if v.get("match")}
    for g in groups or ():  # a matched candidate's duplicates are not false positives
        if hit_cands & set(g):
            hit_cands |= set(g)
    hit_golds = {gi for (gi, _), v in matches.items() if v.get("match")}
    tp = sum(1 for gi in hit_golds if goldens[gi].get("category") in cats)
    fn = sum(1 for gi, g in enumerate(goldens) if gi not in hit_golds and g.get("category") in cats)
    return _rates(tp, len(candidates) - len(hit_cands), fn)


def aggregate(parts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Micro-average over PRs, as score_profiles does across a tool's PRs."""
    return _rates(*(sum(p[k] for p in parts) for k in ("tp", "fp", "fn")))


def pair_matches(
    got: Sequence[Mapping[int, Mapping[str, Any]] | None],
) -> tuple[dict[tuple[int, int], dict[str, Any]], int]:
    """Per-golden judge answers (None = call failed) -> (golden, candidate) matches, failures."""
    results = {
        (gi, ci): {"match": True, **v} for gi, r in enumerate(got) for ci, v in (r or {}).items()
    }
    return results, sum(r is None for r in got)


def results_path(out_dir: Path, date: str, model: str, subset: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", model)
    return out_dir / f"{date}-{safe}-{subset}.json"


def load_done(path: Path) -> dict[str, dict[str, Any]]:
    """PRs already fully judged in an earlier (possibly interrupted) run, for resume."""
    if not path.is_file():
        return {}
    try:
        prs = json.loads(path.read_text()).get("prs", {})
    except ValueError:  # unreadable file: start over rather than crash the run
        return {}
    return {k: v for k, v in prs.items() if v.get("judge_complete")}


def write_results(
    out_dir: Path,
    date: str,
    model: str,
    subset: str,
    judge: tuple[str, str],
    prs: Mapping[str, Mapping[str, Any]],
    complete: bool,
) -> Path:
    """Overall scores cover only PRs whose judge calls all succeeded; the rest are counted."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ok = {k: p for k, p in prs.items() if p.get("judge_complete", True)}
    secs = [p["review_seconds"] for p in ok.values()]
    names = list(next(iter(ok.values()))["profiles"]) if ok else []
    overall: dict[str, Any] = {n: aggregate([p["profiles"][n] for p in ok.values()]) for n in names}
    overall |= {
        "mean_review_seconds": sum(secs) / len(secs) if secs else 0.0,
        "candidates": sum(p["candidates"] for p in ok.values()),
        "goldens": sum(p["goldens"] for p in ok.values()),
    }
    data = {
        "date": date,
        "model": model,
        "subset": subset,
        "judge": {"provider": judge[0], "model": judge[1]},
        "method": METHOD,
        "complete": complete,
        "prs_scored": len(ok),
        "prs_excluded": len(prs) - len(ok),
        "excluded": sorted(set(prs) - set(ok)),
        "overall": overall,
        "prs": dict(prs),
    }
    out = results_path(out_dir, date, model, subset)
    tmp = out.with_suffix(".tmp")  # write-then-rename: a kill mid-write never truncates results
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, out)
    return out


class Throttle:
    """Keeps estimated tokens in any rolling 60 s window under a budget."""

    def __init__(
        self,
        budget: int = TOKEN_BUDGET,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.budget, self._clock, self._sleep = budget, clock, sleep
        self._log: deque[tuple[float, int]] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: int) -> None:
        async with self._lock:
            while True:
                now = self._clock()
                while self._log and self._log[0][0] <= now - 60:
                    self._log.popleft()
                if not self._log or sum(t for _, t in self._log) + tokens <= self.budget:
                    self._log.append((now, tokens))
                    return
                await self._sleep(self._log[0][0] + 60 - now)


# --- the LLM transport ----------------------------------------------------------------------
class Judge:
    def __init__(
        self, provider: str, model: str, api_key: str, token_budget: int = TOKEN_BUDGET
    ) -> None:
        self.provider, self.model, self._key = provider, model, api_key
        self.calls = 0
        self._throttle = Throttle(token_budget)
        self._sem = asyncio.Semaphore(CONCURRENCY)

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "[REDACTED]")

    async def _ask(self, system: str, prompt: str) -> str | None:
        """One completion; honours 429 Retry-After, else exponential backoff."""
        for attempt in range(MAX_TRIES):
            try:
                async with self._sem:
                    await self._throttle.acquire(len(system + prompt) // 4 + MAX_TOKENS)
                    self.calls += 1
                    resp = await litellm.acompletion(
                        model=litellm_model(self.provider, self.model),
                        messages=[
                            {"role": "system", "content": system},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.0,
                        max_tokens=MAX_TOKENS,
                        reasoning_effort="low",
                        api_key=self._key,
                        timeout=120,
                    )
                return resp.choices[0].message.content or ""
            except Exception as exc:
                headers = getattr(getattr(exc, "response", None), "headers", None) or {}
                try:
                    wait = float(headers.get("retry-after", 0))
                except ValueError:
                    wait = 0.0
                if attempt == MAX_TRIES - 1:
                    print(f"judge call failed: {self._scrub(type(exc).__name__)}")
                    return None
                await asyncio.sleep(max(wait, min(2.0**attempt, 60.0)))
        return None

    async def dedup(self, candidates: Sequence[str]) -> list[list[int]] | None:
        if len(candidates) < 2:
            return None
        numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(candidates))
        for _ in range(3):
            out = await self._ask(DEDUP_SYSTEM, DEDUP_PROMPT.format(candidates=numbered))
            if out is not None and (g := parse_groups(out, len(candidates))) is not None:
                return g
        return None  # Martian falls back to all singletons

    async def match_all(
        self, goldens: Sequence[Mapping[str, Any]], candidates: Sequence[str]
    ) -> tuple[dict[tuple[int, int], dict[str, Any]], int]:
        """One call per golden over all candidates. Returns (matches, number of failed goldens)."""
        numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(candidates))

        async def one(gi: int) -> dict[int, dict[str, Any]] | None:
            prompt = JUDGE_PROMPT.format(golden_comment=goldens[gi]["comment"], candidates=numbered)
            for _ in range(3):
                out = await self._ask(JUDGE_SYSTEM, prompt)
                if out is not None and (r := parse_matches(out, len(candidates))) is not None:
                    return r
            return None

        if not candidates:
            return {}, 0
        return pair_matches(await asyncio.gather(*(one(gi) for gi in range(len(goldens)))))
