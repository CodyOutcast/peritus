-- Keep the original input, report and private-evaluation limits. The larger
-- decisions stream is allowed only for the sealed cost-aware development screen.
DO $migration$
DECLARE definition text; previous text;
BEGIN
 definition:=pg_get_functiondef('public.guard_research_job_evidence()'::regprocedure);
 previous:='CASE WHEN file_name=''rounds.jsonl.gz'' THEN 8589934592 ELSE 67108864 END';
 IF strpos(definition,previous)=0 THEN
   RAISE EXCEPTION 'Original research job artifact limit is unavailable';
 END IF;
 EXECUTE replace(definition,previous,
   'CASE WHEN file_name=''rounds.jsonl.gz'' THEN 8589934592
         WHEN TG_TABLE_NAME=''research_job_result'' AND file_name=''decisions.jsonl.gz''
           AND job.period=''development'' AND run.kind=''factor_screen''
           AND run.config->>''cost_model''=''independent_native_round_trips_v1'' THEN 134217728
         ELSE 67108864 END');
END $migration$;
