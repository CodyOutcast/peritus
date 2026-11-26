-- Historical OOS is withheld by the program before development, rather than
-- requiring candidate selection before market time. The finalist stays frozen
-- across validation and must arm three full *future* quote-shadow days.
-- The original prospective guard still enforces this timing for legacy rows;
-- historical validation instead relies on its separately sealed program.
ALTER TABLE validation_commitment DROP CONSTRAINT finalist_commitment_check1;
CREATE FUNCTION research_program_commitment_valid(proposal jsonb,relation text) RETURNS boolean
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE b public.research_batch; p public.research_program; r public.research_run; v public.strategy_variant;
 c public.validation_commitment; selected public.research_batch_selection; gate jsonb=proposal->'numeric_gate'; metrics jsonb;
 a timestamptz=(proposal->>'begins_at')::timestamptz; z timestamptz=(proposal->>'ends_at')::timestamptz;
BEGIN
 SELECT * INTO STRICT b FROM public.research_batch WHERE id=(proposal->>'batch_id')::uuid;
 SELECT * INTO STRICT p FROM public.research_program WHERE id=b.program_id;
 SELECT * INTO STRICT r FROM public.research_run WHERE id=(proposal->>'source_run_id')::uuid;
 SELECT * INTO STRICT v FROM public.strategy_variant WHERE id=(proposal->>'variant_id')::uuid;
 SELECT * INTO STRICT selected FROM public.research_batch_selection WHERE batch_id=b.id AND period='development';
 metrics=CASE WHEN r.kind='portfolio_replay' THEN r.summary->'replay'
   ELSE r.summary->'study'->'cases'->'baseline'->'books'->coalesce(v.config->>'selection_role','candidate')->'summary' END;
 IF NOT coalesce(b.created_at>=p.created_at AND r.created_at>=p.created_at AND selected.created_at>=p.created_at
   AND selected.winner_variant_id=v.id AND selected.winner_run_id=r.id
   AND selected.decision->>'outcome'='selected'
   AND gate->>'outcome'='passed' AND gate->'numeric_pass'='true'::jsonb AND gate->>'stage'='development'
   AND gate->>'policy_hash'=b.policy_hash AND gate->>'config_hash'=v.config_hash
   AND gate->'sqn'=metrics->'trade_statistics'->'sqn' AND gate->'observed_trades'=metrics->'trade_statistics'->'n'
   AND gate->'observed_mints'=metrics->'trade_statistics'->'mints'
   AND r.summary->'data'->'native_sol_seven_day_gate'='true'::jsonb
   AND (r.summary->'data'->>'missing_rounds')::bigint=0
   AND (r.summary->'data'->>'unverified_remote_artifacts')::bigint=0
   AND r.summary->'data'->'evidence_windows'=jsonb_build_array(jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end))
   AND a=date_trunc('day',a),false) THEN RETURN false;END IF;
 IF relation='validation_commitment' THEN
   RETURN a=p.validation_begins_at AND z=p.validation_ends_at
     AND NOT EXISTS(SELECT FROM public.validation_commitment old JOIN public.research_batch peer ON peer.id=old.batch_id
       WHERE peer.program_id=p.id)
     AND NOT EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<z AND ends_at>a);
 END IF;
 SELECT * INTO STRICT c FROM public.validation_commitment WHERE batch_id=b.id;
 RETURN relation='finalist_commitment' AND c.variant_id=v.id AND c.source_run_id=r.id AND c.config_hash=v.config_hash
   AND a>=c.ends_at AND a>statement_timestamp() AND z=a+interval '3 days'
   AND NOT EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<z AND ends_at>a)
   AND EXISTS(SELECT FROM public.evaluation_release e WHERE e.batch_id=b.id AND e.stage='validation'
     AND e.variant_id=v.id AND e.config_hash=v.config_hash AND e.outcome='exploratory_only'
     AND e.summary->'numeric_gate'->>'outcome'='passed' AND e.summary->'numeric_gate'->>'policy_hash'=b.policy_hash
     AND e.summary->'numeric_gate'->>'config_hash'=v.config_hash AND e.summary->'coverage'->'complete'='true'::jsonb);
EXCEPTION WHEN no_data_found OR data_exception THEN RETURN false;
END $$;

DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('guard_finalist_commitment()'::regprocedure);
 old='  IF batch.calendar_version=''prospective_v2'' THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original candidate guard changed';END IF;
 EXECUTE replace(d,old,'  IF batch.program_id IS NOT NULL THEN
    IF NOT public.research_program_commitment_valid(to_jsonb(NEW),TG_TABLE_NAME) THEN
      RAISE EXCEPTION ''Historical OOS requires an original protected split, a pre-freeze winner and the unchanged validated finalist'';END IF;
    NEW.committed_at=clock_timestamp();RETURN NEW;
  END IF;
  IF batch.calendar_version=''prospective_v2'' THEN');
 d=pg_get_functiondef('research_evidence_windows(uuid,text)'::regprocedure);
 old='  IF period=''development'' THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original interval reader changed';END IF;
 EXECUTE replace(d,old,'  IF batch.program_id IS NOT NULL AND period=''calibration'' THEN
    IF NOT EXISTS(SELECT FROM public.evaluation_release e JOIN public.validation_commitment v ON v.batch_id=e.batch_id
      WHERE e.batch_id=batch.id AND e.stage=''validation'' AND e.variant_id=v.variant_id AND e.config_hash=v.config_hash
        AND e.outcome=''exploratory_only'' AND e.summary->''numeric_gate''->>''outcome''=''passed''
        AND e.summary->''coverage''->''complete''=''true''::jsonb) THEN
      RAISE EXCEPTION ''Direct shadow requires original passing withheld validation'';END IF;
    RETURN jsonb_build_array(jsonb_build_object(''begins_at'',batch.starts_at,''ends_at'',batch.development_end));
  END IF;
  IF period=''development'' THEN');
 d=pg_get_functiondef('guard_prospective_trial_phase()'::regprocedure);
 old='  IF batch.calendar_version=''fixed_v1'' OR';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original trial phase changed';END IF;
 EXECUTE replace(d,old,'  IF batch.program_id IS NOT NULL OR batch.calendar_version=''fixed_v1'' OR');
 d=pg_get_functiondef('guard_frozen_batch_selection()'::regprocedure);
 old=' IF TG_TABLE_NAME=''research_run'' THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original selected population guard changed';END IF;
 EXECUTE replace(d,old,' IF TG_TABLE_NAME IN (''strategy_trial'',''research_run_job'') AND
   EXISTS(SELECT FROM public.research_batch WHERE id=NEW.batch_id AND program_id IS NOT NULL) THEN RETURN NEW;END IF;
 IF TG_TABLE_NAME=''research_run'' THEN');
 d=pg_get_functiondef('guard_research_run_job()'::regprocedure);
 old='    evidence=CASE WHEN NEW.period=''revalidation'' THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original job scope guard changed';END IF;
 EXECUTE replace(d,old,'    IF batch.program_id IS NOT NULL AND NEW.period=''calibration'' THEN
      RAISE EXCEPTION ''Historical OOS candidate stays frozen; no post-validation optimization job'';END IF;
    evidence=CASE WHEN NEW.period=''revalidation'' THEN');
 d=pg_get_functiondef('guard_prospective_evaluation()'::regprocedure);
 old='NEW.spec->>''version'' IS DISTINCT FROM ''chronological_execution_v2''';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original evaluator version guard changed';END IF;
 d=replace(d,old,'NEW.spec->>''version'' IS DISTINCT FROM (CASE WHEN batch.program_id IS NULL THEN ''chronological_execution_v2'' ELSE ''chronological_execution_v3'' END)');
 d=replace(d,'  RETURN NEW;','  IF batch.program_id IS NOT NULL AND NOT EXISTS(SELECT FROM research_program p WHERE p.id=batch.program_id
      AND NEW.spec->>''validation_program_id''=p.id::text
      AND (NEW.spec->>''validation_sealed_at'')::timestamptz=p.created_at
      AND validation.begins_at=p.validation_begins_at AND validation.ends_at=p.validation_ends_at
      AND validation.committed_at>=p.created_at) THEN RAISE EXCEPTION ''Historical evaluation seal differs from its original program'';END IF;
  RETURN NEW;');
 EXECUTE d;
END $migration$;

-- Capacity no longer stops exploration after ten aggregate configurations.
-- Qualification still freezes its entire counted population in a bounded
-- manifest. Larger populations require an explicit future format review.
ALTER TABLE research_batch_selection DROP CONSTRAINT research_batch_selection_trials_check;
ALTER TABLE research_batch_selection ADD CONSTRAINT research_batch_selection_trials_check
 CHECK(jsonb_typeof(trials)='array' AND jsonb_array_length(trials) BETWEEN 1 AND 1000);
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('guard_research_batch_selection()'::regprocedure);
 old=' SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original batch selection guard changed';END IF;
 EXECUTE replace(d,old,old||'
 IF batch.program_id IS NULL AND jsonb_array_length(NEW.trials)>10 THEN RAISE EXCEPTION ''Legacy selection keeps its original ten-trial cap'';END IF;');
 d=pg_get_functiondef('guard_strategy_qualification()'::regprocedure);
 old='jsonb_array_length(actual_trials) NOT BETWEEN 1 AND 10';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original qualification population changed';END IF;
 d=replace(d,old,'jsonb_array_length(actual_trials) NOT BETWEEN 1 AND (CASE WHEN b.program_id IS NULL THEN 10 ELSE 1000 END)');
 old=' FOREACH stage IN ARRAY ARRAY[''development'',''calibration''] LOOP';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original qualification stage loader changed';END IF;
 d=replace(d,old,' IF b.program_id IS NOT NULL AND NOT EXISTS(SELECT FROM public.research_program program WHERE program.id=b.program_id
    AND NEW.evidence#>>''{program,id}''=program.id::text AND NEW.evidence#>>''{program,policy_hash}''=program.policy_hash
    AND (NEW.evidence#>>''{program,created_at}'')::timestamptz=program.created_at
    AND v.source_run_id=f.source_run_id AND v.variant_id=f.variant_id AND v.config_hash=f.config_hash
    AND v.begins_at=program.validation_begins_at AND v.ends_at=program.validation_ends_at
    AND NEW.evidence->>''calibration_mode''=''frozen_development_candidate_reused_without_oos_retuning'') THEN
      RAISE EXCEPTION ''Qualification requires its original sealed historical protocol and unchanged candidate'';END IF;
 FOREACH stage IN ARRAY ARRAY[''development'',''calibration''] LOOP');
 EXECUTE d;
 d=pg_get_functiondef('guard_qualification_batch_selection()'::regprocedure);
 old='WHERE batch_id=NEW.batch_id AND period=phase;';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original qualification selection binding changed';END IF;
 d=replace(d,old,'WHERE batch_id=NEW.batch_id AND period=CASE WHEN EXISTS(SELECT FROM research_batch WHERE id=NEW.batch_id AND program_id IS NOT NULL) THEN ''development'' ELSE phase END;');
 d=replace(d,'''period'',phase,','''period'',receipt.period,');
 EXECUTE d;
END $migration$;
REVOKE ALL ON FUNCTION research_program_commitment_valid(jsonb,text) FROM PUBLIC;
