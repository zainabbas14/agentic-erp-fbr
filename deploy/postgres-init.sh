#!/bin/sh
# First start of the production database only. Same two roles as development
# (infra/postgres/init.sql), with real passwords from .env.
set -eu
psql -v ON_ERROR_STOP=1 -U postgres \
  -v owner_pw="$ERP_OWNER_PASSWORD" -v app_pw="$ERP_APP_PASSWORD" <<'SQL'
CREATE ROLE erp_owner LOGIN PASSWORD :'owner_pw';
CREATE ROLE erp_app LOGIN PASSWORD :'app_pw' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE erp OWNER erp_owner;
GRANT CONNECT ON DATABASE erp TO erp_app;
\connect erp
ALTER SCHEMA public OWNER TO erp_owner;
GRANT USAGE ON SCHEMA public TO erp_app;
SQL
