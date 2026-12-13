# heldout3: third held-out CV split (EXP-009 round 2)

Five layouts written after the round-2 parser fixes (title versus employer evidence, two-line and
pronoun names) and **measured exactly once**; its `baseline.json` files are those first-run
numbers, failures included, and nothing was tuned on it. Like the other splits it is a golden-set
root of its own (`--golden docs/evals/heldout3`), synthetic from top to bottom, with personas in
`scripts/cvgen/heldout3_personas.py` (an accented and hyphenated surname, a middle name).

## Content

| Part | Content |
|---|---|
| `cv_parse/cvs/` | 15 PDFs (3 personas x 5 layouts) and their `*.truth.json` |
| `pii/pii.jsonl` | 16 text documents: 3 personas x 5 header shapes, and a trap-only document |

Layouts (`scripts/cvgen/heldout3.py`), each with its own header and date format: `europass` (label
column, `Title at Employer`, `DD/MM/YYYY`), `academic` (`Employer -- Title`, `Sep 2017 to Apr 2019`,
a publications list), `compact_skills_bar` (`Title @ Employer`, `2019-03 -> Present`, skills in a bar
and no skills section), `photo_box` (photo placeholder, two-line name with pronouns, full month
names, `Employer - Title`) and `timeline_rail` (dates wrapped over two lines in a left rail,
`Title (Employer)`). PII header shapes: `plain_header`, `two_line_pronouns`, `surname_first`,
`pronoun_own_line`, `title_suffix`.

Known generator defect, left in place so the first run stays the first run: Helvetica has no glyph
for the arrow in `compact_skills_bar`, so its dates are extracted as `2021-06 fi Present`. No parser
could read them; read that layout's numbers as a generator artefact, not a parser result.

## Run, regenerate

```
uv run odyssean metrics cv-parse --golden docs/evals/heldout3
uv run odyssean metrics pii --golden docs/evals/heldout3
python -m cvgen.heldout_set heldout3 [--check]     # with scripts on PYTHONPATH
```

A later fix that raises these numbers re-baselines on purpose, and this split is then no longer
independent. Field accuracy of a CV is capped at about 0.93 to 0.95 (street versus street and city).
