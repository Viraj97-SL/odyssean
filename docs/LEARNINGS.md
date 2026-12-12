# Learnings Log
Newest first. Recurring learnings get promoted to rules in CLAUDE.md.

## 2026-12-12: pre-commit hooks on Windows (gitleaks, mypy, ruff alias)
- Context: T02, running `pre-commit run --all-files` on a Windows dev machine
- What happened: the gitleaks hook is `language: golang`; pre-commit downloaded a Go toolchain and compiled it, which worked but took about 10 minutes on first run (cached afterwards). The upstream `ruff` hook id is a legacy alias for `ruff-check`. The `mirrors-mypy` hook runs in an isolated env without pydantic, so strict mypy would fail on the pydantic plugin.
- Root cause: hook environments are isolated from the project's venv
- Lesson: use `ruff-check`, and run mypy as a `repo: local` hook through `uv run` so it sees project dependencies. CI also runs gitleaks as an action, so the local hook is a convenience, not the only gate.
- Action taken: `.pre-commit-config.yaml` updated accordingly
- Tags: #tooling #windows

## 2026-07 (carried over from JobForge v0.x): fuzzy dedup must exclude title from shingles
- Context: MinHash near-duplicate detection across boards
- What happened: including the job title in shingles pushed Jaccard for true duplicates below threshold
- Root cause: boards rewrite titles far more than descriptions (measured, not guessed)
- Lesson: measure similarity distributions on labelled pairs before choosing features/thresholds
- Action taken: title excluded from shingles; re-validate in the dedup EXP
- Tags: #data #dedup

## 2026-07 (carried over): dual import paths load modules twice
- What happened: `jobforge.X` and `src.jobforge.X` were imported as separate modules, breaking test DB isolation
- Lesson: one import root only (src layout, installed package); enforce with ruff/pytest config
- Tags: #testing #python

## Template
## YYYY-MM-DD: <short title>
- Context:
- What happened:
- Root cause:
- Lesson:
- Action taken:
- Tags:
