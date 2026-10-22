-- Run once/as needed as the local PostgreSQL administrator. No shared password.
SELECT 'CREATE ROLE peritus_owner NOLOGIN'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_owner') \gexec
SELECT 'CREATE ROLE peritus_lab LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_lab') \gexec
SELECT 'CREATE ROLE peritus_collector LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_collector') \gexec
SELECT 'CREATE ROLE peritus_check LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_check') \gexec
SELECT 'CREATE ROLE peritus_research LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_research') \gexec
SELECT 'CREATE ROLE peritus_agent LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_agent') \gexec
SELECT 'CREATE ROLE peritus_evaluator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_evaluator') \gexec
SELECT 'CREATE ROLE peritus_model LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_model') \gexec
SELECT 'CREATE DATABASE peritus OWNER peritus_owner'
WHERE NOT EXISTS(SELECT FROM pg_database WHERE datname='peritus') \gexec
REVOKE ALL ON DATABASE peritus FROM PUBLIC;
GRANT CONNECT ON DATABASE peritus TO peritus_lab,peritus_collector,peritus_check,peritus_research,peritus_agent,peritus_evaluator,peritus_model;
\connect peritus
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO peritus_lab,peritus_collector,peritus_check,peritus_research,peritus_agent,peritus_evaluator,peritus_model;
ALTER DATABASE peritus SET timezone TO 'UTC';
