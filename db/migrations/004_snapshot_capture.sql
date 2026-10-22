ALTER TABLE pool_tracking ALTER COLUMN admitted_at DROP NOT NULL;
ALTER TABLE pool_tracking ADD COLUMN checked_at timestamptz;
ALTER TABLE pool_tracking ADD COLUMN metadata jsonb NOT NULL DEFAULT '{}';
CREATE INDEX pool_tracking_active ON pool_tracking(pool) WHERE admitted_at IS NOT NULL AND removed_at IS NULL;

ALTER TABLE coverage_gap ADD COLUMN pool text;
ALTER TABLE coverage_gap ADD COLUMN evidence_artifact uuid REFERENCES artifact(id);
CREATE INDEX coverage_pool_unrecovered ON coverage_gap(pool) WHERE recovered_at IS NULL;

-- Latest-state projections are deliberately separate from immutable admission evidence.
CREATE TABLE snapshot_round (
    id uuid PRIMARY KEY REFERENCES artifact(id),
    decided_at timestamptz NOT NULL,
    policy_version text NOT NULL,
    due_at timestamptz NOT NULL UNIQUE,
    selected_pools text[] NOT NULL,
    candidate_count integer NOT NULL,
    refreshed_count integer NOT NULL
);
