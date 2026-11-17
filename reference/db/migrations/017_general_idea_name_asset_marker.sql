-- Keep the complete prefix before a recorded asset marker, including (V1).
-- A timeframe or conflict suffix after the asset does not affect detection.
-- Use all recorded variants/conditions because the current variant can target
-- a different asset from the original name. Preserve unique strategy names.
DO $$
DECLARE r RECORD; proposed TEXT; base_name TEXT; attempt INTEGER;
BEGIN
  PERFORM pg_advisory_xact_lock(72461306123891::bigint);
  FOR r IN
    SELECT s.strategy_id,s.name,marker.offset
    FROM strategy s
    JOIN LATERAL (
      SELECT min(position('_'||upper(asset)||'_' IN upper(s.name)||'_')) AS offset
      FROM (
        SELECT btrim(v.intended_asset) AS asset FROM strategy_variant v WHERE v.strategy_id=s.strategy_id
        UNION
        SELECT btrim(c.asset) FROM strategy_condition c WHERE c.strategy_id=s.strategy_id
      ) assets
      WHERE NULLIF(asset,'') IS NOT NULL
        AND position('_'||upper(asset)||'_' IN upper(s.name)||'_')>1
    ) marker ON marker.offset IS NOT NULL
    WHERE lower(s.strategy_family)<>'portfolio_ea'
    ORDER BY s.created_at,s.strategy_id
  LOOP
    base_name=left(r.name,r.offset-1);
    proposed=base_name;
    attempt=0;
    WHILE EXISTS(SELECT 1 FROM strategy WHERE strategy_id<>r.strategy_id AND lower(btrim(name))=lower(btrim(proposed))) LOOP
      attempt=attempt+1;
      IF attempt>25 THEN RAISE EXCEPTION 'Could not resolve idea name for %',r.strategy_id; END IF;
      proposed=left(base_name,180)||'__'||upper(substr(md5(r.strategy_id||':'||attempt),1,8));
    END LOOP;
    UPDATE strategy SET name=proposed WHERE strategy_id=r.strategy_id;
  END LOOP;
END $$;
