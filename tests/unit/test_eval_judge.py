"""Pure parts of the eval judge and adapter: score math, parsing, key handling, file shape."""

import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
judge = importlib.import_module("judge")
adapter = importlib.import_module("adapter")

GOLD = [
    {"comment": "g0", "severity": "High", "category": "bug"},
    {"comment": "g1", "severity": "Low", "category": "style"},
    {"comment": "g2", "severity": "High", "category": "security"},
]


def m(*pairs: tuple[int, int]) -> dict[tuple[int, int], dict[str, object]]:
    return {p: {"match": True, "confidence": 0.9} for p in pairs}


def test_score_counts_matched_goldens_and_unmatched_candidates() -> None:
    # keys are (golden, candidate): g0-c0 and g2-c1 match, c2 matches nothing
    r = judge.score(GOLD, ["c0", "c1", "c2"], m((0, 0), (2, 1)), None, "all")
    assert (r["tp"], r["fp"], r["fn"]) == (2, 1, 1)
    assert r["precision"] == pytest.approx(2 / 3)
    assert r["recall"] == pytest.approx(2 / 3)
    assert r["f1"] == pytest.approx(2 / 3)


def test_dedup_siblings_of_a_matched_candidate_are_not_false_positives() -> None:
    r = judge.score(GOLD, ["c0", "c1"], m((0, 0)), [[0, 1]], "all")
    assert (r["tp"], r["fp"]) == (1, 0)


def test_core_profile_ignores_matches_on_excluded_categories() -> None:
    # g1 is style: excluded from core. Matching it is neither a TP nor an FP.
    r = judge.score(GOLD, ["c0"], m((1, 0)), None, "core")
    assert (r["tp"], r["fp"], r["fn"]) == (0, 0, 2)


def test_no_candidates_scores_zero_without_dividing_by_zero() -> None:
    r = judge.score(GOLD, [], {}, None, "core")
    assert (r["precision"], r["recall"], r["f1"], r["fn"]) == (0.0, 0.0, 0.0, 2)


def test_aggregate_is_micro_averaged() -> None:
    a = {"tp": 1, "fp": 1, "fn": 0}
    b = {"tp": 1, "fp": 0, "fn": 2}
    r = judge.aggregate([a, b])
    assert (r["tp"], r["fp"], r["fn"]) == (2, 1, 2)
    assert r["precision"] == pytest.approx(2 / 3) and r["recall"] == pytest.approx(0.5)


def test_parse_groups_requires_each_index_exactly_once() -> None:
    assert judge.parse_groups('```json\n{"groups": [[0, 2], [1]]}\n```', 3) == [[0, 2], [1]]
    assert judge.parse_groups('{"groups": [[0], [0]]}', 2) is None
    assert judge.parse_groups("nope", 2) is None


def test_judge_model_id_maps_to_groq_litellm_name() -> None:
    assert judge.litellm_model("groq", "gpt-oss-120b") == "groq/openai/gpt-oss-120b"
    assert judge.litellm_model("groq", "llama-3.3-70b-versatile") == "groq/llama-3.3-70b-versatile"


def test_key_comes_from_env_then_file_and_is_never_in_error_text(tmp_path: Path) -> None:
    f = tmp_path / "k.env"
    f.write_text("OTHER=1\nEVAL_K=from-file-secret\n")
    assert judge.load_key("EVAL_K", f, {"EVAL_K": "from-env"}) == "from-env"
    assert judge.load_key("EVAL_K", f, {}) == "from-file-secret"
    with pytest.raises(RuntimeError) as e:
        judge.load_key("MISSING_K", f, {})
    assert "from-file-secret" not in str(e.value) and "MISSING_K" in str(e.value)


def test_results_file_shape_names_judge_and_has_no_key(tmp_path: Path) -> None:
    prs = {
        "o/a#1": {
            "review_seconds": 2.0,
            "candidates": 2,
            "goldens": 3,
            "profiles": {"core": {"tp": 1, "fp": 1, "fn": 2}},
        }
    }
    out = judge.write_results(
        tmp_path, "2026-12-11", "ollama/q:7b", "smoke10", ("groq", "gpt-oss-120b"), prs, True
    )
    assert out.name == "2026-12-11-ollama_q_7b-smoke10.json"
    data = json.loads(out.read_text())
    assert data["judge"] == {"provider": "groq", "model": "gpt-oss-120b"}
    assert data["model"] == "ollama/q:7b" and data["complete"] is True
    assert data["overall"]["core"]["tp"] == 1
    assert data["overall"]["mean_review_seconds"] == 2.0
    assert data["overall"]["candidates"] == 2 and data["overall"]["goldens"] == 3
    assert "o/a#1" in data["prs"]


def test_findings_convert_to_martian_candidates() -> None:
    from pr_review.engine.models import Finding

    f = Finding(
        severity="MAJOR", category="correctness", file_path="a/b.py", line_start=3, line_end=4,
        summary="Divide by zero", rationale="n can be 0.", confidence=0.9,
    )  # fmt: skip
    (c,) = adapter.to_candidates([f])
    assert "Divide by zero" in c["text"] and "n can be 0." in c["text"]
    assert c["path"] == "a/b.py" and c["line"] == 3


# --- batched judging, throttle, completeness, resume (T-49) ---------------------------------
def test_parse_matches_reads_candidate_numbers_and_rejects_bad_ones() -> None:
    out = '```json\n{"matches":[{"candidate":2,"confidence":0.8,"reasoning":"r"}]}\n```'
    assert judge.parse_matches(out, 3) == {2: {"confidence": 0.8, "reasoning": "r"}}
    assert judge.parse_matches('{"matches": []}', 3) == {}
    assert judge.parse_matches('{"matches":[{"candidate":9}]}', 3) is None
    assert judge.parse_matches("nope", 3) is None


def test_throttle_waits_so_rolling_minute_stays_under_budget() -> None:
    now = [0.0]
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    t = judge.Throttle(1000, clock=lambda: now[0], sleep=sleep)
    import asyncio

    async def go() -> None:
        await t.acquire(600)
        await t.acquire(300)  # 900 <= 1000: no wait
        assert slept == []
        now[0] = 10.0
        await t.acquire(600)  # must wait for the 600 at t=0 to leave the window
        assert slept and now[0] >= 60.0

    asyncio.run(go())


def test_pair_matches_maps_each_golden_result_to_golden_candidate_pairs() -> None:
    got = [{1: {"confidence": 0.9}}, {}]
    res, failed = judge.pair_matches(got)
    assert failed == 0
    assert res == {(0, 1): {"match": True, "confidence": 0.9}}


def test_failed_golden_is_reported_not_counted_as_a_miss() -> None:
    res, failed = judge.pair_matches([None, {0: {"confidence": 0.8}}])
    assert failed == 1
    assert set(res) == {(1, 0)}


def test_load_done_treats_a_truncated_results_file_as_empty(tmp_path: Path) -> None:
    f = tmp_path / "r.json"
    f.write_text('{"prs": {"a": {"judge_comp')
    assert judge.load_done(f) == {}


def test_write_results_leaves_no_temp_file_and_round_trips(tmp_path: Path) -> None:
    pr = {
        "judge_complete": True,
        "review_seconds": 1.0,
        "candidates": 1,
        "goldens": 1,
        "profiles": {"all": {"tp": 1, "fp": 0, "fn": 0}},
    }
    out = judge.write_results(tmp_path, "d", "m", "s", ("groq", "x"), {"a": pr}, True)
    assert [p.name for p in tmp_path.iterdir()] == [out.name]
    assert set(judge.load_done(out)) == {"a"}


def test_candidate_text_collapses_whitespace_in_rationale() -> None:
    from pr_review.engine.models import Finding

    f = Finding(
        file_path="a.py",
        line_start=3,
        line_end=3,
        severity="MAJOR",
        category="correctness",
        summary="s",
        rationale="line one\n\n  line   two",
        confidence=0.9,
    )
    (c,) = adapter.to_candidates([f])
    assert "\n" not in c["text"] and c["text"].endswith("line one line two")


def test_incomplete_pr_is_excluded_from_overall_and_counted(tmp_path: Path) -> None:
    base = {"review_seconds": 1.0, "candidates": 1, "goldens": 1}
    prs = {
        "o/a#1": {
            **base,
            "judge_complete": True,
            "profiles": {"core": {"tp": 1, "fp": 0, "fn": 0}},
        },
        "o/a#2": {
            **base,
            "judge_complete": False,
            "profiles": {"core": {"tp": 0, "fp": 1, "fn": 1}},
        },
    }
    out = judge.write_results(tmp_path, "d", "m", "s", ("groq", "x"), prs, True)
    data = json.loads(out.read_text())
    assert data["overall"]["core"]["fn"] == 0
    assert data["prs_scored"] == 1 and data["prs_excluded"] == 1
    assert data["method"] == "Martian criteria, batched per golden (free-tier adaptation)"
    assert judge.load_done(out) == {"o/a#1": prs["o/a#1"]}
    assert judge.load_done(tmp_path / "missing.json") == {}
