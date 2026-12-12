"""Offline eval runner (FR-43): review each benchmark PR with today's v1 path, judge with the
Martian method (Groq judge), write precision / recall / F1 / review time per PR and overall.

  uv run python eval/run.py --subset smoke10 --model ollama/qwen2.5-coder:7b
"""

import argparse
import asyncio
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

import adapter
import judge


def pr_id(url: str) -> str:
    owner, repo, _, number = url.split("github.com/")[1].split("/")[:4]
    return f"{owner}/{repo}#{number}"


def load_cases(dataset: Path, cases: Path) -> dict[str, dict[str, Any]]:
    """Martian format: golden_comments/*.json = [{pr_title, url, comments: [...]}, ...]."""
    out: dict[str, dict[str, Any]] = {}
    for folder in (dataset / "offline" / "golden_comments", cases):
        for f in sorted(folder.glob("*.json")):
            for e in json.loads(f.read_text()):
                out[pr_id(e["url"])] = e
    return out


def fetch(repo: str, commit: str, dest: Path) -> None:
    git = ["git", "-C", str(dest)]
    if not (dest / ".git").exists():
        subprocess.run(["git", "clone", "-q", repo, str(dest)], check=True)
    else:
        subprocess.run([*git, "fetch", "-q", "origin"], check=True)
    subprocess.run([*git, "checkout", "-q", commit], check=True)


async def judge_pr(
    case: dict[str, Any], cands: list[dict[str, Any]], j: judge.Judge
) -> dict[str, Any]:
    """Dedup + judge one PR's candidates; judge_complete is False if any golden's call failed."""
    texts = [c["text"] for c in cands]
    goldens = case["comments"]
    groups = await j.dedup(texts)
    matches, errors = await j.match_all(goldens, texts)
    return {
        "title": case["pr_title"],
        "candidates": len(texts),
        "goldens": len(goldens),
        "judge_errors": errors,
        "judge_complete": errors == 0,
        "profiles": {n: judge.score(goldens, texts, matches, groups, n) for n in judge.PROFILES},
        "candidate_list": cands,
        "matches": [
            {"golden": gi, "candidate": ci, "confidence": v.get("confidence")}
            for (gi, ci), v in sorted(matches.items())
            if v.get("match")
        ],
    }


async def run_pr(
    pid: str, case: dict[str, Any], provider: Any, j: judge.Judge, with_files: bool
) -> dict[str, Any]:
    repo, number = pid.split("#")
    diff = adapter.fetch_diff(repo, int(number))
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        if with_files:
            paths = [m for m in re.findall(r"^\+\+\+ b/(.+)$", diff, re.M)]
            adapter.fetch_files(repo, int(number), paths, ws)
        t0 = time.monotonic()
        findings, stats = await adapter.review(provider, diff, ws)
        secs = time.monotonic() - t0
    r = await judge_pr(case, adapter.to_candidates(findings), j)
    return {**r, "review_seconds": round(secs, 1), "review": stats}


async def run_all(
    cfg: dict[str, Any], ids: list[str], cases: dict[str, dict[str, Any]], args: Any
) -> Path:
    jc = cfg["judge"]
    key_file = jc.get("api_key_file", "~/.config/pr-review-agent/groq.env")
    key = judge.load_key(jc["api_key_env"], Path(key_file).expanduser() if key_file else None)
    j = judge.Judge(jc["provider"], jc["model"], key, args.token_budget)
    date = datetime.date.today().isoformat()
    out, jm = args.results_dir, (jc["provider"], jc["model"])
    done: dict[str, dict[str, Any]] = {}
    if args.rejudge:  # no model generation: re-judge candidates saved in an earlier results file
        old = json.loads(args.rejudge.read_text())
        args.model, args.subset = old["model"], old["subset"] + "-rejudged"
        for pid, pr in old["prs"].items():
            print(f"rejudge {pid}", flush=True)
            r = await judge_pr(cases[pid], pr["candidate_list"], j)
            done[pid] = {**r, "review_seconds": pr["review_seconds"], "review": pr.get("review")}
            _report(done[pid])
        print(f"groq calls: {j.calls}")
        ok = all(p["judge_complete"] for p in done.values())
        return judge.write_results(out, date, args.model, args.subset, jm, done, ok)
    path = judge.results_path(out, date, args.model, args.subset)
    done = judge.load_done(path)  # resume: keep PRs already fully judged
    provider = adapter.make_provider(
        args.model, os.environ.get("OLLAMA_API_BASE", "http://localhost:11434")
    )
    for n, pid in enumerate(ids, 1):
        print(f"[{n}/{len(ids)}] {pid}", flush=True)
        if pid in done:
            print("  already judged, skipping")
            continue
        try:
            done[pid] = await run_pr(pid, cases[pid], provider, j, not args.no_files)
        except Exception as exc:  # one broken PR must not lose the rest of a long run
            print(f"  skipped: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
            continue
        _report(done[pid])
        judge.write_results(out, date, args.model, args.subset, jm, done, False)
    print(f"groq calls: {j.calls}")
    ok = all(i in done for i in ids)  # False if any PR was skipped by an error
    return judge.write_results(out, date, args.model, args.subset, jm, done, ok)


def _report(r: dict[str, Any]) -> None:
    c = r["profiles"]["core"]
    note = (
        "" if r["judge_complete"] else f"  JUDGE INCOMPLETE ({r['judge_errors']} failed): excluded"
    )
    print(
        f"  {r['review_seconds']}s  cands={r['candidates']} "
        f"tp={c['tp']} fp={c['fp']} fn={c['fn']}{note}",
        flush=True,
    )


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=Path(__file__).parent / "config.toml")
    p.add_argument("--subset", default="all", help="'all' or a name from [subsets] in the config")
    p.add_argument("--dry-run", action="store_true", help="list PRs and judge config, then exit")
    p.add_argument("--model", help="litellm model id (default: [model] default in config)")
    p.add_argument("--results-dir", type=Path, default=Path(__file__).parent / "results")
    p.add_argument(
        "--no-files", action="store_true", help="skip fetching changed files for context"
    )
    p.add_argument("--rejudge", type=Path, help="re-run dedup+judge on a results file's candidates")
    p.add_argument("--token-budget", type=int, default=judge.TOKEN_BUDGET, help="judge tokens/min")
    p.add_argument("--fetch", action="store_true", help="clone/update dataset at pinned commit")
    args = p.parse_args()

    cfg = tomllib.loads(args.config.read_text())
    args.model = args.model or cfg.get("model", {}).get("default", "ollama/qwen2.5-coder:7b")
    ds = cfg["dataset"]
    dataset = Path(ds["path"]).expanduser()

    if args.fetch:
        fetch(ds["repo"], ds["commit"], dataset)
        print(f"dataset at {dataset} (commit {ds['commit']})")
        return 0
    if not (dataset / "offline" / "golden_comments").is_dir():
        print(
            f"dataset missing at {dataset}; run: uv run python eval/run.py --fetch", file=sys.stderr
        )
        return 1

    cases = load_cases(dataset, args.config.parent / cfg["cases"])
    if args.rejudge:
        ids = []
    elif args.subset == "all":
        ids = list(cases)
    elif args.subset in cfg["subsets"]:
        ids = cfg["subsets"][args.subset]
    else:
        have = ", ".join(["all", *cfg["subsets"]])
        print(f"unknown subset {args.subset!r}; have: {have}", file=sys.stderr)
        return 1
    if missing := [i for i in ids if i not in cases]:
        print(f"PRs not in dataset: {', '.join(missing)}", file=sys.stderr)
        return 1

    if not args.dry_run:
        print(f"wrote {asyncio.run(run_all(cfg, ids, cases, args))}")
        return 0
    j = cfg["judge"]
    print(f"{len(ids)} PRs (subset {args.subset}):")
    for i in ids:
        print(f"  {i}  {cases[i]['pr_title']}  [{len(cases[i]['comments'])} golden]")
    state = "set" if os.environ.get(j["api_key_env"]) else "NOT set"
    print(f"judge: {j['provider']}/{j['model']}  key env {j['api_key_env']}: {state}")
    print(f"bot login: {cfg['bot_login']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
