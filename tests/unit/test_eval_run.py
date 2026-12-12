"""eval/run.py through its CLI, against a small on-disk dataset in the real Martian format."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

RUN = Path(__file__).resolve().parents[2] / "eval" / "run.py"
REAL_CONFIG = RUN.parent / "config.toml"


def pr(url: str, title: str) -> dict[str, object]:
    return {
        "pr_title": title,
        "url": url,
        "comments": [{"comment": "bug", "severity": "High", "category": "bug"}],
    }


def make_dataset(root: Path) -> None:
    gc = root / "offline" / "golden_comments"
    gc.mkdir(parents=True)
    (gc / "a.json").write_text(
        json.dumps(
            [
                pr("https://github.com/o/a/pull/1", "First"),
                pr("https://github.com/o/a/pull/2", "Second"),
            ]
        )
    )
    (gc / "b.json").write_text(json.dumps([pr("https://github.com/o/b/pull/3", "Third")]))


def make_config(tmp: Path, extra: str = "") -> Path:
    cfg = tmp / "config.toml"
    cfg.write_text(
        f"""
bot_login = "bot[bot]"
cases = "cases"
[dataset]
path = "{tmp / "data"}"
repo = "{tmp / "upstream"}"
commit = "HEAD"
[judge]
provider = "groq"
model = "judge-x"
api_key_env = "EVAL_TEST_KEY"
[subsets]
two = ["o/a#2", "o/b#3"]
{extra}
"""
    )
    return cfg


def run(*args: str, key: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "EVAL_TEST_KEY"}
    if key:
        env["EVAL_TEST_KEY"] = key
    return subprocess.run(
        [sys.executable, str(RUN), *args], capture_output=True, text=True, env=env
    )


def test_dry_run_lists_subset_and_judge_config(tmp_path: Path) -> None:
    make_dataset(tmp_path / "data")
    cfg = make_config(tmp_path)
    r = run("--config", str(cfg), "--subset", "two", "--dry-run", key="s3cret")
    assert r.returncode == 0, r.stderr
    assert "o/a#2" in r.stdout and "Second" in r.stdout and "o/b#3" in r.stdout
    assert "o/a#1" not in r.stdout
    assert "judge-x" in r.stdout and "groq" in r.stdout
    assert "EVAL_TEST_KEY" in r.stdout and "set" in r.stdout
    assert "s3cret" not in r.stdout + r.stderr


def test_dry_run_reports_unset_key(tmp_path: Path) -> None:
    make_dataset(tmp_path / "data")
    r = run("--config", str(make_config(tmp_path)), "--subset", "two", "--dry-run")
    assert "NOT set" in r.stdout


def test_all_loads_dataset_and_own_cases(tmp_path: Path) -> None:
    make_dataset(tmp_path / "data")
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "csharp.json").write_text(
        json.dumps([pr("https://github.com/me/cs/pull/9", "Own C# case")])
    )
    r = run("--config", str(make_config(tmp_path)), "--subset", "all", "--dry-run")
    assert r.returncode == 0, r.stderr
    for pid in ("o/a#1", "o/a#2", "o/b#3", "me/cs#9"):
        assert pid in r.stdout
    assert "4 PRs" in r.stdout


def test_missing_dataset_says_how_to_fetch(tmp_path: Path) -> None:
    r = run("--config", str(make_config(tmp_path)), "--subset", "two", "--dry-run")
    assert r.returncode != 0
    assert "--fetch" in r.stderr


def test_unknown_subset_or_pr_fails(tmp_path: Path) -> None:
    make_dataset(tmp_path / "data")
    cfg = make_config(tmp_path, 'bad = ["o/a#99"]')
    assert run("--config", str(cfg), "--subset", "nope", "--dry-run").returncode != 0
    r = run("--config", str(cfg), "--subset", "bad", "--dry-run")
    assert r.returncode != 0 and "o/a#99" in r.stderr


def test_fetch_clones_pinned_commit(tmp_path: Path) -> None:
    up = tmp_path / "upstream"
    make_dataset(up)
    git = ["git", "-C", str(up), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    r = run("--config", str(make_config(tmp_path)), "--fetch")
    assert r.returncode == 0, r.stderr
    r = run("--config", str(tmp_path / "config.toml"), "--subset", "two", "--dry-run")
    assert r.returncode == 0, r.stderr


def _real_dataset() -> Path:
    with REAL_CONFIG.open("rb") as f:
        return Path(tomllib.load(f)["dataset"]["path"]).expanduser()


@pytest.mark.skipif(
    not (_real_dataset() / "offline" / "golden_comments").is_dir(),
    reason="Martian dataset not downloaded (uv run python eval/run.py --fetch)",
)
def test_real_config_smoke10_is_ten_prs() -> None:
    r = run("--config", str(REAL_CONFIG), "--subset", "smoke10", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "10 PRs" in r.stdout and "gpt-oss-120b" in r.stdout
