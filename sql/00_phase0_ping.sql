-- Phase 0 platform spike: a toy UC function to prove the MCP path end to end.
-- Run in the Databricks SQL Editor. Drop it once Phase 0 passes.

CREATE OR REPLACE FUNCTION workspace.default.ping(name STRING COMMENT 'Who to greet')
RETURNS STRING
COMMENT 'Health check. Returns "pong <name>". Use only when asked to ping.'
RETURN concat('pong ', name);

-- Sanity check in SQL before trying MCP:
SELECT workspace.default.ping('Riya');

-- Cleanup after Phase 0:
-- DROP FUNCTION IF EXISTS workspace.default.ping;
