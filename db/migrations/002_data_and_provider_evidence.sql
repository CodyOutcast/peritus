ALTER TABLE market ADD COLUMN creator text;
ALTER TABLE market ADD COLUMN quote_mint text;
ALTER TABLE market ADD COLUMN verified_available_at timestamptz;
ALTER TABLE market ADD COLUMN verification_attempts integer NOT NULL DEFAULT 0;
ALTER TABLE market ADD COLUMN verification_checked_at timestamptz;
ALTER TABLE market ADD COLUMN verification_error text;
ALTER TABLE market ADD COLUMN decoder_version text;

CREATE TABLE llm_request (
    id uuid PRIMARY KEY,
    task_id uuid NOT NULL,
    provider text NOT NULL CHECK(provider IN ('deepinfra','deepseek')),
    model text NOT NULL,
    profile text NOT NULL,
    request_hash text NOT NULL,
    state text NOT NULL CHECK(state IN ('reserved','completed','failed','unknown')),
    reserved_usd numeric NOT NULL CHECK(reserved_usd>=0),
    cost_usd numeric CHECK(cost_usd>=0),
    usage jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX llm_request_created ON llm_request(created_at);

CREATE TABLE pool_tracking (
    pool text PRIMARY KEY,
    mint text NOT NULL REFERENCES market(mint),
    admitted_at timestamptz NOT NULL,
    removed_at timestamptz,
    latest_slot bigint,
    latest_observed_at timestamptz,
    base_reserve numeric,
    quote_reserve numeric,
    virtual_quote_reserve numeric,
    policy_version text NOT NULL,
    admission_reason text NOT NULL
);

CREATE TABLE provider_cursor (
    source text PRIMARY KEY,
    cursor text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    details jsonb NOT NULL DEFAULT '{}'
);
