-- An armed future quote-shadow book is the combined final-period path. Do not
-- let a second native simulated holdout consume the same finalist first. Legacy
-- and unarmed simulated evaluations retain their immutable readers/semantics.
DO $$
DECLARE definition text; original text=$old$IF TG_OP<>'INSERT' THEN RETURN NEW; END IF;$old$;
BEGIN
  definition=pg_get_functiondef('guard_prospective_evaluation()'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_single_final_path_source'; END IF;
  definition=replace(definition,original,$new$IF TG_OP<>'INSERT' THEN RETURN NEW; END IF;
  IF NEW.finalist_id IS NOT NULL AND EXISTS(SELECT FROM shadow_session WHERE finalist_id=NEW.finalist_id) THEN
    RAISE EXCEPTION 'Armed finalist uses its original combined shadow publication, not a second simulated holdout';
  END IF;$new$);
  EXECUTE definition;
END $$;
