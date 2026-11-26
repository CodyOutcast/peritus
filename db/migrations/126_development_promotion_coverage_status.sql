-- Expose only the active program's development gap count through its existing
-- restricted status function. The dashboard receives no raw capture privilege
-- and no withheld OOS observations. This reports, never relaxes, promotion gates.
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('research_program_status()'::regprocedure);
 old='''validation_days_ready'',ready,';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original program readiness projection changed';END IF;
 EXECUTE replace(d,old,'''development_unrecovered_gap_count'',(SELECT count(*) FROM public.coverage_gap g
   WHERE g.recovered_at IS NULL AND g.started_at<p.development_ends_at
     AND coalesce(g.ended_at,clock_timestamp())>p.development_begins_at),
   '||old);
END $migration$;
