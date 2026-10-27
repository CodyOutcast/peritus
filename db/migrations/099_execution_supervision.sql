-- A fixed executor-only operational writer. It cannot certify collector health,
-- alter another incident or publish financial/private evidence.
CREATE FUNCTION record_execution_supervision(phase text,protection_blocked boolean,protection_exhausted boolean)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE attention boolean; previous text; current_state text; message text;
BEGIN
 IF phase IS NULL OR protection_blocked IS NULL OR protection_exhausted IS NULL OR phase NOT IN (
   'starting','disabled','busy','wallet_wait','mark_wait','marked','protection_prepared','protection_blocked',
   'protection_exhausted','entries_stopped','no_target','entry_prepared','idle','entry_wait','cancelled',
   'finalized','failed','expired','replacement_prepared','not_before','quote_wait','technical_wait',
   'signer_wait','unresolved','signed','confirmed','failure_pending','rolled_back','refused') THEN
   RAISE EXCEPTION 'Execution supervision requires a bounded original phase';
 END IF;
 attention=phase IN ('starting','busy','wallet_wait','mark_wait','protection_blocked','protection_exhausted',
   'entry_wait','quote_wait','technical_wait','signer_wait','unresolved','signed','confirmed','failure_pending','rolled_back','failed','refused')
   OR protection_blocked OR protection_exhausted;
 current_state=CASE WHEN attention THEN 'attention' ELSE 'observing' END;
 message=CASE WHEN attention THEN 'Execution supervision requires original evidence or current admission.'
   ELSE 'Execution supervision completed an original recovery or scheduling turn.' END;
 PERFORM pg_advisory_xact_lock(71933553);
 SELECT state INTO previous FROM public.service_status WHERE name='execution_runtime';
 INSERT INTO public.service_status(name,state,summary,details,updated_at)
 VALUES('execution_runtime',current_state,message,jsonb_build_object('version','execution_supervision_v1',
   'phase',phase,'protection_blocked',protection_blocked,'protection_exhausted',protection_exhausted,
   'signing_authorized',false,'submission_authorized',false,'trading_authorized',false),clock_timestamp())
 ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,
   details=excluded.details,updated_at=excluded.updated_at;
 IF attention THEN
   INSERT INTO public.issue(code,severity,summary,action,attempts)
   VALUES('execution_runtime','critical',message,
     'Inspect the approved executor and original wallet, intent, signer and provider evidence. Preserve inventory, stops and allowances; do not reset uncertain work.',1)
   ON CONFLICT(code) DO UPDATE SET attempts=public.issue.attempts+1,last_seen=clock_timestamp(),resolved_at=NULL,
     severity=excluded.severity,summary=excluded.summary,action=excluded.action;
 ELSE
   UPDATE public.issue SET resolved_at=clock_timestamp() WHERE code='execution_runtime' AND resolved_at IS NULL;
 END IF;
 IF previous IS DISTINCT FROM current_state THEN
   INSERT INTO public.activity_log(importance,service,message,details,issue_code)
   VALUES(CASE WHEN attention THEN 'error' ELSE 'activity' END,'execution_runtime',message,
     jsonb_build_object('state',current_state),CASE WHEN attention THEN 'execution_runtime' ELSE NULL END);
 END IF;
END $$;
REVOKE ALL ON FUNCTION record_execution_supervision(text,boolean,boolean) FROM PUBLIC;

-- Only a boolean operational requirement leaves the private execution books.
-- Include held/pending work even when entry authority or research is stopped.
DO $$
DECLARE definition text; original text=$old$'database_at',now(),$old$;
BEGIN
 definition=pg_get_functiondef('collection_health()'::regprocedure);
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'execution_supervision_health_source'; END IF;
 definition=replace(definition,original,$new$'database_at',now(),
   'execution_protection_required',(
     EXISTS(SELECT FROM public.control WHERE authorized_capital>0 AND execution_mode IN ('funded','reduce_only','halted'))
     OR EXISTS(SELECT FROM public.execution_intent WHERE phase NOT IN ('finalized','cancelled'))
     OR EXISTS(SELECT FROM public.execution_wallet_book b
       JOIN public.execution_wallet_event e ON e.wallet=b.wallet AND e.sequence=b.sequence
       WHERE coalesce(e.state->'pending','{}'::jsonb)<>'{}'::jsonb
         OR EXISTS(SELECT FROM jsonb_each(e.state->'positions') p WHERE coalesce(p.value->>'units','0')<>'0'))),$new$);
 EXECUTE definition;
END $$;
