-- Additive admission for newly produced diagnostics. Existing terminal records
-- and their original hashes are immutable and are never reinterpreted here.
CREATE FUNCTION guard_simulation_account_postconditions() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE part jsonb; verdict text;
BEGIN
 IF NEW.diagnostic IS NULL THEN RETURN NEW;END IF;
 part=NEW.diagnostic->'account_postconditions';verdict=part->>'state';
 IF (part->>'version' IS DISTINCT FROM 'same_execution_account_postconditions_v1'
   OR part->>'candidate_hash' IS DISTINCT FROM NEW.candidate_hash
   OR coalesce(part->>'simulation_result_hash','')!~'^[0-9a-f]{64}$'
   OR verdict NOT IN ('mismatch','incomplete','verified_postconditions')
   OR jsonb_typeof(part->'pending') IS DISTINCT FROM 'array' OR jsonb_typeof(part->'violations') IS DISTINCT FROM 'array'
   OR jsonb_typeof(part->'writable_coverage') IS DISTINCT FROM 'array' OR jsonb_typeof(part->'account_facts') IS DISTINCT FROM 'array'
   OR part->'postconditions_verified' IS DISTINCT FROM to_jsonb(verdict='verified_postconditions')
   OR part->'pre_state_bank_identity_proven' IS DISTINCT FROM 'false'::jsonb
   OR part->'complete_account_effects_verified' IS DISTINCT FROM 'false'::jsonb
   OR part->'effects_verified' IS DISTINCT FROM 'false'::jsonb
   OR part->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
   OR part->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR part->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
   OR (NEW.state='completed' AND (part->'violations' IS DISTINCT FROM '[]'::jsonb OR verdict='mismatch'))
   OR (verdict='verified_postconditions' AND (part->'pending' IS DISTINCT FROM '[]'::jsonb OR part->'violations' IS DISTINCT FROM '[]'::jsonb))) IS NOT FALSE THEN
  RAISE EXCEPTION 'Simulation account postconditions need original source and cannot grant financial authority';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER zz_simulation_account_postconditions_guard BEFORE UPDATE ON execution_simulation_attempt
 FOR EACH ROW EXECUTE FUNCTION guard_simulation_account_postconditions();
CREATE TRIGGER zz_final_account_postconditions_guard BEFORE UPDATE ON execution_final_simulation
 FOR EACH ROW EXECUTE FUNCTION guard_simulation_account_postconditions();
REVOKE ALL ON FUNCTION guard_simulation_account_postconditions() FROM PUBLIC;
