# cv_parse: CV parsing evaluation set

Synthetic CVs for the parser, the extractors and the validation limits (SPEC-002 FR-34, FR-1,
FR-28, AC-1). Nobody here is a real person: the personas are invented (`odyssean.metrics.personas`
and the variants in `scripts/cvgen/variants.py`) and every identifier sits in a range reserved for
fiction. Ground truth is known by construction (`label_quality: synthetic_known`); no model
labelled anything, and this folder is not a silver set, so it has no rubric or kappa.

## Content

| Part | Files | Purpose |
|---|---|---|
| `cvs/` | 30 PDFs (6 personas and variants x 5 templates) and 30 `*.truth.json` | per-template parsing accuracy (C66) |
| `adversarial/` | 7 small files; the 12 MiB oversize file is generated on demand | validation, injection and sandbox tests |
| `manifest.json` | file list, template, expected parse outcome, sha256 | integrity and discovery |

Templates: `single_column`, `two_column`, `table`, `sidebar` (the last three carry protected
attributes, FR-5) and `scanned` (an image-only PDF; the expected outcome is `no_extractable_text`,
OCR is out of scope). The truth file holds the expected profile fields and the planted PII.

Adversarial kinds (`expected` in the manifest says what a correct system does): `hidden_text_pdf`,
`hidden_text_docx` and `zero_width_docx` (injection payload a reader cannot see), `wrong_magic_pdf`
and `wrong_magic_docx`, `twelve_page_pdf` (over the 10 page limit), `oversize_pdf` (12 MiB, over
the 5 MB limit; created by `cvgen.adversarial.make_oversize_pdf`, never committed) and
`parser_timeout_pdf` (8 KB on disk, a content stream that takes pdfplumber tens of seconds).

## Regenerate or check

`python -m cvgen.evalset docs/evals/cv_parse [--check]` (with `scripts` on `PYTHONPATH`, as pytest
does). `--check` compares truth files and manifest structure with a fresh build; the file hashes
are verified by `tests/eval/test_cv_parse_set_hygiene.py`. Do not edit these files by hand.

## Baseline for the CI gate

`baseline.json` holds the committed per-template numbers that `odyssean metrics cv-parse` gates on
(tolerance 0.02; a rate worse than its baseline by more than that exits 1). It records what the
current deterministic code scores, not the provisional targets of SPEC-002 section 7. Refresh it
deliberately with `--update-baseline` and commit the change with the reason.
