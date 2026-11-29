-- Two roles on purpose:
--   erp_owner : owns the schema, runs migrations. Table owners bypass RLS.
--   erp_app   : what the API connects as. No BYPASSRLS, so tenant policies always apply.
CREATE ROLE erp_owner LOGIN PASSWORD 'erp_owner';
CREATE ROLE erp_app LOGIN PASSWORD 'erp_app' NOSUPERUSER NOBYPASSRLS;

CREATE DATABASE erp OWNER erp_owner;
GRANT CONNECT ON DATABASE erp TO erp_app;

\connect erp
ALTER SCHEMA public OWNER TO erp_owner;
GRANT USAGE ON SCHEMA public TO erp_app;
