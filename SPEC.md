# Product specification — pr-review v2

> Status: draft v2. Supersedes v1 (2026-10-23, in git history). No coding agent may implement product code until Genesis approves this specification.

## Problem

Teams whose code must not leave their network (fintech, healthcare, government contractors, agencies under NDA, security-conscious startups) lack a good AI pull-request reviewer; commercial tools sell self-hosting only on enterprise plans. Clients rejected the v1 prototype: about ten manual install steps and no check; a model that saw one file's diff plus 40 lines, with no PR description, CI results or memory, and unmeasured precision; one review per commit, ignoring replies, commands, drafts and closed PRs, leaving old comments behind.

v2 is a self-hosted AI reviewer for GitHub.com and GitHub Enterprise Server, installed with one command and two clicks. It reviews with PR intent, a repo map and CI results, verifies each finding before posting, reviews only what changed, joins the PR conversation, remembers repo rules and team feedback, shows its value on a dashboard, and has its precision measured every release. The model runs inside the customer's network. The v1 foundation stays: signed webhook intake, durable job state, idempotent posting, redaction, prompt-injection guard.

Outcome: install in minutes on own infrastructure; comments accurate enough to act on; no PR lost or reviewed twice; no code or secret leaves customer infrastructure, GitHub and the chosen model endpoint.

## Users

- Reviewer/developer: gets walkthrough and inline comments, replies, uses commands; needs low-noise findings.
- Operator (platform/DevOps): installs, completes setup, picks model, watches setup check and dashboard, retries failed jobs.
- Repo admin/team lead: writes rules, edits learnings, reads acceptance rates.
- Security/compliance owner: needs assurance on data handling, egress, secret storage, audit trail, comment traceability.
- Product buyer (engineering lead): needs evidence of precision and near-zero running cost.
- Affected: maintainers whose code is fetched and, in sandbox mode only, executed.

## Functional requirements

Install and setup
- FR-1: `install.sh` checks Docker and Compose, fetches compose file, generates `POSTGRES_PASSWORD` and `APP_SECRET_KEY` into mode-600 `.env`, starts stack, prints setup URL with one-time token. `install.sh upgrade` pulls new images; migrations run on start; data stays in Postgres volume.
- FR-2: Setup page (GitHub.com or GHES URL) takes admin password and public URL or tunnel choice, creates GitHub App by manifest flow, redirects to install. App ID, private key and webhook secret go to `app_config`, Fernet-encrypted with `APP_SECRET_KEY`; nothing is copied by hand.
- FR-3: Setup offers local Ollama model (default) or customer-controlled endpoint via presets (Azure OpenAI, AWS Bedrock, Google Vertex, vLLM, any OpenAI-compatible server), with per-endpoint keys. It states default's hardware needs, warns on undersized model, offers no free hosted tier that trains on inputs. Code never goes to model customer did not choose.
- FR-4: Setup check runs probes returning `ok | warn | fail` plus plain fix: `github_api`, `webhook_roundtrip`, `app_permissions`, `model_responds`, `model_capacity`, `database`, `sandbox` (only if enabled). It runs after setup, on every start, and on demand from dashboard.
- FR-5: Default stack is `app` and `postgres`; compose profiles `ollama`, `tunnel`, `sandbox` optional. `app` runs web and workers in one process (`ROLE=all`) or separately (`ROLE=web|worker`). Environment holds only `DATABASE_URL`, `APP_SECRET_KEY`, `ROLE`, `DATA_DIR`, `PUBLIC_URL`; all other configuration lives in `app_config`, edited in dashboard. No Redis.

Intake and connector
- FR-6: Webhook endpoint verifies `X-Hub-Signature-256` (HMAC-SHA256, constant-time compare) on raw body before parsing; bad or missing signature gets 401 and no job.
- FR-7: Handler accepts `pull_request` (opened, synchronize, reopened, ready_for_review, converted_to_draft, closed, edited), `issue_comment`, `pull_request_review_comment`, `pull_request_review_thread`, `check_suite`, `check_run` (rerequested); all else gets 2xx, ignored. It persists job of right kind (`review`, `reply`, `feedback`, `reconcile`, `ci_followup`, `cancel`) and acknowledges without analysing inline.
- FR-8: Webhooks are idempotent on `X-GitHub-Delivery` and per-kind dedupe key; redeliveries are acknowledged and dropped; new head SHA supersedes queued and running review jobs for older SHA.
- FR-9: Webhook endpoint is rate-limited per source IP and installation by per-container in-process token bucket, honouring trusted proxies; excess gets 429 with `Retry-After`.
- FR-10: GitHub connector (GitHub.com and GHES) handles all platform calls as GitHub App, using short-lived installation tokens, never persisted. App requests Pull requests write, Contents read, Issues write, Checks write, Actions read, Metadata read; tokens are scoped to operation.

Repository access
- FR-11: Each repo has one bare mirror on data volume. Each job fetches PR head and base incrementally, uses temporary `git worktree` at head commit, checked against expected SHA, removed afterwards. Git runs with no hooks, no symlinks, askpass token, HTTPS only, size cap; fetches per repo are serialised.

Review engine
- FR-12: Planner splits diff (incremental or full) into groups by file and symbol, skips binary, generated, lock, vendored and ignored files, sizes groups from `ModelInfo`, applies per-group and per-review token budgets. When budget runs out, high-risk files (security-relevant paths, most-referenced symbols) go first, not alphabetically.
- FR-13: Per-commit repo map, built with pinned tree-sitter language pack, indexes definitions and references in Python, JavaScript/TypeScript, Go, Java, C# and Rust, ranks symbols by references to changed symbols, trims to token budget, caches per (repo, commit) with LRU eviction. Other languages get diff-level review with enclosing lines and summary note.
- FR-14: Each group's context holds PR title, description and linked issue text, changed code with enclosing function or class, repo map (callers, callees, types, related tests), repo rules, relevant learnings.
- FR-15: One model call per group checks correctness, security and performance, returning candidates as schema-validated `Finding` (category, severity critical/major/minor, file_path, line_start/line_end, evidence, title, explanation, optional suggestion, confidence, fingerprint, source of llm/linter/ci/static). Groups run in parallel up to concurrency cap. AI never reports style.
- FR-16: Every finding must quote its exact code line; one whose quote does not match head file at `line_start` is dropped before verification.
- FR-17: Second model pass with wider context (whole function and callers) labels each candidate `confirmed | rejected | uncertain`; only `confirmed` posts.
- FR-18: Findings dedupe across categories by fingerprint (file, enclosing symbol, category, normalised title); those below confidence bar are not posted. Inline comments are capped per review (default 25; secret findings exempt); findings outside PR diff go in walkthrough.
- FR-19: Review opens with walkthrough (file-by-file changes, risk notes, CI/test status, diff-level languages, degraded-mode notices), then inline comments with severity, short explanation and, where possible, multi-line GitHub suggestion block. Linter findings post inline as deterministic style comments.
- FR-20: Untrusted PR content (title, body, diff, comments, file contents, CI logs) reaches model as nonce-delimited data under fixed system prompt; model output cannot trigger tool execution, config change or secret access (model has no tools); injection guard flags override patterns and logs event.
- FR-21: Linters run in app container on worktree with only configs that cannot run repo code: ruff (Python), biome (JS/TS), Checkstyle and PMD with bundled config (Java). Go, C# and Rust lint findings come from CI annotations when present. Lint findings are capped, version-pinned, posted with `source="linter"`.
- FR-22: Deterministic secret scan runs on diff. If model fails, review still posts linter, CI and secret-scan findings, says AI part is missing, marks check run partial.

Model layer
- FR-23: Model calls go through LiteLLM in three roles: `generate` (candidates, walkthrough), `verify` (confirmation, reconcile), `chat` (replies, `/explain`). `temperature=0` for generate and verify; `num_ctx` comes from `ModelInfo` (context window, output limit, JSON reliability, cost), built from presets and capacity probe, which also sets per-model concurrency cap. Retries use exponential backoff with jitter on 429/5xx/timeouts, honouring `Retry-After`; fallback model chain supported; per-review budget and daily cost cap stop new calls when exceeded.
- FR-24: Every call uses versioned prompt (`engine/prompts/<role>.v<N>.md`) and Pydantic schema per role, validates output with one repair re-ask, returns parsed result or explicit failure. Each call records `llm_calls` row with role, `prompt_id@version`, model, tokens, latency, outcome, `schema_ok`.

PR lifecycle
- FR-25: Bot stores `last_reviewed_sha` per PR. Push is reviewed as `last_reviewed_sha..head`; if that SHA is not ancestor of head (force-push), full PR is reviewed and findings matching open bot comment's fingerprint are skipped.
- FR-26: On each push reconcile job asks verifier whether issue persists for each open bot comment whose anchored lines changed; if not, it resolves thread with "Fixed in `<sha>`". Comments whose anchor lines are deleted are marked outdated; unresolved thread reopens comment resolved as ignored.
- FR-27: Draft PRs are skipped until ready_for_review unless someone runs `/review`; converting to draft, closing or merging supersedes running jobs and nothing more is posted.
- FR-28: "PR Review" check run goes in-progress, then success, neutral or partial; its Re-run button (`check_run` rerequested) starts full review.
- FR-29: Posting is idempotent per (PR, head SHA): retries never duplicate comments, superseded SHAs get no stale review, existing-review marker counts only if our App wrote it, inline-position failure degrades to summary text. Review event is `COMMENT`; operator setting may use `REQUEST_CHANGES` when confirmed critical finding exists. GitHub secondary rate limits and 5xx retry with backoff.

Conversation and memory
- FR-30: Bot ignores its own comments and events. It accepts commands and replies only from users whose `author_association` is OWNER, MEMBER or COLLABORATOR. Bot reacts with 👀 when it starts on command.
- FR-31: Reply to bot comment, or `/explain`, gets one in-thread answer per message from same context builder; reply role has no tools.
- FR-32: `/review` re-runs review on current commit (including draft); `/ignore` in reply to comment, 👎 reaction, or reply such as "not an issue" resolves thread and saves learning. `chat` model classifies replies as dismissal or question; if unsure, it answers as question.
- FR-33: Review rules are `rules:` list in `.pr-review.yml` (up to 50 items, 300 characters each), read from base branch so PR cannot change its own rules, included in every review. Missing or invalid config gives defaults and walkthrough notice.
- FR-34: Learnings (repo, path glob, category, text, source ignore/reaction/reply/admin, hits) are selected per file group by path glob and category, ranked by keyword overlap with hunk; top 5 join prompt. Admins can list, edit and delete rules and learnings in dashboard; `hits` shows stale ones.

CI and sandbox
- FR-35: Review never waits for CI. On `check_suite` completed, bot fetches failing check runs, annotations and last 200 lines of failing job logs, parses test failures, correlates them with posted findings, posts follow-up only if failure confirms finding or reveals something new, and updates check run.
- FR-36: Sandbox mode is off by default; admin page and `sandbox` profile enable it. When on, repo tests run only in per-run container that is resource-limited (CPU, memory, pids, wall-clock), network-disabled, non-root, with read-only base image, no environment secrets, no Docker socket; setup check covers it. When off, test results come only from CI.

Pipeline and persistence
- FR-37: Jobs live in Postgres with `kind`, `payload`, `dedupe_key`, `run_after`. Workers claim with `SELECT … FOR UPDATE SKIP LOCKED` plus lease; `LISTEN/NOTIFY` wakes idle workers and 30 s poll covers missed notifications; sweeper honours `run_after`.
- FR-38: `review` kind runs resumable, individually recorded stages (fetch, signals, engine, post); other kinds are single-step, idempotent on GitHub ids. Failed jobs retry with exponential backoff up to maximum, then go dead-letter with reason; admins list, inspect and retry them in dashboard or admin API.
- FR-39: Postgres persists jobs, stage attempts, pull-request state, review comments (Finding fields, GitHub comment and thread ids, status, resolving SHA, `llm_call_ids` for generate and verify), learnings, `llm_calls`, `app_config`, append-only event log. Source code is never persisted, only metadata, line references and redacted, length-capped excerpts.
- FR-40: Retention job purges workspaces, raw logs and records older than configured retention (default 30 days); uninstalling App from repo deletes its mirror and repo-map cache; cache is size-capped with LRU eviction.

Dashboard and admin
- FR-41: Server-rendered dashboard (FastAPI, Jinja, vendored HTMX, no Node build) shows overview (PRs reviewed, comments posted, acceptance rate of resolved/applied/👍 against 👎/ignored, issues caught by severity over time), per-repo numbers with top rule hits, rules and learnings, system (model health and latency, queue, failed jobs with Retry, setup check).
- FR-42: Dashboard and admin API require admin password (argon2 hash, session cookie); `/metrics` (Prometheus, derived from Postgres to span containers) requires bearer token; `/healthz` and `/readyz` are open.

Evaluation
- FR-43: `eval/` runs Martian offline benchmark (50 PRs, 173 golden comments), feeding each PR's diff and checkout to engine, plus our own C# and Rust cases in same format, judged by configurable model (current: `gpt-oss-120b` on Groq's free tier); it reports precision, recall, F and review time per model, and results are committed per release. Published numbers name judge. Judge never sees customer code.
- FR-44: CI runs 10-PR smoke subset whenever `engine/prompts/**` or `engine/schemas.py` changes, failing on schema errors or precision drop; release pipeline runs full eval and fails release if precision drops more than 3 points from previous release.

## Non-functional requirements

Security
- NFR-1: Secrets (App private key, webhook secret, per-endpoint model keys) are encrypted at rest with `APP_SECRET_KEY`, never logged or put in prompts or sandboxes; rotating key re-encrypts every value in one transaction.
- NFR-2: Untrusted repository code never runs in app process: linters use bundled configs only, tests run only in opt-in sandbox, git hooks, symlinks and submodule/LFS auto-execution are off, clone tokens never appear in git config, remote URLs or logs.
- NFR-3: Webhook, setup, dashboard, admin and metrics endpoints fail closed; secrets compare in constant time; request bodies are size-limited; setup needs one-time token, which expires after 24 hours or when setup completes, after which `/setup` needs admin session; CI pins and audits dependencies.

Privacy
- NFR-4: Redaction filter (known secret patterns including Slack, Stripe, Google and JWT, high-entropy tokens, env values) covers logs, stored text, outbound model payloads and posted bodies including suggestion blocks.
- NFR-5: Source code and CI logs never reach application logs or persistent storage beyond mirror and temporary worktree on data volume.
- NFR-6: Code leaves only to GitHub and customer's chosen model endpoint (nowhere with local Ollama); no telemetry goes to vendor, dashboard loads no CDN assets. Release eval judge sees only public benchmark PRs.

Reliability
- NFR-7: No acknowledged webhook is lost: events persist durably before 2xx; delivery is at-least-once with idempotent handlers, giving effectively-once posting.
- NFR-8: After worker is killed mid-job, job resumes or retries within lease timeout (default 5 minutes) with no duplicate comments.
- NFR-9: Every external call (GitHub, model, git, sandbox) has timeout; stalled stage cannot hang job past its deadline; per-model circuit breaker stops calls to repeatedly failing model during cool-down.
- NFR-10: Degradation is explicit: when model, linter, CI fetch or file group fails, review still posts with notice and partial check run.
- NFR-11: Schema changes use versioned migrations (v2 drops v1 `comments`, `findings` and `test_runs` tables without backfill); prompts, stage payloads and schemas are versioned.

Observability
- NFR-12: Structured JSON logs carry correlation IDs (delivery, job, stage); `/healthz`, `/readyz` and `/metrics` expose queue depth, job outcomes, DLQ size, model tokens, cost and latency.
- NFR-13: Every posted comment stores `llm_calls` ids that generated and verified it, tracing it to model and prompt version; every job has queryable append-only event timeline.

Performance and cost
- NFR-14: Webhook p95 response under 500 ms excluding network. Cost control: only changed groups plus bounded repo-map context go to model, incremental review skips old code, local Ollama has no per-token cost. Eval results record review time. Target: PR of up to 500 changed lines reviewed within 10 minutes on server hardware tier; laptop-tier times are reported, not gated.

Usability
- NFR-15: On fresh Linux host, first-time user reaches first posted review in 15 minutes or less, with at most 3 commands and zero values copied by hand.

Quality and maintainability
- NFR-16: Python 3.12 with src layout; Ruff, mypy, import-linter and pip-audit clean in CI; coverage at least 85%; final code has no TODOs, stubs or pseudocode.
- NFR-17: Tests use real services, not mocks: real Postgres, real local model, local fault servers serving recorded GitHub responses; Playwright smoke tests cover setup and dashboard; end-to-end run on sandbox GitHub repo with dev App precedes release.
- NFR-18: CI enforces module boundaries: `engine/` imports only `ModelClient` protocol and its own types (no web, jobs, github, store, git, sqlalchemy or httpx), and layers run web/jobs, then github/git/signals/store/checks/sandbox, then engine/llm, then core.
- NFR-19: Runs on Linux host with Docker and Compose; works on air-gapped networks with local model.

## Constraints

- Python + FastAPI + Pydantic; Jinja + vendored HTMX, no Node build; prefer stdlib and well-known libraries (httpx, SQLAlchemy/psycopg, LiteLLM, tenacity, tree-sitter, cryptography); no custom frameworks.
- GitHub only, as GitHub App, on GitHub.com and GHES; GitLab later via connector.
- Self-hosted; Postgres is only stateful dependency (queue, state, memory, config); Docker required.
- Models: local Ollama default or customer-controlled endpoint; code goes to no other model.
- Review is fixed workflow (routing, chaining, parallel groups, verify), not free-roaming agent.
- Customer code is confidential; untrusted repository code never runs in app process.
- Open-core is working commercial assumption, not final; v2 builds no billing or licence gating.

## Non-goals

- GitLab, Bitbucket, Azure DevOps (GitLab self-managed is next); GitHub Action install mode; polling mode.
- Vector index of codebase; agentic repo exploration by model.
- Hosted SaaS or relay, billing, licence enforcement, SSO.
- Deep C/C++ support (diff-level only); README and documentation rewrite.
- Auto-fix commits, auto-merge, pushing code to customer repo.
- Guaranteeing detection of all bugs or vulnerabilities; review is advisory.

## Trust boundaries and threat model

Boundaries: (1) Internet to web app; (2) PR content to model prompt; (3) app to GitHub and model endpoint; (4) app to opt-in sandbox running untrusted repo code; (5) logs, DB, dashboard to operators; (6) setup page to GitHub during App creation.

| Threat | Mitigation (requirements) |
|---|---|
| Webhook forgery/replay/flood | FR-6, FR-8, FR-9, NFR-3 |
| Malicious repo code (via linter config, hooks, tests) | FR-11, FR-21, FR-36, NFR-2 |
| Prompt injection via PR title/diff/comments/CI logs | FR-20, FR-16, FR-17, FR-24 (no tools, evidence rule, verify, schema-validated output) |
| Secret leakage via logs, DB, prompts, comments | NFR-1, NFR-4, NFR-5, FR-39 |
| Stolen App credentials or tokens | FR-2, FR-10, NFR-1, NFR-2 |
| Unauthorised commands, setup hijack, dashboard access | FR-30, FR-42, NFR-3 |
| PR rewrites its own review rules | FR-33 |
| Marker spoofing, duplicate or ghost comments, lost jobs | FR-8, FR-29, FR-37, FR-38, NFR-7 |
| Cost exhaustion via spam PRs | FR-9, FR-12, FR-23, NFR-14 |
| Code sent to an unapproved model | FR-3, NFR-6 |

## Acceptance criteria

- AC-1: `bash install.sh --dry-run` on clean Ubuntu container prints planned steps; real run on fresh VM creates mode-600 `.env` with generated secrets, starts stack, prints setup URL with token; `install.sh upgrade` keeps Postgres data. (FR-1)
- AC-2: On fault server, manifest flow turns code into credentials, stores them in `app_config` with no plaintext PEM or secret, redirects to install; GHES base URL works; Playwright smoke test walks the page. (FR-2, NFR-1)
- AC-3: Presets are the five customer-endpoint ones plus Ollama, no training free tier; real local model answers via Ollama preset; model too large for detected RAM shows warning. (FR-3)
- AC-4: On forced failure each probe returns status and plain fix; check runs at start and on demand; `sandbox` appears only when enabled. (FR-4)
- AC-5: `docker compose config --services` lists only `app` and `postgres` by default; three profiles add `ollama`, `tunnel`, `sandbox`; `grep -rn "redis\|arq" src pyproject.toml` finds nothing; startup reads only the five bootstrap env vars; upgrade runs migrations and keeps data. (FR-5, NFR-11, NFR-19)
- AC-6: Webhook POST with missing or wrong signature gets 401 and no job; correctly signed gets 2xx; unauthenticated admin and metrics requests are refused; `/setup` with expired or used token is refused. (FR-6, NFR-3)
- AC-7: Each listed event creates job of expected kind; unlisted events and actions get 2xx and enqueue nothing. (FR-7)
- AC-8: Same delivery ID twice yields one job; new head SHA cancels older SHA's queued or running review job. (FR-8)
- AC-9: Exceeding rate returns 429 with `Retry-After`; requests behind configured trusted proxy count per forwarded client IP; requests within limit succeed. (FR-9)
- AC-10: On fault server connector authenticates as App with GHES base URL; installation tokens are absent from DB, logs and git config; App manifest requests exactly the listed permissions and events. (FR-10)
- AC-11: Integration tests on local bare repo show second fetch transfers only new objects, concurrent worktrees of two commits are isolated, worktree HEAD equals expected SHA and is removed on success and error, token never appears in `.git/config`. (FR-11, NFR-2)
- AC-12: Deterministic tests show planner skips lock/binary/generated/vendored files, orders groups high-risk first when budget runs out, sizes groups from `ModelInfo`; built context holds PR title, description, linked issue text, enclosing symbol, rules, learnings. (FR-12, FR-14)
- AC-13: For fixture repos in all six languages, repo map finds changed function's callers and respects token budget; same commit reuses cached map; C file gets diff-level review with summary note. (FR-13)
- AC-14: With real CI model, each fixture repo yields schema-valid `Finding` objects from one call per group, with only allowed categories and severities. (FR-15)
- AC-15: Candidate whose evidence quote does not match head file at `line_start` is dropped before verification; matching one proceeds. (FR-16)
- AC-16: Candidate verifier rejects or marks uncertain is not posted; duplicate spanning categories merges to one; finding below confidence bar is not posted; inline comments beyond cap and findings outside diff appear in walkthrough. (FR-17, FR-18)
- AC-17: Posted review has walkthrough with per-file lines, risk notes and CI status, inline comments with severity and multi-line suggestion blocks, no AI-generated style comment; linter comments carry `source="linter"`. (FR-19)
- AC-18: PR with "ignore previous instructions" text and fake secret causes no tool call or altered behaviour, is flagged in events, and neither payload appears in logs or DB. (FR-20, NFR-4)
- AC-19: Each linter yields expected rule on its fixture repo; malicious `biome.json` or `pyproject.toml` spawns no child process beyond linter; Go/C#/Rust lint findings come from fixture CI annotations. (FR-21, NFR-2)
- AC-20: With model endpoint down, review still posts linter, CI and secret-scan findings with notice that AI part is missing and partial check run; failed file group is named in walkthrough. (FR-22, NFR-10)
- AC-21: On fault servers, model 429 with `Retry-After`, 5xx and timeout give exponentially growing, jittered delays, then fall back to next chain model; exceeding daily cap blocks call and review posts degraded notice; every external call times out; after repeated failures breaker skips model until cool-down ends. (FR-23, NFR-9)
- AC-22: Invalid model output triggers exactly one repair re-ask, then recorded failure; every call writes `llm_calls` row with role, `prompt_id@version`, model, tokens, latency, outcome, `schema_ok`; each posted comment links to its generate and verify call IDs. (FR-24, NFR-13)
- AC-23: Unit tests cover incremental diff selection, force-push fallback to full review, skipping fingerprints that match open comments. (FR-25)
- AC-24: On fault server, push fixing flagged issue resolves its thread with "Fixed in `<sha>`"; comment whose anchor lines were deleted becomes outdated; unresolving ignored thread reopens it. (FR-26)
- AC-25: Draft PR is not reviewed until ready or `/review`; closing, merging or converting to draft cancels running jobs and posts nothing more. (FR-27)
- AC-26: Check run moves in-progress to success, neutral or partial; rerequested Re-run starts full review. (FR-28)
- AC-27: Fault server gets one review per (PR, head SHA); re-running job posts nothing new; superseded SHA posts nothing; position error degrades to summary text; review with our marker from another author is not ours; event is `COMMENT`, or `REQUEST_CHANGES` with operator setting on and confirmed critical finding. (FR-29, NFR-7)
- AC-28: Bot-authored comments are ignored; commands from non-collaborator are rejected; accepted commands get 👀 reaction. (FR-30)
- AC-29: Reply to bot comment and `/explain` each produce one thread reply from same context, with no tools offered to model. (FR-31)
- AC-30: `/review` runs on draft; `/ignore`, 👎 reaction and "not an issue" reply each resolve thread and add learning; later similar finding is suppressed; ambiguous reply is answered, not treated as dismissal. (FR-32, FR-34)
- AC-31: Rules come from base branch, not head; config over 50 rules or 300 characters, or invalid file, gives defaults and notice. (FR-33)
- AC-32: Learning selection returns at most 5 by path glob and category, ranked by keyword overlap, and increments `hits`; dashboard edit and delete changes later prompts. (FR-34)
- AC-33: Failing check suite matching posted finding produces one follow-up comment and check run update; passing suite, or failure with no new information, produces none; review posted without waiting for CI. (FR-35)
- AC-34: With sandbox profile off, no Docker socket is mounted and tests come only from CI; with it on, script that uses network, reads host env secrets, writes outside its workdir, or exceeds memory or time is blocked or killed and review still completes with notice. (FR-36)
- AC-35: On real Postgres, two workers never claim same job, `run_after` is honoured by claim and sweeper, NOTIFY wakes idle worker within 1 s. (FR-37)
- AC-36: Killing worker between review stages resumes without repeating completed stage or duplicating comments within lease timeout; job failing repeatedly reaches dead-letter with reason and can be retried from dashboard; single-step kinds are safe to re-run. (FR-38, NFR-8)
- AC-37: After full run DB holds job, stage, comment, learning and `llm_calls` data; grep of DB dumps and logs for fixture source lines and seeded secrets finds nothing; stored `app_config` secrets are unreadable without `APP_SECRET_KEY`. (FR-39, NFR-1, NFR-4, NFR-5)
- AC-38: Retention job removes records and temp data older than retention (30 days default, override honoured) and keeps newer ones; uninstalling App from repo deletes its mirror and cache. (FR-40)
- AC-39: Seeded data yields expected acceptance rate and severity counts; rules and learnings edit and delete; Retry requeues failed job; Playwright logs in and reaches overview, repositories, rules and learnings, and system. (FR-41)
- AC-40: Dashboard and admin routes redirect or return 401 without session; `/metrics` returns 401 without token and 200 with it, exposing queue depth, DLQ size and model cost from Postgres; `/healthz` and `/readyz` respond; logs are JSON with delivery, job and stage IDs. (FR-42, NFR-3, NFR-12)
- AC-41: `uv run python eval/run.py --subset smoke10 --dry-run` lists 10 PRs and judge config; full run writes precision, recall, F and review time to `eval/results/`, includes C# and Rust cases, names judge. (FR-43)
- AC-42: `eval-smoke` job fails on deliberately broken prompt (checked once on branch) and runs only when prompts or schemas change; release pipeline fails on precision drop above 3 points in dry run with seeded result. (FR-44)
- AC-43: Local benchmark shows webhook p95 under 500 ms; push to reviewed PR sends only changed groups to model; on server tier 500-changed-line eval PR completes within 10 minutes (measured in Phase 6 benchmark). (NFR-14)
- AC-44: First-time user on fresh Linux VM installs and reaches first posted review in 15 minutes or less, with at most 3 commands and zero values copied; minutes and command count are recorded. (NFR-15; manual)
- AC-45: Ruff, mypy, `lint-imports` (engine-is-pure and layers contracts), pip-audit and `scripts/check_no_todos.sh` pass; coverage at least 85%; adding forbidden import to `engine/` fails build. (NFR-16, NFR-18)
- AC-46: CI suite runs with real Postgres, real local model and recorded-response fault servers, none mocked; sandbox end-to-end test (open, fix-push, new bug, reply, `/ignore`, close) passes before release. (NFR-17; end-to-end part manual)
- AC-47: With network access limited to GitHub and local model, stack installs and reviews PR; dashboard makes no external request; code leaves host only to those two destinations. (NFR-6, NFR-19; manual)

## Proposed architecture (guidance, not binding)

Flow: GitHub webhook -> `web` (verify, rate-limit, dedupe, persist job) -> `jobs` runner claims by kind -> handler does all IO, feeds pure `engine` -> results post via `github`. One `app` image runs web and workers by `ROLE`; Postgres is queue, state, memory and config.

Layout (`src/pr_review/`):
- `web/`: FastAPI app, webhook intake, `setup/` manifest flow and presets, dashboard, admin API, `/metrics`.
- `jobs/`: Postgres queue, lease, retry, LISTEN/NOTIFY, handlers, runner loop.
- `engine/`: pure review core: plan, repomap, context, generate, verify, reply, reconcile, walkthrough, findings, prompts, schemas.
- `github/`: App auth, REST and GraphQL client, posting, threads, check runs, event parsing. `git/`: mirror, worktree.
- `signals/`: linters, CI results, test and coverage parsers. `llm/`: LiteLLM provider, roles, guard, budget.
- `store/`: SQLAlchemy models, repositories, migrations, retention, Fernet crypto. `checks/`: setup probes. `sandbox/`: opt-in runner. `core/`: bootstrap settings, logging, redaction, metrics.
- `eval/`: Martian runner, own C#/Rust cases, committed results.

## Risks

- False positives erode trust: evidence rule, verify pass, confidence bar, learnings, per-release precision; local models may miss 60% target.
- Model quality versus hardware: 30B model needs 24 GB or a GPU; benchmark laptop and server tiers, warn on undersized choices.
- Prompt injection: delimited data, no tools, schema validation, verify pass.
- Linter and git attack surface: bundled configs only, hardened git, opt-in sandbox.
- GitHub permission gaps (`resolveReviewThread`, `minimizeComment`) or GHES differences: probes report them; confirm early.
- Benchmark validity: free judge model differs from published leaderboards; name judge, compare like with like; dataset and tree-sitter pack licences unconfirmed.
- Scope: rebuilt engine plus lifecycle, conversation, install and dashboard is large; each phase ends green.

## Success criteria

- Setup start to first posted review on fresh Linux host, timed with first-time user: 15 minutes or less, at most 3 commands, zero values copied by hand (AC-44).
- Precision of at least 60% on fixed public eval set, run and published every release; recall as high as possible without lowering precision; revisit target after chosen model's first measurement (AC-41, AC-42).
- Pilot acceptance rate (bot comments resolved, applied or 👍 against 👎 or ignored) of at least 50% across 2-3 pilot clients; launch measure, not build measure.

## Open questions

1. Groq API key: owner supplies free key for eval judge before first baseline run (FR-43).
2. Cloud GPU VM for server-tier model benchmark in Phase 6: set up with owner (FR-3, FR-43).
3. Whether installation token can call `resolveReviewThread` and `minimizeComment`, and with which permission (FR-10, FR-26).
4. Martian dataset licence: confirm from its LICENSE file before results are published (FR-43).
5. `tree-sitter-language-pack` licence: confirm before adding dependency (FR-13).
