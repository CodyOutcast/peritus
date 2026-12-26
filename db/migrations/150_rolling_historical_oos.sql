-- An earlier program's estimated range is not evidence of a data read.
-- Closed historical tests may overlap. Keep development, live shadow,
-- legacy disclosures and outstanding commitments out of the test calendar.
CREATE VIEW research_oos_exclusions WITH (security_invoker=true) AS
 SELECT d.begins_at,d.ends_at FROM public.research_disclosure d
 WHERE NOT EXISTS(
   SELECT FROM public.validation_commitment v
   JOIN public.research_batch b ON b.id=v.batch_id
   JOIN public.research_program_end e ON e.program_id=b.program_id
   JOIN public.research_program_oos_selection s ON s.program_id=b.program_id
   WHERE v.id=d.validation_id AND d.kind IN ('released_evaluation','abandoned_validation'))
 UNION ALL
 SELECT c.begins_at,c.ends_at FROM public.validation_commitment c
 WHERE NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.validation_id=c.id)
 UNION ALL
 SELECT c.begins_at,c.ends_at FROM public.finalist_commitment c
 WHERE NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.commitment_id=c.id);
REVOKE ALL ON research_oos_exclusions FROM PUBLIC;
GRANT SELECT ON research_oos_exclusions TO peritus_evaluator;

-- Derive the split independently of the Python coordinator. The first 14
-- eligible dates can never be test dates because development must precede it.
CREATE OR REPLACE FUNCTION research_eligible_selection(report jsonb,clock timestamptz) RETURNS jsonb
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE days date[]; development date[]; prefix date; today date:=clock::date;
BEGIN
 SELECT array_agg(day ORDER BY day) INTO days FROM (
   SELECT today-n AS day FROM generate_series(1,28) n
   WHERE public.research_program_day_valid(today-n,report)) eligible;
 IF coalesce(cardinality(days),0)<14 THEN RETURN NULL;END IF;
 SELECT min(day) INTO prefix FROM (
   SELECT day FROM unnest(days[15:]) day
   WHERE NOT EXISTS(SELECT FROM public.research_oos_exclusions d
     WHERE d.begins_at<day+1 AND d.ends_at>day)
   ORDER BY day DESC LIMIT 7) recent;
 IF prefix IS NULL THEN
   prefix=today;
   WHILE EXISTS(SELECT FROM public.research_oos_exclusions d
       WHERE d.begins_at<prefix+1 AND d.ends_at>prefix) LOOP
     prefix=prefix+1;
   END LOOP;
 END IF;
 SELECT array_agg(day ORDER BY day) INTO development FROM (
   SELECT day FROM unnest(days) day WHERE day<prefix ORDER BY day DESC LIMIT 14) earlier;
 RETURN jsonb_build_object('development_windows',public.research_dates_windows(to_jsonb(development)),
   'validation_begins_at',prefix::timestamptz);
END $$;

-- Existing seals always win. Before sealing, keep the original development
-- boundary, skip bad days, and count only dates with the same capture policy.
CREATE OR REPLACE FUNCTION research_program_oos_available(identity uuid) RETURNS jsonb
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; report jsonb; selected jsonb; capture text;
BEGIN
 SELECT dates INTO selected FROM public.research_program_oos_selection WHERE program_id=identity;
 IF FOUND THEN RETURN selected;END IF;
 p=public.research_effective_program(identity);
 SELECT details INTO report FROM public.service_status WHERE name='collection_integrity';
 SELECT value->>'policy_version' INTO capture FROM jsonb_array_elements(report->'days') value
   WHERE value->>'date'=p.development_begins_at::date::text;
 SELECT coalesce(jsonb_agg(to_char(day,'YYYY-MM-DD') ORDER BY day),'[]'::jsonb) INTO selected FROM (
   SELECT day FROM generate_series(p.validation_begins_at,date_trunc('day',statement_timestamp())-interval '1 day',interval '1 day') day
   WHERE public.research_program_day_valid(day::date,report)
     AND EXISTS(SELECT FROM jsonb_array_elements(report->'days') d WHERE d->>'date'=day::date::text AND d->>'policy_version'=capture)
     AND NOT EXISTS(SELECT FROM public.research_oos_exclusions d WHERE d.begins_at<day+interval '1 day' AND d.ends_at>day)
   ORDER BY day LIMIT 7) ready;
 RETURN selected;
END $$;

DO $migration$
DECLARE d text; old text;
BEGIN
 -- Keep the upgrade path consistent without reopening any legacy program.
 d=pg_get_functiondef('public.guard_research_program_eligible_plan()'::regprocedure);
 old=$old$AND NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.begins_at<candidate+interval '1 day' AND d.ends_at>candidate)
  AND NOT EXISTS(SELECT FROM public.research_program prior_program WHERE prior_program.id<>p.id AND prior_program.validation_begins_at<candidate+interval '1 day' AND prior_program.validation_ends_at>candidate)$old$;
 IF strpos(d,old)=0 THEN RAISE EXCEPTION 'Unexpected eligible program conversion';END IF;
 EXECUTE replace(d,old,$new$AND NOT EXISTS(SELECT FROM public.research_oos_exclusions d
    WHERE d.begins_at<candidate+interval '1 day' AND d.ends_at>candidate)$new$);

 -- Only v2 historical validation uses rolling dates. Recheck the actual
 -- sealed intervals at freeze. Legacy tests and live shadow retain all checks.
 d=pg_get_functiondef('public.research_program_commitment_valid(jsonb,text)'::regprocedure);
 old=$old$AND NOT EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<z AND ends_at>a);
 END IF;$old$;
 IF strpos(d,old)=0 THEN RAISE EXCEPTION 'Unexpected historical commitment guard';END IF;
 EXECUTE replace(d,old,$new$AND CASE WHEN p.policy->>'version'='historical_oos_program_v2' THEN
       NOT EXISTS(SELECT FROM public.research_program_end WHERE program_id=p.id)
       AND NOT EXISTS(SELECT FROM jsonb_array_elements(public.research_program_validation_windows(p.id)) w
         JOIN public.research_oos_exclusions d ON d.begins_at<(w->>'ends_at')::timestamptz
           AND d.ends_at>(w->>'begins_at')::timestamptz)
     ELSE NOT EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<z AND ends_at>a) END;
 END IF;$new$);

 -- Only published historical validations count as earlier tests. Report
 -- date overlap, never returns, to distinguish reuse from fresh evidence.
 d=pg_get_functiondef('public.research_program_status()'::regprocedure);
 old=$old$'validation_dates_ready',ready,$old$;
 IF strpos(d,old)=0 THEN RAISE EXCEPTION 'Unexpected historical calendar status';END IF;
 EXECUTE replace(d,old,old||$new$
  'previously_tested_dates',(SELECT coalesce(jsonb_agg(day ORDER BY day),'[]'::jsonb)
    FROM jsonb_array_elements_text(ready) day WHERE EXISTS(
      SELECT FROM public.research_program_oos_selection s
      JOIN public.research_program_end closed ON closed.program_id=s.program_id
      JOIN public.research_batch b ON b.program_id=s.program_id
      JOIN public.evaluation_release r ON r.batch_id=b.id AND r.stage='validation'
      WHERE s.program_id<>p.id AND s.dates ? day)),$new$);
END $migration$;
