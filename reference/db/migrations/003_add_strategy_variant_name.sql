ALTER TABLE strategy_variant
  ADD COLUMN IF NOT EXISTS variant_name TEXT NOT NULL DEFAULT '';

UPDATE strategy_variant
SET variant_name = CASE
  WHEN variant_id ~ '-V[0-9]+$' THEN regexp_replace(variant_id, '^.*-(V[0-9]+)$', '\1')
  ELSE variant_id
END
WHERE NULLIF(variant_name, '') IS NULL;
