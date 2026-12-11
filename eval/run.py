"""Offline eval runner (FR-43): load Martian PRs and our cases, select a subset.

Model and judge runs arrive in T-49; for now only --fetch and --dry-run do anything.
"""

import argparse
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any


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


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=Path(__file__).parent / "config.toml")
    p.add_argument("--subset", default="all", help="'all' or a name from [subsets] in the config")
    p.add_argument("--dry-run", action="store_true", help="list PRs and judge config, then exit")
    p.add_argument("--fetch", action="store_true", help="clone/update dataset at pinned commit")
    args = p.parse_args()

    cfg = tomllib.loads(args.config.read_text())
    ds = cfg["dataset"]
    dataset = Path(ds["path"]).expanduser()

    if args.fetch:
        fetch(ds["repo"], ds["commit"], dataset)
        print(f"dataset at {dataset} (commit {ds['commit']})")
        return 0
    if not args.dry_run:
        print("model/judge runs are not implemented yet (T-49); use --dry-run", file=sys.stderr)
        return 2
    if not (dataset / "offline" / "golden_comments").is_dir():
        print(
            f"dataset missing at {dataset}; run: uv run python eval/run.py --fetch", file=sys.stderr
        )
        return 1

    cases = load_cases(dataset, args.config.parent / cfg["cases"])
    if args.subset == "all":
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
