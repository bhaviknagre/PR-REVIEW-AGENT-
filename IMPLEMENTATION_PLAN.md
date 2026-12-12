# IMPLEMENTATION_PLAN — pr-review v2

Planning document only (not `.genesis/PLAN.md`). Each task maps 1:1 to a later `genesis task add`. The v1 plan (M0–M9, T-01..T-47) is in git history; v2 continues numbering at T-48.

## Intro
- **Objective:** Turn the v1 prototype into a self-hosted GitHub App reviewer installed with one command and two clicks: repo-map-aware engine with a verify pass, incremental review, auto-resolve, conversation and memory, linter and CI signals, setup page, dashboard, and per-release measured precision (Martian benchmark). Source of truth: `SPEC.md` (v2) and `.agents/artifacts/pr-review-0-to-1/{05-tdd,06-structure-outline}-pr-review-product.md`.
- **Stack:** Python 3.12, FastAPI, Pydantic v2, Postgres as the only stateful dependency (queue via `SELECT ... FOR UPDATE SKIP LOCKED` + LISTEN/NOTIFY; no Redis, no ARQ), SQLAlchemy 2 + Alembic, LiteLLM (Ollama default), tree-sitter language pack, Jinja + vendored HTMX, Fernet (cryptography), argon2, rootless Docker sandbox (opt-in), uv, pytest, ruff, mypy, import-linter, pip-audit.
- **Layout (`src/pr_review/`, target):** `web/` (+`setup/`, templates, static) `jobs/` `engine/` (pure; `prompts/`) `github/` `git/` `signals/` `llm/` `store/` `checks/` `sandbox/` `core/`; `eval/` at repo root. One `app` image, `ROLE=all|web|worker`. Tests in `tests/{unit,integration,e2e,perf,load}/`. Before M11 the old packages (`api connectors pipeline runner parsers review storage`) still exist; tasks that move files list both old and new directories.
- **Conventions:**
  - From M11: one branch and one PR per milestone into `v2`, with one owner review of that PR (owner decision 2026-12-12, DECISION-965cc651; T-48..T-50 used per-task PRs). Build every task of the milestone with its own gates and one commit each, run the milestone checks once, push, open the PR and stop; the owner reviews and merges, CI must be green, then the owner says go. PR titles and commit messages say what changed in plain words (task IDs only in the body). Risk medium/high tasks get the `independent-review` gate automatically; it is recorded against the milestone PR review. Gate IDs: `tests`, `lint`, `types`, plus `imports` from T-53.
  - **Real tests, not mocks:** real Postgres, real local model (CI runs `qwen2.5-coder:0.5b`), local fault servers serving recorded GitHub responses (`tests/integration/fault_server.py`). The engine is tested purely on fixture repos with no model for deterministic parts. Docker-dependent tests carry marker `docker`; live sandbox-repo tests carry `e2e`.
  - **Engine purity:** `engine/` imports only the `ModelClient` protocol and its own types; enforced by import-linter (`engine-is-pure`, `layers` contracts) from T-53 on.
  - **Test-first:** every behaviour is written test-first following Matt Pocock's `tdd` skill (red, green, refactor), one vertical slice at a time.
  - **Per phase:** an HTML explain-diff report (`explain-diff-html` skill, saved under `.genesis/explanations/`) at L4 VERIFY; user-facing phases (M12, M16, M17, M19, M20) also get a live sandbox-repo demo for the owner.
  - No TODOs, stubs or pseudocode in final code (`scripts/check_no_todos.sh`). Never commit `.genesis/`.

## Milestones
| M | Name (= outline Phase) | Tasks |
|---|---|---|
| M10 | Phase 1: Quality is measurable — eval harness and baseline | T-48..T-50 |
| M11 | Phase 2: Code has its target shape — packages moved, boundaries enforced, dead code gone | T-51..T-53 |
| M12 | Phase 3: One app container on Postgres — Redis removed, job handlers in place | T-54..T-59 |
| M13 | Phase 4: Repos are mirrored once and checked out per job | T-60..T-62 |
| M14 | Phase 5: The new engine reviews with real code context | T-63..T-68 |
| M15 | Phase 6: Findings are verified before posting, and the default model is chosen | T-69..T-74 |
| M16 | Phase 7: The bot follows the PR's life — incremental review, auto-resolve, drafts, closes, check run | T-75..T-80 |
| M17 | Phase 8: The bot converses and remembers — replies, commands, rules, learnings | T-81..T-86 |
| M18 | Phase 9: Linters and CI results add facts | T-87..T-90 |
| M19 | Phase 10: Install is one command and two clicks | T-91..T-96 |
| M20 | Phase 11: The dashboard shows value and health | T-97..T-100 |
| M21 | Phase 12: Release-ready — hardening, timed first-time install, release gate | T-101..T-105 |

Long Docker/LLM gates run as `genesis gate . <id> --timeout 600000` (Genesis timeout, ms). Gate shorthand: `L` = `uv run ruff check src tests`, `T` = `uv run mypy src`, `I` = `uv run lint-imports` (from T-53). Every task also runs L and T (and I from T-53) unless stated; the Gate column lists only the task's own pytest selection or command. Long docker/LLM/Postgres gates note `--timeout 600000`. Standard checks at each milestone end (after every task is green): `L && T && I && uv run pytest -m "not load and not perf" --cov=pr_review --cov-fail-under=85 && uv run pip-audit && bash scripts/check_no_todos.sh`.

## Tasks
### M10 Quality is measurable
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-48 | `eval/run.py` offline runner: loads Martian PRs (all or `smoke10`), reads `eval/config.toml` (judge model, bot login, subset), `--dry-run` lists 10 PRs and the judge config | low | - | `eval/run.py`, `eval/config.toml`, `eval/cases/`, `tests/unit/test_eval_run.py`, `pyproject.toml`, `uv.lock` | FR-43, AC-41 | `uv run pytest tests/unit/test_eval_run.py -q`; `uv run python eval/run.py --subset smoke10 --dry-run` |
| T-49 | Baseline adapter feeds each PR's diff and checkout to today's `analyze_chunk` path, writes comments in Martian format, runs dedup + Groq `gpt-oss-120b` judge (key from `~/.config/pr-review-agent`, never repo) and writes precision/recall/F/review time to `eval/results/`, naming the judge | medium | T-48 | `eval/run.py`, `eval/judge.py`, `eval/adapter.py`, `eval/results/`, `tests/unit/test_eval_judge.py`, `tests/integration/test_eval_adapter.py`, `tests/unit/test_eval_run.py`, `IMPLEMENTATION_PLAN.md`, `pyproject.toml`, `uv.lock` | FR-43, NFR-6, AC-41 | `uv run pytest tests/unit/test_eval_judge.py tests/integration/test_eval_adapter.py -q` |
| T-50 | Spike facts recorded in `eval/README-facts.md`: Martian dataset licence, tree-sitter-language-pack licence, installation token vs `resolveReviewThread`/`minimizeComment` (verified against dev App) | low | T-48 | `eval/README-facts.md`, `tests/unit/test_eval_facts.py` | FR-10, FR-13, FR-26, FR-43 | `uv run pytest tests/unit/test_eval_facts.py -q` |

Manual verification (owner, L4): full baseline run completes and the results file shows precision, recall and F for today's reviewer; the three spike answers are recorded (if one blocks the design, stop and revise the TDD with the owner).

### M11 Target shape
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-51 | Mechanical move, no behaviour change: `api/`→`web/`, `connectors/github/`→`github/` (`connectors/base.py` kept as the connector protocol inside `github/`), `storage/`→`store/` (migrations path updated in `alembic.ini`), `pipeline/`→`jobs/`; imports and tests updated | medium | T-50 | `src/pr_review`, `alembic.ini`, `Dockerfile`, `pyproject.toml`, `tests` | NFR-16 | `uv run pytest tests/unit -q`; `uv run pytest tests/integration -q -m "not docker"` |
| T-52 | Mechanical move, no behaviour change: `runner/workspace.py`→`git/`, other `runner/*`→`sandbox/`, `parsers/{lint,tests,coverage}.py`→`signals/`, `parsers/{diff,chunker,context}.py`, `llm/analyze.py` and `review/*`→`engine/` (as-is); imports and tests updated | high | T-51 | `src/pr_review`, `alembic.ini`, `Dockerfile`, `pyproject.toml`, `tests`, `eval/adapter.py`, `README.md`, `IMPLEMENTATION_PLAN.md` | NFR-16, NFR-18 | `uv run pytest tests/unit -q`; `uv run pytest tests/integration -q -m "not docker"` |
| T-53 | `.importlinter` with `engine-is-pure` and `layers` contracts passing in CI (today's known violations listed as named exceptions, each marked with the milestone that removes it; owner decision 2026-12-12); deletes triage role/`llm_triage_model`, `GitHubClient.fetch_files` and its cap; wires `logging.bind(job_id, delivery_id, stage)` at job and stage start; installation token request scoped to `contents: read, pull_requests: write`; `ModelClient` protocol lives in `engine/` | high | T-52 | `.importlinter`, `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `src/pr_review/engine`, `src/pr_review/llm`, `src/pr_review/github`, `src/pr_review/jobs`, `src/pr_review/core`, `tests/unit/test_import_contracts.py`, `tests/unit/test_log_bind.py`, `tests/unit/test_github_auth.py`, `tests/unit/test_provider.py`, `tests/unit/test_settings.py`, `tests/unit/test_guard.py`, `tests/unit/test_aggregate.py`, `tests/unit/test_budget.py`, `tests/unit/test_summary.py`, `tests/unit/test_analyze.py`, `tests/unit/test_github_client.py`, `tests/integration/test_llm_real.py`, `tests/integration/test_stages.py`, `tests/load/stubs.py`, `tests/e2e/test_full_flow.py`, `README.md`, `.env.example`, `IMPLEMENTATION_PLAN.md` | NFR-16, NFR-18, NFR-12, FR-10, AC-45 | `uv run lint-imports`; `uv run pytest tests/unit/test_import_contracts.py tests/unit/test_log_bind.py tests/unit/test_github_auth.py -q`; `bash -c '! grep -rn "triage\|fetch_files" src'` |

Manual verification (owner): skims the new tree and confirms names read as the product.

### M12 One app container on Postgres
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-54 | Migration `0002_jobs_kind` adds `jobs.kind`, `payload`, `dedupe_key` (unique), `run_after`; models and repositories updated; downgrade-safe test on real Postgres | high | T-53 | `src/pr_review/store`, `tests/integration/test_migration_0002.py`, `tests/integration/test_storage_postgres.py` | FR-37, FR-39, NFR-11 | `uv run pytest tests/integration/test_migration_0002.py tests/integration/test_storage_postgres.py -q` |
| T-55 | `jobs/queue.py` replaces arq: `enqueue(kind, payload, dedupe_key, delay)`, `claim` (SKIP LOCKED + lease), `wait_for_work` (LISTEN `jobs_ready`, 30 s poll); sweeper honours `run_after`; dedupe on delivery id and per-kind key; new SHA supersedes older review jobs | high | T-54 | `src/pr_review/jobs`, `tests/integration/test_queue_postgres.py`, `tests/integration/test_recovery.py`, `tests/unit/test_idempotency.py`, `tests/unit/test_state_machine.py` | FR-37, FR-8, NFR-7, NFR-8, AC-35, AC-8 | `uv run pytest tests/integration/test_queue_postgres.py tests/integration/test_recovery.py tests/unit/test_idempotency.py -q` |
| T-56 | `jobs/handlers.py` `Handler` protocol, `HANDLERS={"review": ReviewHandler}` wrapping today's seven stages unchanged, runner loop with `ROLE=all\|web\|worker`, retry with backoff and dead-letter per kind | high | T-55 | `src/pr_review/jobs`, `src/pr_review/web`, `src/pr_review/core/settings.py`, `tests/unit/test_handlers.py`, `tests/unit/test_dead_letter.py`, `tests/integration/test_stages.py`, `tests/integration/test_recovery.py`, `tests/unit/test_state_machine.py`, `tests/unit/test_app_wiring.py` | FR-38, FR-5, AC-36 | `uv run pytest tests/unit/test_handlers.py tests/unit/test_dead_letter.py tests/integration/test_stages.py tests/integration/test_recovery.py -q` |
| T-57 | In-process token-bucket webhook rate limiter per source IP and installation honouring configurable `trusted_proxies`; returns 429 with `Retry-After`; `web/ratelimit.py` replaces the Redis limiter | medium | T-56 | `src/pr_review/web`, `src/pr_review/core/settings.py`, `tests/unit/test_ratelimit.py`, `tests/unit/test_app_wiring.py`, `tests/unit/test_webhook_events.py`, `tests/unit/test_webhook_signature.py` | FR-9, AC-9 | `uv run pytest tests/unit/test_ratelimit.py -q` |
| T-58 | Remove `arq`, `redis`, `fakeredis` and Redis config; Dockerfile single `app` image with `ROLE`; `docker-compose.yml` defines `app` and `postgres` plus `ollama` and `sandbox` profiles (`SANDBOX_WORK_DIR` fix into `sandbox` profile); `.env.example` updated | medium | T-57 | `Dockerfile`, `docker-compose.yml`, `.env.example`, `docker`, `pyproject.toml`, `uv.lock`, `src/pr_review/jobs`, `src/pr_review/web`, `src/pr_review/core/settings.py`, `tests/unit/test_settings.py`, `tests/unit/test_admin.py`, `tests/unit/test_app_wiring.py`, `tests/unit/test_install_allowlist.py`, `tests/unit/test_observability.py`, `tests/unit/test_state_machine.py`, `tests/unit/test_webhook_events.py`, `tests/unit/test_webhook_signature.py`, `tests/integration/test_stages.py`, `tests/e2e/test_full_flow.py`, `tests/load`, `tests/perf`, `README.md`, `tests/integration/test_queue_postgres.py` | FR-5, AC-5, NFR-19 | `docker compose config -q`; `test "$(docker compose config --services \| sort \| tr '\n' ' ')" = "app postgres "`; `bash -c '! grep -rn "redis\|arq" src pyproject.toml'`; `uv run pytest tests/unit/test_settings.py -q` |
| T-59 | Existing e2e full-flow test runs on the new stack (app + Postgres, no Redis) and posts one review on the sandbox repo; real-service suite run in CI without mocks | medium | T-58 | `tests/e2e`, `tests/conftest.py`, `.github/workflows/ci.yml` | NFR-17, AC-46 | `uv run pytest -m e2e tests/e2e/test_full_flow.py -q` |

Manual verification (owner): `docker compose up` shows exactly `app` and `postgres` running healthy; live sandbox demo of one PR reviewed on the new stack.

### M13 Mirrors and worktrees
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-60 | `git/mirror.py` `Mirrors.fetch`: one bare mirror per repo, incremental fetch of PR head and base, per-repo lock, hardening carried over (no hooks, symlinks off, askpass token, HTTPS only, size cap) | high | T-59 | `src/pr_review/git`, `tests/integration/test_mirror.py`, `tests/integration/test_workspace.py` | FR-11, NFR-2, AC-11 | `uv run pytest tests/integration/test_mirror.py tests/integration/test_workspace.py -q` |
| T-61 | `Mirrors.worktree` async context manager: temp worktree at head commit, HEAD verified against expected SHA, removed on success and error; two concurrent worktrees of different commits isolated; token never in `.git/config` | high | T-60 | `src/pr_review/git`, `tests/integration/test_mirror.py` | FR-11, NFR-2, AC-11 | `uv run pytest tests/integration/test_mirror.py -q` |
| T-62 | `ReviewHandler` stages use `worktree()` in place of the old per-job clones; old workspace module removed | medium | T-61 | `src/pr_review/jobs`, `src/pr_review/git`, `tests/integration/test_stages.py`, `tests/integration/test_leakage.py` | FR-11, FR-38, NFR-5 | `uv run pytest tests/integration/test_stages.py tests/integration/test_leakage.py -q` |

Manual verification: none.

### M14 New engine with real code context
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-63 | `llm.Provider.call(role, prompt_id, messages, schema)` returns `Parsed[T] \| CallFailed` for roles generate/verify/chat; `ModelInfo` (context, output limit, JSON reliability, cost) from presets and capacity probe; one repair re-ask; `llm_calls` gains `role`, `prompt_id`, `schema_ok` via new revision; temperature 0, `num_ctx` from `ModelInfo` | high | T-62 | `src/pr_review/llm`, `src/pr_review/engine`, `src/pr_review/store`, `tests/unit/test_provider.py`, `tests/integration/test_llm_real.py`, `tests/integration/test_llm_calls_table.py` | FR-23, FR-24, AC-22, NFR-13 | `uv run pytest tests/unit/test_provider.py tests/integration/test_llm_real.py tests/integration/test_llm_calls_table.py -q` |
| T-64 | `engine/plan.py`: diff to file/symbol groups, skips binary/generated/lock/vendored/ignored, groups sized from `ModelInfo`, per-group and per-review token budgets, risk-ordered when budget runs out | medium | T-63 | `src/pr_review/engine`, `tests/unit/test_plan.py`, `tests/fixtures/repos` | FR-12, AC-12 | `uv run pytest tests/unit/test_plan.py -q` |
| T-65 | `engine/repomap.py`: pinned tree-sitter pack indexes definitions and references for Python, JS/TS, Go, Java, C#, Rust; ranks callers/callees/types/tests of changed symbols; token-trimmed; cached per (repo, commit) with LRU; other languages diff-level with summary note | high | T-64 | `src/pr_review/engine`, `pyproject.toml`, `uv.lock`, `tests/fixtures/repos`, `tests/unit/test_repomap.py` | FR-13, AC-13, NFR-14 | `uv run pytest tests/unit/test_repomap.py -q` |
| T-66 | `engine/context.py` builds per-group context (PR title, description, linked issue, enclosing symbol, repo map, rules, learnings placeholders empty until M17) and `engine/generate.py` makes one call per group with nonce-delimited untrusted data under fixed system prompt, `engine/prompts/generate.v1.md`, schema `Finding[]`, groups parallel up to concurrency cap | high | T-65 | `src/pr_review/engine`, `src/pr_review/llm`, `tests/unit/test_context.py`, `tests/unit/test_generate.py`, `tests/integration/test_generate_real.py` | FR-14, FR-15, FR-20, AC-12, AC-14 | `uv run pytest tests/unit/test_context.py tests/unit/test_generate.py tests/integration/test_generate_real.py -q` |
| T-67 | `engine/findings.py`: Finding v2 with fingerprint (file, enclosing symbol, category, normalised title), `check_evidence` drops candidates whose quote differs from head file at `line_start`, `dedupe` merges across categories, confidence bar | medium | T-66 | `src/pr_review/engine`, `tests/unit/test_findings.py` | FR-16, FR-18, AC-15, AC-16 | `uv run pytest tests/unit/test_findings.py -q` |
| T-68 | `engine.review(ReviewInput, model) -> ReviewOutput` wired into `ReviewHandler`'s engine stage with inline-comment posting as before; fixture repos in six languages with known diffs; model test with the CI model yields schema-valid candidates per fixture repo | high | T-67 | `src/pr_review/engine`, `src/pr_review/jobs`, `tests/fixtures/repos`, `tests/integration/test_engine_real.py`, `tests/integration/test_stages.py` | FR-38, FR-15, AC-14, NFR-18 | `uv run pytest tests/integration/test_engine_real.py tests/integration/test_stages.py -q` |

Manual verification (owner): eval smoke10 run compared with the Phase 1 baseline; direction of change recorded in `eval/results/`.

### M15 Verified findings and chosen model
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-69 | `engine/verify.py`: second pass with wider context (whole function and callers) labels each candidate `confirmed \| rejected \| uncertain`; only `confirmed` is posted; `engine/prompts/verify.v1.md` | high | T-68 | `src/pr_review/engine`, `tests/unit/test_verify.py`, `tests/integration/test_verify_real.py` | FR-17, FR-24, AC-16 | `uv run pytest tests/unit/test_verify.py tests/integration/test_verify_real.py -q` |
| T-70 | `engine/walkthrough.py`: walkthrough body (file-by-file, risk notes, CI/test status, diff-level languages, notices); inline cap 25 (secret findings exempt), off-diff findings in walkthrough, multi-line suggestion blocks, no AI style comments; each posted comment stores generate and verify `llm_call_ids` | high | T-69 | `src/pr_review/engine`, `src/pr_review/github`, `src/pr_review/store`, `tests/unit/test_walkthrough.py`, `tests/unit/test_posting.py`, `tests/unit/test_aggregate.py` | FR-18, FR-19, NFR-13, AC-16, AC-17, AC-22 | `uv run pytest tests/unit/test_walkthrough.py tests/unit/test_posting.py tests/unit/test_aggregate.py -q` |
| T-71 | Degradation: model down gives linter, CI and secret-scan findings plus "AI part missing" notice and partial check-run marker; failed file groups named in walkthrough | high | T-70 | `src/pr_review/engine`, `src/pr_review/jobs`, `src/pr_review/signals`, `tests/integration/test_degraded.py` | FR-22, NFR-10, AC-20 | `uv run pytest tests/integration/test_degraded.py -q` |
| T-72 | Resilience for the three roles: backoff with jitter honouring `Retry-After`, fallback model chain, per-model circuit breaker with cool-down, per-review budget and daily cap blocking new calls, timeouts on every external call, proven on fault servers | high | T-63 | `src/pr_review/llm`, `tests/unit/test_resilience.py`, `tests/unit/test_budget.py`, `tests/integration/fault_server.py` | FR-23, NFR-9, AC-21 | `uv run pytest tests/unit/test_resilience.py tests/unit/test_budget.py -q` |
| T-73 | C# and Rust golden cases in `eval/cases/`; CI `eval-smoke` job runs smoke10 when `engine/prompts/**` or `engine/schemas.py` changes, failing on schema errors or precision drop; injection guard test with "ignore previous instructions" PR and seeded fake secret | medium | T-69, T-49 | `eval/cases`, `eval/run.py`, `.github/workflows/ci.yml`, `tests/integration/test_injection.py` | FR-43, FR-44, FR-20, NFR-4, AC-41, AC-42, AC-18 | `uv run pytest tests/integration/test_injection.py -q`; `uv run python eval/run.py --subset smoke10 --dry-run` |
| T-74 | Two-tier model benchmark script records precision, recall, review time and peak RAM per model (laptop tier: `qwen2.5-coder:7b`, Qwen3 under 14B; server tier: `qwen3-coder:30b`, `gpt-oss-20b`) into `eval/results/`; setup recommendation table by detected tier; 500-changed-line PR timing | medium | T-73 | `eval/bench_models.py`, `eval/results/`, `src/pr_review/llm/modelinfo.py`, `tests/unit/test_bench_models.py` | FR-3, FR-43, NFR-14, AC-43 | `uv run pytest tests/unit/test_bench_models.py -q` |

Manual verification (owner): full eval on the chosen default records precision (if below 60%, owner decides to lower the target or iterate on prompts); owner reads 5 real reviews from the eval run; cloud GPU VM benchmark set up step by step with the owner; the `eval-smoke` job failing on a deliberately broken prompt is checked once on a branch.

### M16 The PR's life
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-75 | Migration `0003_pr_memory`: `pull_requests` (`last_reviewed_sha`, `state`, `check_run_id`) and `review_comments` (Finding v2, `thread_node_id`, `status`, `resolved_by_sha`, `llm_call_ids`); drops `comments`, `findings`, `test_runs`; repositories updated; Postgres migration test | high | T-70 | `src/pr_review/store`, `tests/integration/test_migration_0003.py` | FR-39, NFR-11, FR-25 | `uv run pytest tests/integration/test_migration_0003.py -q` |
| T-76 | Webhook routes `pull_request` (converted_to_draft, closed, synchronize, edited, ready_for_review), `check_run` rerequested and all listed event kinds to job kinds, unlisted events 2xx and ignored; signature still checked first; draft PRs skipped; closing, merging or converting to draft cancels active jobs and posts nothing more; `edited` refreshes intent only | high | T-75 | `src/pr_review/web`, `src/pr_review/jobs`, `src/pr_review/github`, `tests/unit/test_webhook_events.py`, `tests/unit/test_webhook_signature.py`, `tests/integration/test_cancel_closed.py` | FR-6, FR-7, FR-27, AC-6, AC-7, AC-25 | `uv run pytest tests/unit/test_webhook_events.py tests/unit/test_webhook_signature.py tests/integration/test_cancel_closed.py -q` |
| T-77 | Incremental review: diff `last_reviewed_sha..head`; force-push (not an ancestor) falls back to full PR and skips findings matching an open comment's fingerprint | high | T-75, T-76 | `src/pr_review/engine`, `src/pr_review/jobs`, `src/pr_review/git`, `tests/unit/test_incremental.py` | FR-25, FR-8, AC-23 | `uv run pytest tests/unit/test_incremental.py -q` |
| T-78 | `ReconcileHandler` and `engine/reconcile.py`: verifier checks open bot comments whose anchored lines changed; resolves fixed threads through GraphQL with "Fixed in `<sha>`", marks deleted anchors outdated, reopens ignored thread when unresolved | high | T-77 | `src/pr_review/engine`, `src/pr_review/github`, `src/pr_review/jobs`, `tests/integration/test_reconcile.py`, `tests/integration/fault_server.py` | FR-26, AC-24 | `uv run pytest tests/integration/test_reconcile.py -q` |
| T-79 | "PR Review" check run (in-progress, then success, neutral or partial) with working Re-run starting a full review; posting idempotent per (PR, head SHA), marker counts only if our App authored the review, position failure degrades to summary, `COMMENT` default and optional `REQUEST_CHANGES`, backoff on secondary limits and 5xx | high | T-76 | `src/pr_review/github`, `src/pr_review/jobs`, `tests/unit/test_posting.py`, `tests/integration/test_check_run.py`, `tests/integration/test_post_lock_postgres.py` | FR-28, FR-29, NFR-7, AC-26, AC-27 | `uv run pytest tests/unit/test_posting.py tests/integration/test_check_run.py tests/integration/test_post_lock_postgres.py -q` |
| T-80 | Extended local e2e on the sandbox repo: open PR gets comments; push fix resolves that thread; push new bug comments only on new code; close PR posts nothing more | medium | T-78, T-79 | `tests/e2e`, `tests/conftest.py` | NFR-17, AC-46, AC-24, AC-25 | `uv run pytest -m e2e tests/e2e -q` |

Manual verification (owner): watches a sandbox PR go through open, fix, new bug, close on GitHub and confirms it behaves like a teammate (live demo).

### M17 Conversation and memory
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-81 | Migration `0004_learnings` adds `learnings` (repo, path glob, category, text, source, hits); repository with list/edit/delete and hit counter | medium | T-80 | `src/pr_review/store`, `tests/integration/test_migration_0004.py` | FR-34, FR-39, NFR-11 | `uv run pytest tests/integration/test_migration_0004.py -q` |
| T-82 | Command intake: ignore own comments and events; accept only OWNER/MEMBER/COLLABORATOR; 👀 reaction; routing of `issue_comment`, `pull_request_review_comment`, `pull_request_review_thread` to reply, review, feedback kinds; command parser for `/review`, `/explain`, `/ignore` | high | T-81 | `src/pr_review/web`, `src/pr_review/github`, `src/pr_review/jobs`, `tests/unit/test_commands.py`, `tests/unit/test_permission_gate.py` | FR-30, FR-7, AC-28, AC-7 | `uv run pytest tests/unit/test_commands.py tests/unit/test_permission_gate.py -q` |
| T-83 | `ReplyHandler` and `engine/reply.py`: reply to a bot comment or `/explain` yields one in-thread answer from the same context builder; chat role has no tools; `engine/prompts/chat.v1.md` | medium | T-82 | `src/pr_review/engine`, `src/pr_review/jobs`, `src/pr_review/github`, `tests/integration/test_reply.py` | FR-31, AC-29 | `uv run pytest tests/integration/test_reply.py -q` |
| T-84 | `FeedbackHandler`: `/ignore`, 👎 reaction, "not an issue" reply (chat model classifies dismissal vs question, ambiguous answered as question) resolves thread and saves learning; `/review` re-runs on current commit even for drafts | high | T-82, T-81 | `src/pr_review/jobs`, `src/pr_review/engine`, `src/pr_review/github`, `tests/integration/test_feedback.py` | FR-32, FR-34, FR-27, AC-30 | `uv run pytest tests/integration/test_feedback.py -q` |
| T-85 | `RepoConfig` gains `rules` (max 50, 300 chars) read from the base branch; invalid or missing gives defaults and walkthrough notice; `engine.context` adds up to 5 learnings selected by path glob and category, ranked by keyword overlap, incrementing `hits`; later similar findings suppressed | medium | T-81, T-66 | `src/pr_review/core/repo_config.py`, `src/pr_review/engine`, `src/pr_review/store`, `tests/unit/test_repo_config.py`, `tests/unit/test_learnings.py` | FR-33, FR-34, AC-31, AC-32, AC-30 | `uv run pytest tests/unit/test_repo_config.py tests/unit/test_learnings.py -q` |
| T-86 | GitHub App manifest requests exactly Pull requests write, Contents read, Issues write, Checks write, Actions read, Metadata read and the listed events; token scoped per operation; extended local e2e: reply gets answer, `/ignore` stores learning, similar code not flagged again | high | T-83, T-84, T-85 | `src/pr_review/github`, `tests/unit/test_github_auth.py`, `tests/unit/test_manifest.py`, `tests/e2e` | FR-10, AC-10, NFR-17, AC-46 | `uv run pytest tests/unit/test_github_auth.py tests/unit/test_manifest.py -q`; `uv run pytest -m e2e tests/e2e -q` |

Manual verification (owner): short conversation with the bot on a sandbox PR (reply, `/explain`, `/ignore`, `/review` on a draft), judging usefulness of answers (live demo); existing installs prompted to accept the new permissions.

### M18 Linters and CI facts
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-87 | `signals/lint.py` runs ruff and biome on the worktree with bundled configs only; malicious `biome.json` or `pyproject.toml` spawns no process beyond the linter; findings capped, `source="linter"` | high | T-86 | `src/pr_review/signals`, `src/pr_review/engine`, `tests/unit/test_lint_signals.py`, `tests/fixtures/repos`, `tests/integration/test_lint_hostile.py` | FR-21, NFR-2, AC-19 | `uv run pytest tests/unit/test_lint_signals.py tests/integration/test_lint_hostile.py -q` |
| T-88 | Checkstyle and PMD with bundled config for Java; pinned ruff, biome, checkstyle, pmd binaries in the app image; Go/C#/Rust lint findings read from CI annotations fixtures | medium | T-87 | `src/pr_review/signals`, `Dockerfile`, `docker`, `tests/unit/test_lint_java.py`, `tests/fixtures/repos` | FR-21, AC-19 | `uv run pytest tests/unit/test_lint_java.py -q`; `docker build -t pr-review:test .` |
| T-89 | `signals/ci.py` on `check_suite` completed fetches failing check runs, annotations and last 200 log lines, parses test failures, `engine.correlate`, `CiFollowupHandler` posts only if new, updates check run; review never waits for CI | high | T-87 | `src/pr_review/signals`, `src/pr_review/engine`, `src/pr_review/jobs`, `src/pr_review/github`, `tests/integration/test_ci_followup.py` | FR-35, AC-33 | `uv run pytest tests/integration/test_ci_followup.py -q` |
| T-90 | Linter findings post inline as deterministic style comments; e2e `lint_issue` scenario now passes from the linter, not the LLM | medium | T-88 | `src/pr_review/engine`, `src/pr_review/github`, `tests/e2e`, `tests/unit/test_posting.py` | FR-19, FR-21, AC-17 | `uv run pytest tests/unit/test_posting.py -q`; `uv run pytest -m e2e tests/e2e/test_scenarios.py -q` |

Manual verification: none.

### M19 One command, two clicks
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-91 | `install.sh` (checks Docker/Compose, fetches compose file at version, generates `POSTGRES_PASSWORD` and `APP_SECRET_KEY` into mode-600 `.env`, starts stack, prints setup URL with token; `upgrade` keeps data) and `release.yml` building and pushing `ghcr.io/<owner>/pr-review:<version>` with digests | high | T-59 | `install.sh`, `.github/workflows/release.yml`, `docker-compose.yml`, `tests/integration/test_install_sh.py` | FR-1, AC-1, NFR-15 | `bash install.sh --dry-run`; `uv run pytest tests/integration/test_install_sh.py -q` |
| T-92 | Migration `0005_app_config`; `store/crypto.py` Fernet encryption of App ID, private key, webhook secret and per-endpoint keys with `APP_SECRET_KEY`; one-transaction key rotation | high | T-59 | `src/pr_review/store`, `tests/integration/test_app_config.py`, `tests/unit/test_crypto.py` | NFR-1, FR-2, AC-37 | `uv run pytest tests/unit/test_crypto.py tests/integration/test_app_config.py -q` |
| T-93 | `/setup` manifest flow (admin password, GitHub.com or GHES URL, public URL or tunnel, manifest POST, `/setup/callback?code`, conversion, store credentials, install redirect); one-time token expires after 24 h or on completion, then admin session required; Playwright smoke test against the fault server | high | T-92 | `src/pr_review/web`, `src/pr_review/github`, `tests/integration/fault_server.py`, `tests/integration/test_setup_flow.py`, `tests/e2e/test_setup_playwright.py`, `pyproject.toml`, `uv.lock` | FR-2, NFR-3, NFR-1, AC-2, AC-6 | `uv run pytest tests/integration/test_setup_flow.py tests/e2e/test_setup_playwright.py -q` |
| T-94 | Model presets (Ollama, Azure OpenAI, AWS Bedrock, Google Vertex, vLLM, OpenAI-compatible) with per-endpoint keys, hardware needs and undersized-model warning; `core/settings.py` reduced to `DATABASE_URL`, `APP_SECRET_KEY`, `ROLE`, `DATA_DIR`, `PUBLIC_URL` with all else read from `app_config` | high | T-93 | `src/pr_review/web`, `src/pr_review/llm`, `src/pr_review/core/settings.py`, `src/pr_review/store`, `tests/unit/test_settings.py`, `tests/unit/test_presets.py` | FR-3, FR-5, AC-3, AC-5 | `uv run pytest tests/unit/test_settings.py tests/unit/test_presets.py -q` |
| T-95 | `checks/probes.py` with `github_api`, `webhook_roundtrip`, `app_permissions`, `model_responds`, `model_capacity`, `database`, `sandbox` (only when enabled), each `ok\|warn\|fail` with plain-language fix; runs after setup, on every start and on demand | medium | T-94 | `src/pr_review/checks`, `src/pr_review/web`, `tests/unit/test_probes.py`, `tests/integration/test_probes_fault.py` | FR-4, AC-4 | `uv run pytest tests/unit/test_probes.py tests/integration/test_probes_fault.py -q` |
| T-96 | Compose profiles `ollama` (GPU reservation when available), `tunnel` (cloudflared with customer's token), `sandbox`; sandbox toggle in admin page; with profile off no Docker socket mounted and tests come only from CI; hostile-script suite still blocked when on | high | T-94 | `docker-compose.yml`, `src/pr_review/sandbox`, `src/pr_review/web`, `tests/integration/test_sandbox_escape.py`, `tests/integration/test_compose_profiles.py` | FR-36, FR-5, NFR-2, AC-34, AC-5 | `uv run pytest tests/integration/test_compose_profiles.py -q`; `uv run pytest -m docker tests/integration/test_sandbox_escape.py -q` |

Manual verification (owner, L4): on a fresh Linux VM run `install.sh`, create the dev App through the page and reach all-green checks; record the minutes and the number of commands (live demo).

### M20 Dashboard
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-97 | Admin login (argon2 password, session cookie) guards dashboard and admin API (redirect or 401); `/healthz` and `/readyz` stay open; no CDN assets, vendored `htmx.min.js` | high | T-93, T-86 | `src/pr_review/web`, `src/pr_review/store`, `tests/unit/test_dashboard_auth.py`, `tests/unit/test_admin.py`, `pyproject.toml`, `uv.lock` | FR-42, NFR-3, NFR-6, AC-40, AC-6 | `uv run pytest tests/unit/test_dashboard_auth.py tests/unit/test_admin.py -q` |
| T-98 | Overview and repositories pages: PRs reviewed, comments posted, acceptance rate (resolved/applied/👍 vs 👎/ignored), issues by severity over time, per-repo numbers with top rule hits, from `review_comments`, `pull_requests`, `llm_calls`, `jobs` | medium | T-97 | `src/pr_review/web`, `src/pr_review/store`, `tests/integration/test_dashboard_queries.py` | FR-41, AC-39 | `uv run pytest tests/integration/test_dashboard_queries.py -q` |
| T-99 | Rules and learnings page: list, edit and delete learnings and rules, `hits` shows stale ones; edits change later prompts | medium | T-98, T-85 | `src/pr_review/web`, `src/pr_review/store`, `src/pr_review/engine`, `tests/integration/test_dashboard_learnings.py` | FR-34, FR-41, AC-32, AC-39 | `uv run pytest tests/integration/test_dashboard_learnings.py -q` |
| T-100 | System page (model health and latency, queue, failed jobs with Retry, setup check on demand) and Postgres-derived `/metrics` behind bearer token (queue depth, job outcomes, DLQ size, tokens, cost, latency); Playwright smoke reaches all four pages | high | T-98, T-95 | `src/pr_review/web`, `src/pr_review/core/metrics.py`, `src/pr_review/jobs`, `src/pr_review/checks`, `tests/integration/test_system_page.py`, `tests/e2e/test_dashboard_playwright.py` | FR-41, FR-42, FR-38, NFR-12, AC-36, AC-39, AC-40 | `uv run pytest tests/integration/test_system_page.py tests/e2e/test_dashboard_playwright.py -q` |

Manual verification (owner): compares the dashboard with `mockup-dashboard.html` and judges the UX (live demo).

### M21 Release-ready
| ID | Outcome | Risk | Deps | Scope | Reqs | Gate |
|---|---|---|---|---|---|---|
| T-101 | Redaction covers posted suggestion blocks and extended secret patterns (Slack, Stripe, Google, JWT) in logs, stored text, model payloads and posted bodies | high | T-100 | `src/pr_review/core/redaction.py`, `src/pr_review/github`, `src/pr_review/engine`, `tests/unit/test_redaction.py`, `tests/unit/test_suggestion_redaction.py` | NFR-4, NFR-5, AC-18 | `uv run pytest tests/unit/test_redaction.py tests/unit/test_suggestion_redaction.py -q` |
| T-102 | Retention job purges workspaces, raw logs and records past retention (30 d default, override honoured); uninstalling the App from a repo deletes its mirror and repo-map cache; caches size-capped with LRU; leaked sandbox containers reaped by label; sandbox images pinned by digest | high | T-100 | `src/pr_review/store`, `src/pr_review/git`, `src/pr_review/sandbox`, `src/pr_review/engine`, `src/pr_review/jobs`, `docker`, `tests/unit/test_retention.py`, `tests/integration/test_uninstall_cleanup.py` | FR-40, FR-36, NFR-2, AC-38 | `uv run pytest tests/unit/test_retention.py tests/integration/test_uninstall_cleanup.py -q` |
| T-103 | Optional repo allowlist and admin rate limiting; local benchmark shows webhook p95 under 500 ms and push to a reviewed PR sends only changed groups to the model | medium | T-100 | `src/pr_review/web`, `src/pr_review/core/settings.py`, `tests/perf/test_bench.py`, `tests/unit/test_allowlist.py` | FR-9, NFR-3, NFR-14, AC-43 | `uv run pytest tests/unit/test_allowlist.py -q`; `uv run pytest tests/perf/test_bench.py -q` |
| T-104 | Release gate in `release.yml`: full eval runs and the release fails if precision drops more than 3 points from the previous release (seeded-result dry run proves it); `eval/results/<version>.json` committed per release | high | T-73, T-91 | `.github/workflows/release.yml`, `eval/run.py`, `eval/gate.py`, `eval/results/`, `tests/unit/test_release_gate.py` | FR-44, FR-43, AC-42, AC-41 | `uv run pytest tests/unit/test_release_gate.py -q` |
| T-105 | Release verification: leakage test (DB dumps and logs hold no fixture source or seeded secrets, `app_config` unreadable without key), air-gap test (egress limited to GitHub and local model, dashboard makes no external request), full no-mock CI suite, sandbox e2e (open, fix-push, new bug, reply, `/ignore`, close), v2.0.0 tag prepared | high | T-101, T-102, T-103, T-104 | `tests/integration/test_leakage.py`, `tests/integration/test_airgap.py`, `tests/e2e`, `.github/workflows/ci.yml`, `pyproject.toml` | NFR-5, NFR-6, NFR-16, NFR-17, NFR-19, AC-37, AC-44, AC-45, AC-46, AC-47 | `uv run pytest tests/integration/test_leakage.py tests/integration/test_airgap.py -q`; `uv run pytest -m e2e tests/e2e -q`; standard checks |

Manual verification (owner, L4): the PRD success test — a first-time user installs on a fresh host in 15 minutes or less, 3 commands or fewer, nothing copied by hand (AC-44, NFR-15; record minutes and commands); the full eval shows the published precision and the owner approves the release; the sandbox e2e (AC-46) and air-gap run (AC-47) are watched by the owner; demo to pilot clients.

Totals: 12 milestones, 58 tasks (T-48..T-105). High-risk: T-52, T-53, T-54, T-55, T-56, T-60, T-61, T-63, T-65, T-66, T-68, T-69, T-70, T-71, T-72, T-75, T-76, T-77, T-78, T-79, T-82, T-84, T-86, T-87, T-89, T-91, T-92, T-93, T-94, T-96, T-97, T-100, T-101, T-102, T-104, T-105. Low: T-48, T-50. All others medium. Medium/high tasks get `independent-review`.

Registration plan: M10–M12 are registered in Genesis now; M13–M21 at the M12 boundary with one plan re-approval.

## Registration syntax (later, human-approved)
Same as v1: `genesis task add . --id T-48 --outcome "..." --risk low --requirement FR-43 --requirement AC-41 --scope eval/run.py --gate "tests:uv run pytest tests/unit/test_eval_run.py -q" --gate "lint:uv run ruff check src tests" --gate "types:uv run mypy src"` (add `--gate "imports:uv run lint-imports"` from T-53). Scope entries are exact paths or directory prefixes only, no globs. At least one `--requirement` per task; IDs must exist in SPEC.md.

## Coverage check
Every ID below appears in the Reqs of at least one task. Unplaced IDs: none.

| Req | Tasks | Req | Tasks | Req | Tasks |
|---|---|---|---|---|---|
| FR-1 | T-91 | FR-34 | T-81, T-84, T-85, T-99 | AC-1 | T-91 |
| FR-2 | T-92, T-93 | FR-35 | T-89 | AC-2 | T-93 |
| FR-3 | T-74, T-94 | FR-36 | T-96, T-102 | AC-3 | T-94 |
| FR-4 | T-95 | FR-37 | T-54, T-55 | AC-4 | T-95 |
| FR-5 | T-56, T-58, T-94, T-96 | FR-38 | T-56, T-62, T-68, T-100 | AC-5 | T-58, T-94, T-96 |
| FR-6 | T-76 | FR-39 | T-54, T-75, T-81 | AC-6 | T-76, T-93, T-97 |
| FR-7 | T-76, T-82 | FR-40 | T-102 | AC-7 | T-76, T-82 |
| FR-8 | T-55, T-77 | FR-41 | T-98, T-99, T-100 | AC-8 | T-55 |
| FR-9 | T-57, T-103 | FR-42 | T-97, T-100 | AC-9 | T-57 |
| FR-10 | T-50, T-53, T-86 | FR-43 | T-48, T-49, T-50, T-73, T-74, T-104 | AC-10 | T-86 |
| FR-11 | T-60, T-61, T-62 | FR-44 | T-73, T-104 | AC-11 | T-60, T-61 |
| FR-12 | T-64 | NFR-1 | T-92, T-93 | AC-12 | T-64, T-66 |
| FR-13 | T-50, T-65 | NFR-2 | T-60, T-61, T-87, T-96, T-102 | AC-13 | T-65 |
| FR-14 | T-66 | NFR-3 | T-93, T-97, T-103 | AC-14 | T-66, T-68 |
| FR-15 | T-66, T-68 | NFR-4 | T-73, T-101 | AC-15 | T-67 |
| FR-16 | T-67 | NFR-5 | T-62, T-101, T-105 | AC-16 | T-67, T-69, T-70 |
| FR-17 | T-69 | NFR-6 | T-49, T-97, T-105 | AC-17 | T-70, T-90 |
| FR-18 | T-67, T-70 | NFR-7 | T-55, T-79 | AC-18 | T-73, T-101 |
| FR-19 | T-70, T-90 | NFR-8 | T-55 | AC-19 | T-87, T-88 |
| FR-20 | T-66, T-73 | NFR-9 | T-72 | AC-20 | T-71 |
| FR-21 | T-87, T-88, T-90 | NFR-10 | T-71 | AC-21 | T-72 |
| FR-22 | T-71 | NFR-11 | T-54, T-75, T-81 | AC-22 | T-63, T-70 |
| FR-23 | T-63, T-72 | NFR-12 | T-53, T-100 | AC-23 | T-77 |
| FR-24 | T-63, T-69 | NFR-13 | T-63, T-70 | AC-24 | T-78, T-80 |
| FR-25 | T-75, T-77 | NFR-14 | T-65, T-74, T-103 | AC-25 | T-76, T-80 |
| FR-26 | T-50, T-78 | NFR-15 | T-91 | AC-26 | T-79 |
| FR-27 | T-76, T-84 | NFR-16 | T-51, T-52, T-53, T-105 | AC-27 | T-79 |
| FR-28 | T-79 | NFR-17 | T-59, T-80, T-86, T-105 | AC-28 | T-82 |
| FR-29 | T-79 | NFR-18 | T-52, T-53, T-68 | AC-29 | T-83 |
| FR-30 | T-82 | NFR-19 | T-58, T-105 | AC-30 | T-84, T-85 |
| FR-31 | T-83 | | | AC-31 | T-85 |
| FR-32 | T-84 | | | AC-32 | T-85, T-99 |
| FR-33 | T-85 | | | AC-33 | T-89 |
| | | | | AC-34 | T-96 |
| | | | | AC-35 | T-55 |
| | | | | AC-36 | T-56, T-100 |
| | | | | AC-37 | T-92, T-105 |
| | | | | AC-38 | T-102 |
| | | | | AC-39 | T-98, T-99, T-100 |
| | | | | AC-40 | T-97, T-100 |
| | | | | AC-41 | T-48, T-49, T-73, T-104 |
| | | | | AC-42 | T-73, T-104 |
| | | | | AC-43 | T-74, T-103 |
| | | | | AC-44 | T-105 (manual) |
| | | | | AC-45 | T-53, T-105 |
| | | | | AC-46 | T-59, T-80, T-86, T-105 |
| | | | | AC-47 | T-105 (manual) |

All 44 FR, 19 NFR, 47 AC are covered; none unmapped.

## Milestone completion rule
No milestone is marked done without a separate L4 VERIFY approval by the human.
