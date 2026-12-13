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
a publications list), `compact_skills_bar` (`Title @ Employer`, `2019-03 – Present`, skills in a bar
and no skills section), `photo_box` (photo placeholder, two-line name with pronouns, full month
names, `Employer - Title`) and `timeline_rail` (dates wrapped over two lines in a left rail,
`Title (Employer)`). PII header shapes: `plain_header`, `two_line_pronouns`, `surname_first`,
`pronoun_own_line`, `title_suffix`.

Generator defect, fixed after the first run: Helvetica has no glyph for the arrow that
`compact_skills_bar` used as its date separator, so its dates were extracted as `2021-06 fi Present`
and no parser could read them. The first-run `baseline.json` files (field accuracy 0.516) included
that defect. The layout now uses an en dash (`2021-06 – Present`) and the PDFs and manifest were
regenerated; truth files are unchanged. EXP-009 round 3 reports the corrected number separately,
labelled as a re-run after a generator fix.

## Run, regenerate

```
uv run odyssean metrics cv-parse --golden docs/evals/heldout3
uv run odyssean metrics pii --golden docs/evals/heldout3
python -m cvgen.heldout_set heldout3 [--check]     # with scripts on PYTHONPATH
```

This split is now **seen**: round 3 fixed its causes (UK dates, headings, names) and its
`baseline.json` files were re-baselined on purpose. The first-run figures (field accuracy 0.516,
name recall 0.33) are in EXP-009. A later fix that raises these numbers re-baselines again. Field accuracy of a CV is capped at about 0.93 to 0.95 (street versus street and city).
