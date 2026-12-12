"""The apply store: application, event, audit and acknowledgement tables (SPEC-003 section 8.2).

The tables live in the CV store (FR-24, SPEC-002 FR-38), never in the jobs database used by the
weekly snapshot, and migrate with the CV store's forward-only Alembic history.
"""
