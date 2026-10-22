-- PostgreSQL regular-expression repetition bounds are smaller than the full
-- finite-float decimal scale. Bound length separately or split repetitions.
CREATE OR REPLACE FUNCTION shadow_ratio_uint(value text) RETURNS numeric LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF value IS NULL OR length(value)>360 OR value!~'^(0|[1-9][0-9]*)$' THEN RAISE EXCEPTION 'shadow_unsigned_ratio'; END IF;
  RETURN value::numeric;
END $$;
DO $$
DECLARE definition text; relation regprocedure;
BEGIN
  FOREACH relation IN ARRAY ARRAY['guard_shadow_event()'::regprocedure,'shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure] LOOP
    definition=pg_get_functiondef(relation);
    definition=replace(definition,$old$(\.[0-9]{1,340})?$old$,$new$(\.[0-9]{1,170}[0-9]{0,170})?$new$);
    EXECUTE definition;
  END LOOP;
END $$;
