# Human labelling rubric (rubric-v1)


Version: rubric-v1
Status: draft
**Status: Draft, for maintainer review before labelling starts.** Version string: `rubric-v1`.
FR-8 of [SPEC-005](../../specs/SPEC-005-measured-ai-layer-and-agents.md) requires the maintainer to
approve this file before the first label is saved; each manifest records the version. A change after
approval is `rubric-v2` and a new label set, never an in-place edit.

All examples below are invented. They are not real postings and name no real employer or person.

## Ground rules

- Label what the text says, not what you expect from the employer. Nothing the system believes (a rule-assigned family, a cluster id, a score) is shown to you, and you do not guess it.
- Use only the stripped text on screen. Do not look anything up.
- Every control starts empty. Pick a value, or `unsure`, or `skip`. See "unsure and skip" at the end.

## 1. Role family (postings set)

Exactly one value from the repo's `RoleFamily` enum (`odyssean.domain.job`). Decide from the job
title first. Use the opening of the description only when the title is generic (for example
"Engineer II"). A tool named in passing never decides the family.

| Value | Choose it when the job is mainly about | Typical titles |
|---|---|---|
| `ml_engineer` | building and shipping machine-learning models and their code, including computer vision, NLP and speech engineering | Machine Learning Engineer, Computer Vision Engineer |
| `data_scientist` | analysis, experiments and modelling to answer questions; "AI/ML scientist" titles | Data Scientist, NLP Scientist |
| `ai_engineer` | building products on top of existing models: LLM applications, prompting, agents, retrieval | AI Engineer, LLM Engineer, Prompt Engineer |
| `data_engineer` | pipelines, warehouses and data platforms; analytics engineering | Data Engineer, Analytics Engineer |
| `research` | original research: publishing, new methods; "applied scientist" | Research Scientist, Research Engineer, Applied Scientist |
| `mlops` | the platform and operations around models: deployment, monitoring, ML infrastructure | MLOps Engineer, ML Platform Engineer |
| `analyst` | reporting, dashboards and business analysis | Data Analyst, BI Analyst |
| `other` | none of the above, including software roles with no ML or data focus | Backend Developer, Product Manager |

Tie-breaks: if two families fit, choose the one the title names. If the title is silent, choose the
one that takes most of the described duties. If you still cannot choose, use `unsure`.

Worked examples (invented):

1. Title "Machine Learning Engineer, Vision". Duties: train and deploy detection models. Label `ml_engineer`.
2. Title "Applied Scientist". Duties: develop new ranking methods and write papers. Label `research`.
3. Title "Software Engineer". Description opens: "You will build LLM agents and retrieval pipelines for our assistant." Label `ai_engineer` (generic title, so the opening of the description decides).
4. Title "Analytics Engineer". Duties: model warehouse tables, maintain dbt-style transformations. Label `data_engineer`.
5. Title "Backend Developer". Duties: payments APIs; the description mentions "our team uses ML scoring". Label `other` (a passing mention never decides).

## 2. Seniority (postings set)

Exactly one value from the repo's `Seniority` enum. The title decides when it carries a level; the
description (explicit level words, then years of experience) is used only when it does not.

| Value | Choose it when |
|---|---|
| `intern` | internship, placement, apprenticeship, year in industry, co-op |
| `junior` | junior, graduate, entry level, early career, trainee; a stated minimum of 0 to 1 years |
| `mid` | mid-level or intermediate; a stated minimum of 2 to 4 years |
| `senior` | senior (or Sr); a stated minimum of 5 or more years with no higher title |
| `lead_plus` | principal, staff, lead, head of, director, VP, chief, or a manager of an engineering, science or data team |
| `unknown` | neither title nor description signals a level |

A title level is never overridden by the description: "Senior Data Scientist" asking for "3 years"
is `senior`. `unknown` is a real answer (the text gives no level), not the same as `unsure`.

Worked examples (invented):

1. "Graduate Machine Learning Engineer" with no other level cue: `junior`.
2. "Data Scientist". Description: "at least 5 years of experience". `senior`.
3. "Staff ML Platform Engineer": `lead_plus`.
4. "Data Analyst". No level word and no years stated: `unknown`.
5. "Engineering Manager, Data": `lead_plus`.

## 3. Salary (postings set, optional)

Optional per posting. Record what the text states, not what you infer. The fields are:

| Field | Values |
|---|---|
| `min`, `max` | numbers as written; one of them may be absent when only a single figure is given |
| `currency` | ISO 4217 code, for example `GBP` |
| `period` | one of the repo's `SalaryPeriod` values: `year`, `day`, `hour`, `month` |
| `not_stated` | choose this when the text gives no pay figure at all |

Rules: do not convert currencies or periods. Ignore benefits, bonuses and equity. A range like
"50,000 to 60,000 per year" is min 50000, max 60000, `GBP` only if the currency is shown, period
`year`. If a figure is present but its currency or period is unclear, label what is clear and use
`unsure` for the item's salary. You may skip salary for any posting; a skipped salary is recorded
as skipped, not as `not_stated`.

Worked examples (invented):

1. "Salary: 55,000 to 65,000 GBP per annum": min 55000, max 65000, `GBP`, `year`.
2. "Day rate 450 to 550 GBP": min 450, max 550, `GBP`, `day`.
3. "Competitive salary and benefits": `not_stated`.
4. "Up to 70k": max 70000; currency and period only if shown in the text.

## 4. Duplicate posting (pairs set)

You see two postings, A and B, and answer `duplicate`, `not_duplicate`, `unsure` or `skip`.

Two postings are **duplicates** when they advertise the same single vacancy: the same employer,
the same role at the same level, and the same location (city or the same remote arrangement).
These differences do not matter: a reposted date, a different job board, a company-suffix change
(for example "Example Labs" and "Example Labs Ltd"), a reworded or shortened description, or a
different reference number for the same vacancy.

Two postings are **not duplicates** when any one of these differs: employer, role or family,
seniority, or location. Several openings for the same role in different cities are separate
postings; so are two different roles at one employer.

If the same employer posts the same role and level in the same city twice and you cannot tell
whether it is one vacancy or two, label `duplicate` only if the texts are materially the same.
Otherwise use `unsure`.

Worked examples (invented):

1. A: "ML Engineer, Example Labs, London" and B: "Machine Learning Engineer, Example Labs Ltd, London" with the same duties. `duplicate`.
2. A: "Data Engineer, Sample Co, London" and B: "Data Engineer, Sample Co, Leeds". `not_duplicate`.
3. A: "Senior Data Scientist, Sample Co" and B: "Data Scientist, Sample Co", same city. `not_duplicate` (level differs).
4. A on one board and B on another, same title, employer and city, descriptions differ only in boilerplate. `duplicate`.

## 5. Relevance grade (CV-job pairs set)

You see a synthetic CV summary and one posting. Grade how well the posting fits the person, 0 to 3.
The meanings reuse the grades in [docs/evals/match/README.md](../match/README.md):

| Grade | Meaning |
|---|---|
| 3 | the person's target role, at the same seniority, and at least two thirds of the required skills are the person's |
| 2 | the target role within one level, and at least one third of the skills match |
| 1 | an adjacent role with matching skills, or the target role two or more levels away |
| 0 | a different role: no shared skills, or only keywords |

Judge the role, the level gap and the skills in the text. Do not reward a long or well-written
posting, and do not use the posting's employer or location unless the CV summary states a
requirement about them.

Worked examples (invented persona "Persona P": mid-level data scientist; Python, statistics, forecasting):

1. "Data Scientist, mid-level; Python, statistics, forecasting, SQL": grade 3.
2. "Senior Data Scientist; Python, statistics, causal inference": grade 2 (one level up, most skills match).
3. "Data Engineer; Python, SQL, pipelines": grade 1 (adjacent role, some shared skills).
4. "Front-end Developer; JavaScript, design systems": grade 0.

## 6. unsure and skip

Both are explicit choices. Both are recorded, and neither is a default.

- `unsure`: you read the item and cannot choose one value with reasonable confidence after applying the tie-breaks above. Unsure items are reported separately and left out of accuracy figures, with their count shown.
- `skip`: you did not judge it, because the text is unreadable, in another language, truncated, or you chose to move on. Skipped items are left out and counted. A skipped item may be offered again later in the session.
- Never use `unsure` to mean "no level stated" (that is seniority `unknown`) or "no role fits" (that is role family `other`).
- Do not change a label to match what you think the system will say. A correction is a deliberate edit and is kept in the audit trail.
