# ADR-0007: Docling runs in its own environment, not as an extra of the main project
- Status: Accepted (2026-12-14, maintainer)
- Date: 2026-12-12
- Deciders: Repo maintainer
- Related: [SPEC-002](../specs/SPEC-002-cv-and-matching.md) (FR-2, NFR-6, FR-38, assumption 3); [PLAN-002](../plans/PLAN-002.md) (C01, section 7, C20, C21); EXP-009 (C81)

## Context
SPEC-002 FR-2 names Docling (MIT) as the layout fallback for multi-column, table and sidebar CVs. PLAN-002 section 7 expected the conflict with the base `typer>=0.29` to come from `docling-slim[standard]` and proposed installing `docling-slim` without that extra. The C01 spike (2026-12-12, `uv lock` with uv 0.13.1) shows the pin is lower in the tree: `docling-slim` (any 2.158.x) requires `docling-core>=2.109`, and every `docling-core` release checked (2.70, 2.90, 2.100, 2.110) requires `typer<0.28` (0.25 or 0.27 in older ones) in its base dependencies. So no extras selection avoids it. The rest of the new extras (`pdfplumber`, `python-docx`, `presidio-analyzer`, `gliner`, `sentence-transformers`, `bm25s`, `fastapi`, `uvicorn`, `jinja2`, `python-multipart`) resolve together with `typer>=0.29` and `transformers` 5.22.2 (inside gliner's `<5.23` window).

## Options considered
### Option A: Docling in an isolated uv project, called through the sandbox subprocess interface (chosen)
- Pros: no change to the base `typer>=0.29` (SPEC-001 CLI); the main lock stays small and resolvable; Docling's heavy tree (torch, torchvision, scipy, rtree) is optional and never touches the base install or the snapshot image; the CV parser already runs extractors in a sandboxed subprocess (C15), so a second interpreter is the same interface.
- Cons: a second lock file (`tools/docling-env/uv.lock`) to keep current and audit; the user has to create the environment once (`uv sync --project tools/docling-env`); a startup cost per call; the main process and Docling share no Python objects, so results cross as JSON (which the extractor protocol already requires).
- Cost: low. Risk: drift between the two environments; mitigated by a `uv lock --check` test for both roots and by pip-audit running on both.

### Option B: Lower the base Typer pin to `<0.28`
- Pros: one environment.
- Cons: changes a SPEC-001 dependency for an optional feature; the base install would be held back by a layout fallback most users do not need; the pin would re-break on each docling-core release that narrows it further.

### Option C: Drop Docling and use pdfplumber only
- Pros: simplest, lightest.
- Cons: against FR-2 and assumption 3; two-column and table CVs are the stated failure case of pdfplumber; EXP-009 has not yet measured that gap, so dropping it now would be a guess.

## Decision
We choose Option A, as PLAN-002 C01 allowed. `tools/docling-env/` holds a `package = false` uv project depending on `docling-slim[convert-core,format-pdf,format-pdf-docling,format-docx,models-local]==2.158.0`; it locks to 98 packages including torch 2.15.0 and typer 0.27.3. rapidocr and the other OCR extras are not requested (OCR is out of scope). The layout and table models are downloaded only by an explicit user action, with the checksum manifest from C33. The `cv` extra of the main project does not mention Docling; a test asserts that.

## Consequences
- Positive: the base install and the weekly snapshot image are unchanged; Docling is optional.
- Negative / accepted trade-offs: two lock files; a one-time extra setup step for users who want the layout fallback; the C20 router must treat "Docling environment missing" as a clear, non-silent degraded state.
- Follow-ups and revisit trigger: C20 implements the subprocess call (`uv run --project tools/docling-env ...`) behind the `TextExtractor` protocol; if a docling-core release drops the `typer<0.28` pin, fold Docling into the `cv` extra and supersede this ADR. EXP-009 (C81) decides whether the fallback earns its weight.
