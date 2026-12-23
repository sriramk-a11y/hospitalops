-- LangGraph saves the workflow's state here after every step, so a run can resume.
-- rw_graph owns this schema and nothing else: it cannot read the ops or kb data.
CREATE SCHEMA graph;

-- Local development password. A real deployment would set its own.
CREATE ROLE rw_graph LOGIN PASSWORD 'devpassword';
GRANT USAGE, CREATE ON SCHEMA graph TO rw_graph;
ALTER ROLE rw_graph SET search_path = graph;
ALTER ROLE rw_graph SET statement_timeout = '10s';
