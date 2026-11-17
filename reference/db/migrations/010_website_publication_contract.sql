-- Operator-approved inputs for the immutable public website publisher.
-- Public GETs never read these operational tables; only the private builder does.

ALTER TABLE strategy
  ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS website_strategy_public_metadata (
  strategy_id TEXT PRIMARY KEY REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  public_slug TEXT NOT NULL UNIQUE
    CHECK (public_slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND char_length(public_slug) BETWEEN 3 AND 80),
  public_name TEXT NOT NULL
    CHECK (char_length(btrim(public_name)) BETWEEN 1 AND 120),
  public_summary TEXT NOT NULL
    CHECK (char_length(btrim(public_summary)) BETWEEN 20 AND 500),
  family_key TEXT NOT NULL CHECK (char_length(btrim(family_key)) BETWEEN 1 AND 80),
  family_label TEXT NOT NULL CHECK (char_length(btrim(family_label)) BETWEEN 1 AND 120),
  markets_json JSONB NOT NULL CHECK (jsonb_typeof(markets_json) = 'array'),
  horizon_key TEXT NOT NULL CHECK (char_length(btrim(horizon_key)) BETWEEN 1 AND 80),
  horizon_label TEXT NOT NULL CHECK (char_length(btrim(horizon_label)) BETWEEN 1 AND 120),
  archived BOOLEAN NOT NULL DEFAULT false,
  featured BOOLEAN NOT NULL DEFAULT false,
  display_order INTEGER NOT NULL DEFAULT 1000 CHECK (display_order BETWEEN 0 AND 100000),
  stage_as_of DATE NOT NULL,
  approved_at TIMESTAMPTZ NOT NULL,
  approved_by TEXT NOT NULL CHECK (char_length(btrim(approved_by)) BETWEEN 1 AND 120),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS website_strategy_evidence_selection (
  strategy_id TEXT PRIMARY KEY REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  source_run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE RESTRICT,
  evidence_json JSONB NOT NULL CHECK (jsonb_typeof(evidence_json) = 'object'),
  methodology_json JSONB NOT NULL CHECK (jsonb_typeof(methodology_json) = 'object'),
  monthly_return_methodology_id TEXT,
  approved_at TIMESTAMPTZ NOT NULL,
  approved_by TEXT NOT NULL CHECK (char_length(btrim(approved_by)) BETWEEN 1 AND 120),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS website_exceptional_strategy_suppression (
  strategy_id TEXT PRIMARY KEY REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  active BOOLEAN NOT NULL DEFAULT true,
  private_reason TEXT NOT NULL CHECK (char_length(btrim(private_reason)) BETWEEN 20 AND 1000),
  approved_at TIMESTAMPTZ NOT NULL,
  approved_by TEXT NOT NULL CHECK (char_length(btrim(approved_by)) BETWEEN 1 AND 120),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_strategy_website_eligibility
  ON strategy (current_status, strategy_family, deleted_at, strategy_id);

CREATE INDEX IF NOT EXISTS idx_website_strategy_metadata_order
  ON website_strategy_public_metadata (display_order, public_slug);

CREATE INDEX IF NOT EXISTS idx_website_suppression_active
  ON website_exceptional_strategy_suppression (active, strategy_id);
