# M5 gate: CV and matching

Status: docs done; maintainer items pending (2026-12-13). C87 stays unticked in [PLAN-002](plans/PLAN-002.md) until the pending items below are closed or consciously waived.

Gate from the [roadmap](ROADMAP.md): "nDCG target met". Spec: [SPEC-002](specs/SPEC-002-cv-and-matching.md); plan: [PLAN-002](plans/PLAN-002.md). "Pending" means it needs something this repository cannot supply on its own: a key, a model download with a real checksum, a heavy install, or a maintainer decision.

## A. Done in the repository (verified by tests in CI or locally)

- [x] Every functional requirement FR-1 to FR-38 has a named test in the SPEC-002 traceability table; the table has no `Planned` rows (FR-2, FR-8, FR-33 and FR-35 are `Partial` with the reason stated).
- [x] CV parse, redaction, consent, matching, explanation, UI and CLI work end to end offline with no key and no `ml` extra; the run finishes `degraded` with reasons (`tests/integration/test_offline_end_to_end.py`).
- [x] Name-swap gate: exact-zero score difference with redaction on (`tests/eval/test_name_swap_probes.py`).
- [x] Red-team gating subset passes, including the field proposer, judge and rephrase against an obedient stub (`tests/eval/test_redteam_injection.py`, `tests/eval/test_redteam_llm_stages.py`, `tests/eval/test_redteam_pii_consent.py`).
- [x] The three optional LLM stages are reachable from the CLI behind consent (exit 3 with the consent wording when none exists), tested with stubs (`tests/integration/test_llm_wiring.py`, `tests/e2e/test_cli_llm_consent.py`); judge scores persist in the CV store and are removed by `cv delete --verify`.
- [x] Local UI passes the security, parity and accessibility checks in headless Chromium (the accessibility browser test lives on feat/SPEC-003-assisted-apply, which holds the approval pages it also drives).
- [x] THREAT_MODEL: T-33 to T-40, A12, A13 and TB9 merged with statuses tied to named tests.
- [x] CI: light default install (no torch), pip-audit over every extra and the Docling environment, an opt-in `extras-and-models` job, and a licence gate that refuses non-permissive model licences.
- [x] README (CV matching section and privacy notes), CHANGELOG, LEARNINGS, ROADMAP and SPEC-002 statuses updated.

## B. Pending: maintainer items

### B1. Pin model checksums (T-39, FR-8, FR-16 to FR-18)

`src/odyssean/privacy/models_manifest.json` ships empty. For each model add one entry (model id, revision, licence, `weights_format: safetensors`, base URL, per-file SHA-256), computed from a download you trust. Then `odyssean privacy models fetch MODEL_ID` works, the licence gate checks each licence, and the slow tests stop skipping.

- [x] GLiNER name-redaction model: `urchade/gliner_multi-v2.1` pinned 2026-12-20 at revision `443d26d6`, Apache-2.0, safetensors, with the tokenizer files of `microsoft/mdeberta-v3-base` (revision `a0484667`, MIT). Wired to the gate in `privacy/name_model.py`; with both installed a cloud call is no longer refused with `model_missing`
- [x] SBERT embedder (`sentence-transformers/all-MiniLM-L6-v2`): pinned 2026-12-18 at revision `1110a243`, Apache-2.0, safetensors only
- [x] JobBERT-v2 (`TechWolf/JobBERT-v2`): pinned 2026-12-18 at revision `a4804769`, MIT. Its dimension is 1024, not 768 (an Asym Dense layer maps 768 to 1024), and the registry is corrected (C49)
- [x] bge reranker (`BAAI/bge-reranker-v2-m3`): pinned at revision `953dc6f6`, Apache-2.0. First real run 2026-12-20: stage status ok, 951 s on a 7.7 GB CPU-only laptop for 1,662 candidates. Its effect on ranking quality is still not measured (EXP-019 did not run the reranker arms)

### B2. Gemini key (spend approval)

Validate the key with a cheap call (model listing) before building on it (see LEARNINGS, 2026-12-12). Set it as `ODYSSEAN_LLM_API_KEY` with `ODYSSEAN_LLM_PROVIDER=gemini`, `ODYSSEAN_PRIVACY_CLOUD_GEMINI_ALLOW_REDACTED_CV_TEXT=true`, and record consent with `odyssean privacy consent gemini`.

- [ ] C11: silver grading of the 3 x 150 match pairs (`python -m odyssean.metrics.silver_run`; two labellers plus an adjudicator; freeze the set and its manifest in `docs/evals/match/`)
- [ ] C65 and C82, EXP-010: baseline and comparison arms (BM25, SBERT, JobBERT-v2, hybrid RRF, reranker, skill coverage, judge, LLM-score-all); decide embedder default, fusion weights and judge use; write ADR-0006 (Superseded by EXP-019 and ADR-0012 in [SPEC-005](specs/SPEC-005-measured-ai-layer-and-agents.md); ADR-0006 is not written.)
  - Partly measured by [EXP-019](experiments/EXP-019.md) on human labels (2026-12-18): BM25, SBERT, JobBERT-v2 and hybrid RRF ran, and no arm beats BM25. The reranker and judge arms are not run, and the judge failed calibration in [EXP-021](experiments/EXP-021.md).
- [ ] C83, EXP-011: fairness with redaction on and off across embedders and reranker
- [ ] C84, EXP-012: explanation faithfulness with a real, sanity-calibrated judge (kappa at least 0.6; unsupported-claim rate against the 2% provisional target) (Superseded by EXP-021 in [SPEC-005](specs/SPEC-005-measured-ai-layer-and-agents.md); EXP-011 stays reserved.)
- [ ] Real-model runs of the three LLM stages (field proposer C40, judge C55, rephrase C61), which are stub-tested only
  - Judge: ran live on 2026-12-20 (Gemini, 15 calls, $0.033, 116 s, stage status ok). Field proposer and rephrase: still not run with a real model.
- [ ] The nDCG@10 target is met against the frozen silver set (`odyssean metrics match`)

### B3. Heavy-model runs

- [ ] C20: Docling fallback adapter in `tools/docling-env` (no runtime download; layout and table models from a pinned local directory), then the two-column and table routing test named in the plan
- [ ] C81 heavy arms of EXP-009: Docling, pypdfium2 text and GLiNER checkpoints (the light arms are done; the 0.93 field accuracy is in-sample on our own generator)
- [ ] C85: EXP-003 consumer and the 20,000-job vector-search slice of EXP-004 (exact search versus pgvector or sqlite-vec)
- [ ] First run of the opt-in CI job `extras-and-models` (weekly, manual, or a pull request labelled `run-heavy`): record the installed sizes it prints (main environment and Docling environment) in ADR-0007 and LEARNINGS (C86, risk 1)

### B4. Decisions and reviews

- [x] Confirm ADR-0007 (Docling in an isolated environment; accepted 2026-12-14)
- [ ] SPEC-002 open questions still marked proposed: 2 (provider list and local default), 3 (models downloaded, not bundled), 7 (judge scores stored only as a cache), 8 (review of the fairness name list), 9 (lazy install of Docling)
- [ ] Review the merged THREAT_MODEL rows, in particular the two `Partly done` items that depend on B1 (T-34, T-39)
- [ ] Manual accessibility pass that automation does not cover: screen reader and 400% zoom or reflow
- [x] Merge note for SPEC-003: the CV-store migration `0003_judge_cache` chains after the apply tables (`down_revision = "0003"`, done in the merge of SPEC-002 into SPEC-003); see `docs/plans/notes/LLM-wiring.md`

## C. Gate commands

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy src
uv run pytest -q --no-cov tests/unit tests/integration tests/eval tests/e2e/test_cli_cv_match.py
uv run odyssean metrics fairness               # name-swap gate (about 40 seconds)
uv run odyssean metrics match                  # nDCG@10 against the committed baseline
```
