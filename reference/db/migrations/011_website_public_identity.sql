-- Stable public URL identities for automatically projected website records.
-- Presentation fields continue to come from canonical strategy/portfolio data;
-- the existing website_strategy_public_metadata table is optional override data.

CREATE TABLE IF NOT EXISTS website_strategy_public_identity (
  strategy_id TEXT PRIMARY KEY REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  public_slug TEXT NOT NULL UNIQUE
    CHECK (public_slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND char_length(public_slug) BETWEEN 3 AND 80),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS website_product_public_identity (
  portfolio_strategy_id TEXT PRIMARY KEY REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  public_slug TEXT NOT NULL UNIQUE
    CHECK (public_slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND char_length(public_slug) BETWEEN 3 AND 80),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Preserve any previously approved strategy URL when an override already exists.
INSERT INTO website_strategy_public_identity (strategy_id, public_slug, created_at)
SELECT strategy_id, public_slug, COALESCE(approved_at, updated_at, now())
FROM website_strategy_public_metadata
ON CONFLICT (strategy_id) DO NOTHING;

CREATE INDEX IF NOT EXISTS idx_website_strategy_public_identity_slug
  ON website_strategy_public_identity (public_slug);

CREATE INDEX IF NOT EXISTS idx_website_product_public_identity_slug
  ON website_product_public_identity (public_slug);
