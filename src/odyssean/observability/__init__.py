"""Run observability (SPEC-004, ADR-0011): events, optional tracing, healthcheck pings, alerts.

Everything here is best-effort: a failure to record an event, send a ping, export a span or send
an alert is logged and never fails the run.
"""
