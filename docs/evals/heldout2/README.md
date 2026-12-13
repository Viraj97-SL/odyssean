# heldout2: second held-out CV split (EXP-009)

Four more layouts, written after the parser fixes that followed `heldout1` and never used to tune
anything: this split's score is the generalisation number. Like `heldout1` it is a golden-set root
of its own (`--golden docs/evals/heldout2`), synthetic from top to bottom, with personas in
`scripts/cvgen/heldout_personas.py` that no earlier set or fix has seen.

## Content

| Part | Content |
|---|---|
| `cv_parse/cvs/` | 12 PDFs (3 personas x 4 layouts) and their `*.truth.json` |
| `pii/pii.jsonl` | 13 text documents: 3 personas x 4 header shapes, and a trap-only document |

Layouts (`scripts/cvgen/heldout2.py`): `timeline_dates` (dates in a column beside each entry),
`category_skills` (capitalised headings, skills grouped under `Languages:` and `Cloud and data:`),
`centered_header` (centred name, labelled contact line, `Employer | Title` entries, `MM/YYYY`
dates at the right edge) and `boxed_headings` (section headings in bordered bars). PII header
shapes: `labelled_contacts`, `contact_first`, `two_line_name` (first name and surname on separate
lines) and `name_with_parenthetical` (`Name (she/her)`).

## Run, regenerate

```
uv run odyssean metrics cv-parse --golden docs/evals/heldout2
uv run odyssean metrics pii --golden docs/evals/heldout2
python -m cvgen.heldout_set heldout2 [--check]     # with scripts on PYTHONPATH
```

The committed `baseline.json` files were re-baselined after EXP-009 round 2 fixed the causes this
split exposed (title and employer order, titles with organisation words, two-line names and
pronouns). This split is therefore **no longer independent**. Its first-run numbers (field accuracy
0.816, roles F1 0.72, name recall 0.40) are recorded in EXP-009. Field accuracy of every CV is
capped at 0.947 (street versus street and city).
