-- (Vincent) is an internal author marker. Recover only names matching the
-- legacy asset-prefix generalization, with attribution in original variants.
-- Keep existing uniqueness suffixes and all source/evidence identities intact.
DO $$
DECLARE r RECORD; base_name TEXT; suffix TEXT; proposed TEXT; attempt INTEGER;
BEGIN
  PERFORM pg_advisory_xact_lock(72461306123891::bigint);
  FOR r IN
    SELECT s.strategy_id,s.name,original.strategy_name,original.asset_offset
    FROM strategy s
    JOIN LATERAL (
      SELECT v.strategy_name,
        position('_'||upper(btrim(v.intended_asset))||'_' IN upper(v.strategy_name)||'_') AS asset_offset
      FROM strategy_variant v
      WHERE v.strategy_id=s.strategy_id AND v.strategy_name ~* '\(Vincent\)'
        AND NULLIF(btrim(v.intended_asset),'') IS NOT NULL
        AND position('_'||upper(btrim(v.intended_asset))||'_' IN upper(v.strategy_name)||'_')>1
      ORDER BY (v.variant_id=s.current_variant_id) DESC,v.created_at,v.variant_id
      LIMIT 1
    ) original ON true
    WHERE lower(s.strategy_family)<>'portfolio_ea' AND s.name !~* '\(Vincent\)'
    ORDER BY s.created_at,s.strategy_id
  LOOP
    base_name=regexp_replace(left(r.strategy_name,r.asset_offset-1),'\(Vincent\)','','gi');
    IF left(r.name,length(base_name))<>base_name THEN CONTINUE; END IF;
    suffix=substr(r.name,length(base_name)+1);
    IF suffix<>'' AND suffix !~ '^__[A-Fa-f0-9]{8}$'
      AND suffix<>'_'||substr(md5(r.strategy_id),1,12) THEN CONTINUE; END IF;
    proposed=base_name||'(Vincent)'||suffix;
    attempt=0;
    WHILE EXISTS(SELECT 1 FROM strategy WHERE strategy_id<>r.strategy_id
      AND lower(btrim(name))=lower(btrim(proposed))) LOOP
      attempt=attempt+1;
      IF attempt>25 THEN RAISE EXCEPTION 'Could not restore author marker for %',r.strategy_id; END IF;
      proposed=left(base_name,171)||'(Vincent)__'||upper(substr(md5(r.strategy_id||':'||attempt),1,8));
    END LOOP;
    UPDATE strategy SET name=proposed,updated_at=now() WHERE strategy_id=r.strategy_id;
    INSERT INTO workflow_event(event_id,strategy_id,state,status,payload_json)
      VALUES('author-marker:'||r.strategy_id,r.strategy_id,'strategy.author_marker_restored','completed',
        jsonb_build_object('previous_name',r.name,'name',proposed,'author_marker','(Vincent)',
          'provenance','strategy_variant.strategy_name'))
      ON CONFLICT(event_id) DO NOTHING;
  END LOOP;
END $$;
