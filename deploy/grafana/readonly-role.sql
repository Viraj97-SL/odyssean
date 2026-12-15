-- Read-only role for the Grafana datasource (FR-52, T-67).
-- Run once as the database owner, after `odyssean` has migrated the database:
--   psql -v ro_password="$GRAFANA_RO_PASSWORD" -f readonly-role.sql
-- Pass -v ro_user=<name> to use another role name; it must match GRAFANA_RO_USER.
-- The role can SELECT the tables the panels read and nothing else: no posting text, no CV data,
-- no write path.
\if :{?ro_user}
\else
  \set ro_user grafana_ro
\endif

SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT', :'ro_user')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'ro_user') \gexec

SELECT format('ALTER ROLE %I PASSWORD %L', :'ro_user', :'ro_password') \gexec
SELECT format('ALTER ROLE %I SET default_transaction_read_only = on', :'ro_user') \gexec
SELECT format('ALTER ROLE %I SET statement_timeout = ''30s''', :'ro_user') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'ro_user') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'ro_user') \gexec

-- One grant per table the dashboard reads. Add a table here only when a panel needs it.
SELECT format('GRANT SELECT ON TABLE %s TO %I', t, :'ro_user')
FROM unnest(ARRAY[
  'run', 'run_source', 'source_status', 'snapshot', 'job_observation',
  'job_enrichment', 'dedup_merge', 'ai_metric'
]) AS t \gexec
