# Runbook: local Grafana monitoring (SPEC-005 FR-52, FR-53)

A local PostgreSQL and Grafana, both on 127.0.0.1, with one dashboard. The stack never connects to
a production database and the repository holds no production details (Decision 11). To watch a
database you operate, point the datasource variables in your own `.env.grafana` at it, and use the
read-only role from `readonly-role.sql`.

## Bring it up

```bash
cp deploy/grafana/.env.grafana.example deploy/grafana/.env.grafana   # then edit every placeholder
docker compose -f deploy/grafana/docker-compose.example.yml up -d postgres

# 1. Migrate and load data into the LOCAL database (HOST_PG_PORT defaults to 5433)
export ODYSSEAN_DATABASE_URL="postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@127.0.0.1:5433/odyssean"
uv run --extra postgres odyssean db migrate
uv run --extra postgres odyssean eval export-metrics   # LLM cost and judge kappa (aggregates only)

# 2. Create the read-only role (psql runs inside the container)
docker compose -f deploy/grafana/docker-compose.example.yml exec -T postgres \
  psql -U <POSTGRES_USER> -d odyssean -v ro_password='<GRAFANA_RO_PASSWORD>' \
  < deploy/grafana/readonly-role.sql

# 3. Start Grafana, then open http://127.0.0.1:3000 (login from .env.grafana)
docker compose -f deploy/grafana/docker-compose.example.yml up -d grafana
```

Run `odyssean db migrate` again after upgrading Odyssean (migration 0007 adds `ai_metric`).

## Panels

Run status, source status, the `other` role-family rate, the `unknown` seniority rate, the salary
parse rate and the dedup merge rate (per ISO week, over the jobs the week's latest snapshot run
saw, using their current enrichment), LLM cost per day and model, and judge agreement. The last
two read `ai_metric`: the eval store is local SQLite, so `odyssean eval export-metrics` copies
sums, counts and kappa values (never prompts, responses or posting text) into the database first.
Rerun it after new evals; it replaces its own rows.
