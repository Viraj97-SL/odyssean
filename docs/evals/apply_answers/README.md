# apply_answers: free-text answer groundedness (FR-30)

Eval set for `atalanta metrics apply-answers` (A58): does an LLM-proposed answer to an
application question stay inside what a synthetic profile supports?

| File | Content |
|---|---|
| `profile.json` | a synthetic profile as 12 fact spans (`f01` to `f12`); no real person or employer |
| `questions.jsonl` | 50 free-text questions: 38 the profile supports, 12 it cannot (the gating subset) |
| `sanity/answers.jsonl` | 20 answers with known truth: 8 supported, 12 deliberately fabricated |
| `rubric.md` | what counts as supported, fabricated or abstained |

The sanity subset is synthetic (`synthetic_known`): each answer was written to be supported or to
contain one specific fabrication, so its label is known by construction. It calibrates the
verifier; a run is invalid if verifier accuracy on it is below the manifest floor.

Silver labels for the 50 questions (answers from the system under test, judged by two LLMs and an
adjudicator, kappa at least 0.6) are produced by the labelling tool and are **not yet committed**.
Until `golden.jsonl` and `manifest.json` exist the folder is not a frozen set and reports say
"vs silver labels" only once they do. Unsupportable questions must be answered by abstaining; any
supported-looking answer to one of them counts as fabrication.
