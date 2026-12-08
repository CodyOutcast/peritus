-- The collector's retry query should skip terminal receipts before visiting
-- market rows. Backoff and attempt reservation remain in the original query.
CREATE INDEX IF NOT EXISTS market_verification_retry_candidates
 ON market (verification_checked_at ASC NULLS FIRST, first_seen)
 INCLUDE (mint, migration_signature, verification_attempts)
 WHERE verification_state='unverified' AND migration_signature IS NOT NULL
   AND verification_artifact IS NULL AND verification_attempts<8;
