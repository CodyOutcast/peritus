-- Keep exact finite engine score strings and rational normalization. Lamport
-- limits remain 20 digits; only dimensionless ratios receive the wider bound.
CREATE FUNCTION shadow_ratio_uint(value text) RETURNS numeric LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF value IS NULL OR value!~'^(0|[1-9][0-9]{0,359})$' THEN RAISE EXCEPTION 'shadow_unsigned_ratio'; END IF;
  RETURN value::numeric;
END $$;
DO $$
DECLARE definition text; relation regprocedure; subject text; component text;
BEGIN
  FOREACH relation IN ARRAY ARRAY['guard_shadow_event()'::regprocedure,'shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure] LOOP
    definition=pg_get_functiondef(relation);
    definition=replace(definition,$old$(\.[0-9]{1,18})?$old$,$new$(\.[0-9]{1,340})?$new$);
    IF relation='shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure THEN
      FOREACH subject IN ARRAY ARRAY['row','e'] LOOP
        FOREACH component IN ARRAY ARRAY['weight_numerator','weight_denominator'] LOOP
          definition=replace(definition,'shadow_uint('||subject||'->>'''||component||''')',
            'shadow_ratio_uint('||subject||'->>'''||component||''')');
        END LOOP;
      END LOOP;
    END IF;
    EXECUTE definition;
  END LOOP;
END $$;
REVOKE ALL ON FUNCTION shadow_ratio_uint(text) FROM PUBLIC;
