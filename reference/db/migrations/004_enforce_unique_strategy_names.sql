-- Enforce unique strategy display names.
-- Existing duplicate names are resolved deterministically before the unique
-- normalized-name index is created.

UPDATE strategy
SET name = strategy_id
WHERE NULLIF(btrim(name), '') IS NULL;

UPDATE strategy
SET name = btrim(name)
WHERE name IS DISTINCT FROM btrim(name);

DO $$
DECLARE
  duplicate_count integer := 0;
  pass integer := 0;
BEGIN
  LOOP
    WITH ranked AS (
      SELECT
        strategy_id,
        name,
        row_number() OVER (
          PARTITION BY lower(btrim(name))
          ORDER BY created_at NULLS FIRST, strategy_id
        ) AS duplicate_rank
      FROM strategy
    )
    SELECT count(*) INTO duplicate_count
    FROM ranked
    WHERE duplicate_rank > 1;

    EXIT WHEN duplicate_count = 0;

    pass := pass + 1;
    IF pass > 10 THEN
      RAISE EXCEPTION 'Could not resolve duplicate strategy names after % passes', pass - 1;
    END IF;

    WITH ranked AS (
      SELECT
        strategy_id,
        name,
        row_number() OVER (
          PARTITION BY lower(btrim(name))
          ORDER BY created_at NULLS FIRST, strategy_id
        ) AS duplicate_rank
      FROM strategy
    )
    UPDATE strategy AS s
    SET name = concat(left(r.name, 180), '__', upper(substr(md5(concat(s.strategy_id, ':', pass::text)), 1, 8))),
        updated_at = now()
    FROM ranked AS r
    WHERE s.strategy_id = r.strategy_id
      AND r.duplicate_rank > 1;
  END LOOP;
END
$$;

UPDATE strategy_variant AS sv
SET strategy_name = s.name
FROM strategy AS s
WHERE sv.variant_id = s.current_variant_id
  AND sv.strategy_name IS DISTINCT FROM s.name;

UPDATE strategy_variant AS sv
SET strategy_name = s.name
FROM strategy AS s
WHERE sv.strategy_id = s.strategy_id
  AND NULLIF(btrim(sv.strategy_name), '') IS NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'strategy_name_not_blank'
      AND conrelid = 'strategy'::regclass
  ) THEN
    ALTER TABLE strategy
      ADD CONSTRAINT strategy_name_not_blank CHECK (btrim(name) <> '');
  END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_name_normalized
  ON strategy ((lower(btrim(name))));
