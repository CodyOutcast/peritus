-- One existing maintenance owner, verified disposable private copies only.
ALTER TABLE shadow_artifact ADD COLUMN private_pruned_at timestamptz;
ALTER TABLE shadow_artifact ADD COLUMN stage_pruned_at timestamptz;
ALTER TABLE historical_artifact ADD COLUMN private_pruned_at timestamptz;
ALTER TABLE historical_artifact ADD COLUMN stage_pruned_at timestamptz;
DO $$
DECLARE definition text; name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['guard_shadow_artifact','guard_historical_artifact'] LOOP
    definition=pg_get_functiondef((name||'()')::regprocedure);
    definition=replace(definition,$old$ARRAY['remote_key','verified_remote_at','upload_attempts']$old$,
      $new$ARRAY['remote_key','verified_remote_at','upload_attempts','private_pruned_at','stage_pruned_at']$new$);
    definition=replace(definition,$old$IF TG_OP='UPDATE' THEN$old$,$new$IF TG_OP='INSERT' AND
        (NEW.private_pruned_at IS NOT NULL OR NEW.stage_pruned_at IS NOT NULL) THEN
      RAISE EXCEPTION 'New private packet cannot claim cache eviction';
    END IF;
    IF TG_OP='UPDATE' THEN$new$);
    EXECUTE definition;
  END LOOP;
END $$;
