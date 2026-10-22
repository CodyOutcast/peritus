CREATE TABLE control (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    research_running boolean NOT NULL DEFAULT false,
    execution_mode text NOT NULL DEFAULT 'disabled' CHECK(execution_mode = 'disabled'),
    authorized_capital numeric NOT NULL DEFAULT 0 CHECK(authorized_capital = 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO control(singleton) VALUES (true);

CREATE TABLE service_status (
    name text PRIMARY KEY,
    state text NOT NULL,
    summary text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    details jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE issue (
    code text PRIMARY KEY,
    severity text NOT NULL CHECK(severity IN ('info','warning','critical')),
    summary text NOT NULL,
    action text NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    first_seen timestamptz NOT NULL DEFAULT now(),
    last_seen timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz
);

CREATE TABLE market (
    mint text PRIMARY KEY CHECK(mint ~ '^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
    source text NOT NULL,
    first_seen timestamptz NOT NULL,
    last_seen timestamptz NOT NULL,
    migration_signature text,
    verified_graduation_at timestamptz,
    verified_slot bigint,
    pool text,
    verification_state text NOT NULL DEFAULT 'unverified'
        CHECK(verification_state IN ('unverified','verified','rejected')),
    CHECK(verification_state <> 'verified' OR
          (verified_graduation_at IS NOT NULL AND verified_slot IS NOT NULL AND pool IS NOT NULL))
);
CREATE INDEX market_last_seen ON market(last_seen DESC);

CREATE TABLE coverage_gap (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL,
    started_at timestamptz NOT NULL,
    ended_at timestamptz,
    reason text NOT NULL,
    recovered_at timestamptz,
    CHECK(ended_at IS NULL OR ended_at >= started_at)
);
CREATE INDEX coverage_unrecovered ON coverage_gap(source) WHERE recovered_at IS NULL;

CREATE TABLE artifact (
    id uuid PRIMARY KEY,
    kind text NOT NULL,
    relative_path text NOT NULL UNIQUE,
    sha256 text NOT NULL CHECK(length(sha256)=64),
    byte_size bigint NOT NULL CHECK(byte_size>=0),
    row_count bigint NOT NULL CHECK(row_count>=0),
    first_received timestamptz,
    last_received timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    remote_key text,
    verified_remote_at timestamptz,
    upload_attempts integer NOT NULL DEFAULT 0
);

CREATE TABLE dashboard_session (
    token_hash text PRIMARY KEY,
    password_fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX session_expiry ON dashboard_session(expires_at);

CREATE TABLE login_attempt (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_hash text NOT NULL,
    attempted_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX login_attempt_client ON login_attempt(client_hash, attempted_at);
