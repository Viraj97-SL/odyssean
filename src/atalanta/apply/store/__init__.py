"""The apply store: application, event, audit and acknowledgement tables (SPEC-003 section 8.2).

It is a separate database from the jobs database used by the weekly snapshot (FR-24, SPEC-002
FR-38) and has its own forward-only Alembic environment.
"""
