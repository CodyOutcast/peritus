ALTER TABLE market ADD COLUMN verification_artifact uuid REFERENCES artifact(id);
CREATE INDEX market_verification_queue ON market(verification_checked_at,first_seen)
    WHERE verification_state='unverified';
