-- Runs once, on first start of an empty data volume.
-- The migration also does CREATE EXTENSION IF NOT EXISTS; doing it here as the
-- superuser means the app role never needs superuser rights.
CREATE EXTENSION IF NOT EXISTS vector;

-- Separate database for the integration tests, so `make test` never touches dev data.
CREATE DATABASE tenderscout_test;
\connect tenderscout_test
CREATE EXTENSION IF NOT EXISTS vector;
