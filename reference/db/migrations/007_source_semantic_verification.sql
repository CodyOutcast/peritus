ALTER TABLE strategy_variant
  ADD COLUMN IF NOT EXISTS source_verification_json JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE strategy_variant
  ADD COLUMN IF NOT EXISTS source_verified_sha256 TEXT NOT NULL DEFAULT '';

ALTER TABLE strategy_variant
  ADD COLUMN IF NOT EXISTS source_verified_at TIMESTAMPTZ;
