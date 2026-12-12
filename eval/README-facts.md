# Spike facts (T-50)

Checked 2026-12-12. Answers to the three open questions in the TDD ("first build phase must confirm").

## 1. Martian dataset licence: MIT

- Source: `LICENSE` in https://github.com/withmartian/code-review-benchmark at commit
  `74de5aed39912665aa93dd4921141e5af1d6b4ca` (the commit pinned in `eval/config.toml`).
- "MIT License, Copyright (c) 2025 Martian (withmartian.com)". We may use, copy and publish results; keep the notice
  if we redistribute the data. We do not commit the dataset; `eval/run.py --fetch` downloads it.

## 2. tree-sitter-language-pack licence: MIT

- Version checked: 2.1.1 (PyPI, `License-Expression: MIT`; wheel ships `licenses/LICENSE`). Repo:
  https://github.com/xberg-io/tree-sitter-language-pack.
- Design note for T-63 (repo map): the 2.x wheel is about 3 MB and does not bundle the 426 grammars. It downloads them
  at runtime from a remote manifest (`DownloadManager`, `cache_dir`). Self-hosted installs must not fetch at review
  time, so the Docker build has to pre-download the six languages we use (Python, JS/TS, Go, Java, C#, Rust) into a
  fixed cache dir, pinned with the package version. Each grammar carries its own licence; the six we use are the
  upstream `tree-sitter/*` grammars (MIT).

## 3. Installation token vs `resolveReviewThread` / `minimizeComment`

Verified against the dev App (`pr-review-agent-dev-bhaviknagre`, installed on `bhaviknagre/pr-review-sandbox`) via
GraphQL, on the App's own review threads in sandbox PR #371. Each change was undone straight after.

- minimizeComment: allowed. A token scoped to `contents: read, pull_requests: write` minimized the App's review
  comment (`classifier: OUTDATED`) and `unminimizeComment` restored it.
- resolveReviewThread: FORBIDDEN ("Resource not accessible by integration") with that scoped token and with the
  App's full permission set (`pull_requests: write`, `contents: read`, `metadata: read`). `unresolveReviewThread`
  is refused the same way.
- The cause is the App's permissions, not the PR state: the owner's own `gh` login resolved and unresolved the same
  thread on the same closed PR.
- Effect on the design: FR-26's "resolve the thread with Fixed in `<sha>`" does not work with the permissions
  FR-10 lists today. Owner decision pending (see the T-50 PR).
