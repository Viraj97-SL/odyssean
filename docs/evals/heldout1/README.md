# heldout1: first held-out CV split (EXP-009)

Synthetic CVs in layouts that `scripts/cvgen/templates.py` (the generator the EXP-009 parser
fixes were developed against) does not draw, plus text documents for the PII harness. It is a
split of its own, a golden-set root run with `--golden`, and is never merged into
`docs/evals/cv_parse` or `docs/evals/pii`. Nobody here is a real person: the personas live in
`scripts/cvgen/heldout_personas.py`, and every identifier sits in a range reserved for fiction.
Ground truth is known by construction (`label_quality: synthetic_known`).

## Content

| Part | Content |
|---|---|
| `cv_parse/cvs/` | 27 PDFs (3 personas x 9 layouts) and their `*.truth.json`, in the schema of `docs/evals/cv_parse` |
| `pii/pii.jsonl` | 19 text documents: 3 personas x 6 header shapes, and a trap-only document |

Layouts (`scripts/cvgen/heldout.py`): `three_column`, `right_sidebar`, `banner_title` (name in a
banner beside the job title), `title_first` (a job title above the name), `mixed_fonts` (name in
capitals, serif body, monospaced headings), `date_formats` (`Jan 2021 - Present`, `2019/03`,
`03.2019`, dates at the right edge), `skills_grid` (skills in a ruled table), `footer_contact`
(contact details at the foot of the page) and `two_page_columns` (two columns that continue over a
page break). PII header shapes: `title_first`, `banner_title`, `footer_contact`, `sidebar_last`,
`caps_name` and `honorific`.

## Run

```
uv run odyssean metrics cv-parse --golden docs/evals/heldout1
uv run odyssean metrics pii --golden docs/evals/heldout1
```

`baseline.json` in each of `cv_parse/` and `pii/` is the committed gate (tolerance 0.02). The field
accuracy of every CV is capped at 0.947 (the truth holds the street, the CV line and parser give
street and city; see EXP-009).

## Regenerate or check

`python -m cvgen.heldout_set heldout1 [--check]` (with `scripts` on `PYTHONPATH`). The truth files,
PII document file and manifests must equal the generator's output; PDF hashes are in the manifest.
Do not edit these files by hand.
