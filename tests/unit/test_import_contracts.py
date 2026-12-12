"""Import contracts (.importlinter): they hold today, and a forbidden engine import breaks them."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _lint(cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(Path(sys.executable).parent / "lint-imports")],
        cwd=cwd,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )


def test_contracts_pass() -> None:
    r = subprocess.run(["uv", "run", "lint-imports"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_forbidden_engine_import_fails(tmp_path: Path) -> None:  # AC-45
    shutil.copytree(
        ROOT / "src" / "pr_review",
        tmp_path / "src" / "pr_review",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy(ROOT / ".importlinter", tmp_path / ".importlinter")
    with (tmp_path / "src" / "pr_review" / "engine" / "diff.py").open("a") as f:
        f.write("\nimport httpx  # noqa\n")
    r = _lint(tmp_path, PYTHONPATH=str(tmp_path / "src"))
    assert r.returncode != 0 and "engine-is-pure BROKEN" in r.stdout
