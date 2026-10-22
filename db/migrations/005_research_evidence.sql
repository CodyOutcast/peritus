CREATE TABLE research_run (
    id uuid PRIMARY KEY,
    identity_hash text NOT NULL UNIQUE CHECK(length(identity_hash)=64),
    kind text NOT NULL CHECK(kind='factor_screen'),
    state text NOT NULL CHECK(state IN ('running','completed','technical_failure')),
    outcome text CHECK(outcome IN ('insufficient_evidence','exploratory_only')),
    search_family text NOT NULL,
    config_hash text NOT NULL CHECK(length(config_hash)=64),
    source_hash text NOT NULL CHECK(length(source_hash)=64),
    dataset_hash text NOT NULL CHECK(length(dataset_hash)=64),
    relative_path text NOT NULL UNIQUE,
    config jsonb NOT NULL,
    summary jsonb NOT NULL DEFAULT '{}',
    error_type text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX research_run_created ON research_run(created_at DESC);
CREATE INDEX artifact_receipt_kind ON artifact(first_received,kind);

CREATE TABLE research_artifact (
    run_id uuid NOT NULL REFERENCES research_run(id),
    name text NOT NULL CHECK(name IN ('manifest.json','spec.json','source.tar.gz','rounds.jsonl.gz','acceptance.json','report.json','decisions.jsonl.gz')),
    relative_path text NOT NULL UNIQUE,
    sha256 text NOT NULL CHECK(length(sha256)=64),
    byte_size bigint NOT NULL CHECK(byte_size>=0),
    remote_key text,
    verified_remote_at timestamptz,
    upload_attempts integer NOT NULL DEFAULT 0,
    PRIMARY KEY(run_id,name)
);

