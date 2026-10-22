-- Latest projections only. Original raw receipts and admission versions remain immutable.
ALTER TABLE pool_tracking ADD COLUMN follow_until timestamptz;
ALTER TABLE pool_tracking ADD COLUMN scouted_at timestamptz;
ALTER TABLE pool_tracking ADD COLUMN scout_slot bigint;
ALTER TABLE pool_tracking ADD COLUMN scout_quote_reserve numeric;
ALTER TABLE pool_tracking ADD COLUMN scout_error text;
ALTER TABLE pool_tracking ADD COLUMN activity_checked_at timestamptz;
ALTER TABLE pool_tracking ADD COLUMN activity jsonb NOT NULL DEFAULT '{}';
ALTER TABLE pool_tracking ADD COLUMN quiet_since timestamptz;
UPDATE pool_tracking SET follow_until=latest_observed_at+interval '90 minutes'
    WHERE admitted_at IS NOT NULL AND removed_at IS NULL;
CREATE INDEX pool_tracking_follow ON pool_tracking(follow_until) WHERE follow_until IS NOT NULL;
