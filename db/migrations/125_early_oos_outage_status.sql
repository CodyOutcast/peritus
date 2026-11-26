-- A closed day's confirmed excessive loss is already terminal evidence. Do
-- not describe it as collecting, or keep the whole program until day seven.
-- Audit/archive delays and open/current-day gaps remain waits. Completed
-- evaluations and existing shadow reservations retain their original states.
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('research_program_status()'::regprocedure);
 old='WHEN v.id IS NOT NULL AND statement_timestamp()>=p.validation_ends_at AND ready=7 THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original program status changed';END IF;
 EXECUTE replace(d,old,'WHEN public.research_program_window_failed(p.id) THEN ''validation_data_ineligible''
   '||old);
 d=pg_get_functiondef('guard_research_program_end()'::regprocedure);
 old='WHEN ''validation_data_ineligible'' THEN statement_timestamp()>=p.validation_ends_at AND public.research_program_window_failed(p.id)';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original program retirement proof changed';END IF;
 EXECUTE replace(d,old,'WHEN ''validation_data_ineligible'' THEN public.research_program_window_failed(p.id)');
 -- An early retirement consumes its original future dates as well. Permit
 -- the next untouched block immediately after that sealed reservation, so
 -- development can continue. Still one active program; no arbitrary horizon.
 d=pg_get_functiondef('guard_research_program()'::regprocedure);
 old='NEW.validation_begins_at>date_trunc(''day'',clock_timestamp())+interval ''1 day''';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original program horizon changed';END IF;
 EXECUTE replace(d,old,'NEW.validation_begins_at>greatest(date_trunc(''day'',clock_timestamp())+interval ''1 day'',
   coalesce((SELECT max(p.validation_ends_at) FROM public.research_program p
     JOIN public.research_program_end x ON x.program_id=p.id),date_trunc(''day'',clock_timestamp())))');
END $migration$;
