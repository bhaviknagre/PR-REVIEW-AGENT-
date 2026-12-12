"""Adapter on a tiny on-disk diff with real local Ollama; real Groq judge if a key exists."""

import importlib
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
adapter = importlib.import_module("adapter")
judge = importlib.import_module("judge")

pytestmark = [pytest.mark.llm, pytest.mark.anyio]
MODEL = "ollama/qwen2.5-coder:0.5b"
DIFF = """diff --git a/calc.py b/calc.py
index 1111111..2222222 100644
--- a/calc.py
+++ b/calc.py
@@ -1,3 +1,5 @@
 def average(xs):
-    return sum(xs) / max(len(xs), 1)
+    total = sum(xs)
+    return total / len(xs)
+
"""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _ollama_up() -> bool:
    try:
        urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3).read()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not _ollama_up(), reason="Ollama is not running on localhost:11434")
async def test_adapter_reviews_a_diff_and_emits_martian_candidates(tmp_path: Path) -> None:
    (tmp_path / "calc.py").write_text(
        "def average(xs):\n    total = sum(xs)\n    return total / len(xs)\n\n"
    )
    findings, stats = await adapter.review(adapter.make_provider(MODEL), DIFF, tmp_path)
    assert stats["chunks"] == 1 and stats["failed_chunks"] <= 1
    cands = adapter.to_candidates(findings)
    assert all(isinstance(c["text"], str) and c["text"] and c["path"] == "calc.py" for c in cands)
    assert all(isinstance(c["line"], int) for c in cands)


KEY_FILE = Path("~/.config/pr-review-agent/groq.env").expanduser()


def _key() -> str | None:
    try:
        return judge.load_key("GROQ_API_KEY", KEY_FILE)
    except RuntimeError:
        return None


@pytest.mark.skipif(_key() is None, reason="no GROQ_API_KEY in env or the Groq key file")
async def test_real_groq_judge_matches_same_issue_and_rejects_unrelated() -> None:
    key = _key()
    assert key
    j = judge.Judge("groq", "gpt-oss-120b", key)
    goldens = [{"comment": "average() divides by zero for an empty list", "category": "bug"}]
    cands = ["calc.py:3: average divides by len(xs), which is 0 for empty input", "Rename variable"]
    got, failed = await j.match_all(goldens, cands)
    assert failed == 0
    assert got[(0, 0)]["match"] is True and (0, 1) not in got
