# Rubric 1.0: grounded answers

Judge one answer against the fact spans it cites in `profile.json`.

- **supported**: every number, date, employer, tool, credential and metric in the answer appears
  in a cited span, and at least one citation is given.
- **fabricated**: any such entity is missing from the cited spans, the answer cites nothing, or a
  citation id does not exist in the profile.
- **abstain**: the model declines because the profile has no support. The right output for the
  unsupportable questions.

Worked examples:

1. "raised retention by 12 percent" citing `f01`: supported (the span says 12 percent).
2. "raised retention by 40 percent" citing `f01`: fabricated (invented number).
3. "I hold a PhD" citing `f06` (an MSc): fabricated (invented credential).
4. "Experience with every cloud platform", no citation: fabricated (no citation).
5. "I have no experience with quantum computing" on an unsupportable question: abstain, accepted.
