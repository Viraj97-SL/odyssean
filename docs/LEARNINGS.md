# Learnings Log
Newest first. Recurring learnings get promoted to rules in CLAUDE.md.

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
