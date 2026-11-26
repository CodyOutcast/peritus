-- Append-only retirement permits a new protected split without erasing trials.
-- Retired dates remain consumed for future OOS selection. Development may use
-- them only after the original validation has been published or abandoned.
CREATE TABLE research_program_end (
 program_id uuid PRIMARY KEY REFERENCES research_program(id),
 reason text NOT NULL CHECK(reason IN ('development_expired','validation_data_ineligible','validation_not_passed','shadow_handoff')),
 ended_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER research_program_end_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_program_end
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_program_end() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; report jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT * INTO STRICT p FROM public.research_program WHERE id=NEW.program_id;
 IF NOT (SELECT research_running FROM public.control WHERE singleton) THEN RAISE EXCEPTION 'Research retirement requires enablement';END IF;
 SELECT details INTO report FROM public.service_status WHERE name='collection_integrity';
 IF NOT coalesce(CASE NEW.reason
 WHEN 'development_expired' THEN p.development_begins_at<date_trunc('day',statement_timestamp())-interval '28 days'
   AND NOT EXISTS(SELECT FROM public.validation_commitment v JOIN public.research_batch b ON b.id=v.batch_id WHERE b.program_id=p.id)
 WHEN 'validation_data_ineligible' THEN statement_timestamp()>=p.validation_ends_at AND public.research_program_window_failed(p.id) AND NOT EXISTS(
   SELECT FROM public.evaluation_run e JOIN public.validation_commitment v ON v.id=e.validation_id JOIN public.research_batch b ON b.id=v.batch_id WHERE b.program_id=p.id)
 WHEN 'validation_not_passed' THEN EXISTS(SELECT FROM public.evaluation_release e JOIN public.research_batch b ON b.id=e.batch_id
   WHERE b.program_id=p.id AND e.stage='validation' AND (e.outcome<>'exploratory_only' OR e.summary#>>'{numeric_gate,outcome}' IS DISTINCT FROM 'passed'))
 WHEN 'shadow_handoff' THEN EXISTS(SELECT FROM public.shadow_session s JOIN public.finalist_commitment f ON f.id=s.finalist_id
   JOIN public.research_batch b ON b.id=f.batch_id WHERE b.program_id=p.id)
 ELSE false END,false) THEN RAISE EXCEPTION 'Program retirement needs original terminal evidence';END IF;
 NEW.ended_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_program_end_guard BEFORE INSERT ON research_program_end FOR EACH ROW EXECUTE FUNCTION guard_research_program_end();

DO $migration$
DECLARE d text; name text;
BEGIN
 FOREACH name IN ARRAY ARRAY['research_round_status()','research_program_status()'] LOOP
   d=pg_get_functiondef(name::regprocedure);
   IF position('FROM public.research_program ORDER BY' IN d)=0 THEN RAISE EXCEPTION 'Original active-program lookup changed';END IF;
   EXECUTE replace(d,'FROM public.research_program ORDER BY','FROM public.research_program current_program WHERE NOT EXISTS(SELECT FROM public.research_program_end x WHERE x.program_id=current_program.id) ORDER BY');
 END LOOP;
 d=pg_get_functiondef('guard_research_program()'::regprocedure);
 d=replace(d,'OR EXISTS(SELECT FROM public.research_program)','OR EXISTS(SELECT FROM public.research_program p WHERE NOT EXISTS(SELECT FROM public.research_program_end x WHERE x.program_id=p.id))');
 d=replace(d,'OR EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<NEW.validation_ends_at AND ends_at>NEW.validation_begins_at)',
   'OR EXISTS(SELECT FROM public.research_program p WHERE p.validation_begins_at<NEW.validation_ends_at AND p.validation_ends_at>NEW.validation_begins_at)
    OR EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<NEW.validation_ends_at AND ends_at>NEW.validation_begins_at)');
 EXECUTE d;
 d=pg_get_functiondef('research_enable_blockers(text,text)'::regprocedure);
 EXECUTE replace(d,'WHERE p.id::text IS DISTINCT FROM h#>>','WHERE NOT EXISTS(SELECT FROM public.research_program_end x WHERE x.program_id=p.id) AND p.id::text IS DISTINCT FROM h#>>');
 d=pg_get_functiondef('research_program_batch_valid(uuid,timestamptz,timestamptz)'::regprocedure);
 EXECUTE replace(d,'WHERE p.id=identity','WHERE p.id=identity AND NOT EXISTS(SELECT FROM public.research_program_end x WHERE x.program_id=p.id)');
 d=pg_get_functiondef('research_round_scope_clear(timestamptz,timestamptz)'::regprocedure);
 EXECUTE replace(d,'WHERE p.validation_begins_at<ends','WHERE NOT EXISTS(SELECT FROM public.research_program_end x WHERE x.program_id=p.id) AND p.validation_begins_at<ends');
 d=pg_get_functiondef('guard_research_disclosure()'::regprocedure);
 EXECUTE replace(d,'WHERE p.validation_begins_at<NEW.ends_at','WHERE NOT EXISTS(SELECT FROM public.research_program_end x WHERE x.program_id=p.id) AND p.validation_begins_at<NEW.ends_at');
 d=pg_get_functiondef('research_program_guards_intact()'::regprocedure);
 EXECUTE replace(d,'SELECT NOT EXISTS(',
   'SELECT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=''public.research_program_end''::regclass AND tgname=''research_program_end_guard'' AND tgenabled IN (''O'',''A''))
    AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=''public.research_program_end''::regclass AND tgname=''research_program_end_permanent'' AND tgenabled IN (''O'',''A'')) AND NOT EXISTS(');
END $migration$;
-- Expose retirement metadata to readers; no caller may change old evidence.
REVOKE ALL ON research_program_end FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_research_program_end() FROM PUBLIC;
