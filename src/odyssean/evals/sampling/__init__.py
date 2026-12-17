"""Candidate selection for the labelling sets (SPEC-005 FR-1, FR-2).

This subpackage may use rule-based retrieval (`odyssean.match`) to pool CV-job pairs; it never
sees or produces a label, and the labelling code (service, page, CLI) never imports it.
"""
