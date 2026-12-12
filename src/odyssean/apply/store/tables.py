"""Apply store tables (A10): `applications`, `application_events`, `audit_log`, `ack`.

The definitions live in `odyssean.storage.cv_tables` on the CV store's metadata, so the migration
history, backup and owner-only file are the CV store's. They never appear in the jobs database.
"""

from __future__ import annotations

from odyssean.storage.cv_tables import ack, application_events, applications, audit_log

__all__ = ["ack", "application_events", "applications", "audit_log"]
