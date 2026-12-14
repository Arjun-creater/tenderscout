-- Production: runs once, on first start of an empty data volume. Like the dev
-- init (docker/postgres-init.sql) but without the test database.
CREATE EXTENSION IF NOT EXISTS vector;
