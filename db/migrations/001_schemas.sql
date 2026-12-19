-- ops: synthetic operational data. kb: policy documents and embeddings (Milestone 2).
-- app: our own records, such as applied migrations and, later, approved reports.
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE SCHEMA IF NOT EXISTS app;
CREATE EXTENSION IF NOT EXISTS vector;
