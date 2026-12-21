# heldout4: fourth held-out CV split (EXP-009 round 3)

Five layouts and five personas written after the round-3 parser fixes (UK dates, headings on the
content line, Unicode names, header name shapes, `Title (Employer)`, a pronoun line) and
**measured exactly once**. Its `baseline.json` files are those first-run numbers, failures
included; nothing was tuned on it. Like the other splits it is a golden-set root of its own
(`--golden docs/evals/heldout4`), synthetic from top to bottom, with personas in
`scripts/cvgen/heldout4_personas.py`.

## Content

| Part | Content |
|---|---|
| `cv_parse/cvs/` | 25 PDFs (5 personas x 5 layouts) and their `*.truth.json` |
| `pii/pii.jsonl` | 31 text documents: 5 personas x 6 header shapes, and a trap-only document |

Layouts (`scripts/cvgen/heldout4.py`): `us_resume` (Objective section, employer on one line and
title with full-month dates below it), `designer_two_tone` (coloured band, `Title / Employer`,
`now`, a `Toolbox` heading for the skills), `graduate_education_first` (education first,
internships dated `Jun - Sep 2023`, a projects section), `contractor_contracts` (many short
contracts, `Title, Employer (9 month contract)`) and `moderncv_like` (a date column beside each
entry, rules under headings, a label column in the skills block). PII header shapes:
`plain_header`, `caps_name`, `honorific`, `contact_first`, `title_suffix`, `name_label`
(`Name: ...`).

Personas: a Yoruba-origin name, a hyphenated Tamil-origin surname, a Danish name with `o` and `ae`
(accented letters the base fonts draw), an Irish name with an accent and an apostrophe, and a single-word
name (a mononym). Only glyphs the PDF base fonts draw are used, and
`tests/eval/test_heldout_sets.py::test_generator_draws_its_own_glyphs` checks every split's text
layer, so no layout is a generator artefact (the defect that spoiled one layout of held-out 3).

## Run, regenerate

```
uv run odyssean metrics cv-parse --golden docs/evals/heldout4
uv run odyssean metrics pii --golden docs/evals/heldout4
python -m cvgen.heldout_set heldout4 [--check]     # with scripts on PYTHONPATH
```

A later fix that raises these numbers re-baselines on purpose, and this split is then no longer
independent. Field accuracy of a CV is capped at about 0.93 to 0.95 (street versus street and
city).

## Update 2026-12-20: no longer independent

The UK-layout rules added to the parser on 2026-12-20 were written with [EXP-009](../../experiments/EXP-009.md) open, and that write-up lists this set's failure causes. The files and failures of this set were not read, but several new rules match those causes, so the improvement here (field accuracy 0.386 to 0.647, roles F1 0.200 to 0.728) overstates how the parser does on a layout nobody has looked at. `cv_parse/baseline.json` still holds the earlier numbers and was not regenerated; `designer_two_tone` and `moderncv_like` did not improve (0.216 and 0.234). See [EXP-025](../../experiments/EXP-025.md).
