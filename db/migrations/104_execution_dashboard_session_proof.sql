-- Reuse the owner login token, never add a management token or persist plaintext.
-- The fixed key-free owner worker verifies possession without reading web secrets.
ALTER TABLE dashboard_session ADD COLUMN execution_token_hash text
 CHECK(execution_token_hash IS NULL OR execution_token_hash~'^[0-9a-f]{64}$');
CREATE UNIQUE INDEX dashboard_execution_token ON dashboard_session(execution_token_hash)
 WHERE execution_token_hash IS NOT NULL;
