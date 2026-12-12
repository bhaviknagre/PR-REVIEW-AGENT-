"""eval/README-facts.md records the T-50 spike answers, pinned to what the repo actually uses."""

import tomllib
from pathlib import Path

EVAL = Path(__file__).resolve().parents[2] / "eval"
FACTS = (EVAL / "README-facts.md").read_text()


def test_martian_licence_and_pinned_commit_match_config() -> None:
    commit = tomllib.loads((EVAL / "config.toml").read_text())["dataset"]["commit"]
    assert "Martian dataset licence: MIT" in FACTS
    assert commit in FACTS


def test_tree_sitter_language_pack_licence_recorded() -> None:
    assert "tree-sitter-language-pack licence: MIT" in FACTS


def test_installation_token_answers_recorded() -> None:
    assert "minimizeComment: allowed" in FACTS
    assert "resolveReviewThread: FORBIDDEN" in FACTS
