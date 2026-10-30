-- Display-only suffixes of original projections. No replay, provider I/O or
-- financial/activation authority; no raw receipt or private-book grants.
CREATE INDEX execution_dashboard_recent_intents ON execution_intent(wallet,created_at DESC,id);
CREATE INDEX execution_dashboard_risk_points ON execution_risk_event(wallet,sequence DESC)
 WHERE command->>'kind' IN ('observe','valuation');
CREATE INDEX execution_dashboard_wallet_source ON execution_wallet_event(source_event_id)
 WHERE source_event_id IS NOT NULL;
CREATE INDEX execution_dashboard_receipt_events ON execution_wallet_event(wallet,(command->>'receipt_id'),sequence DESC)
 WHERE command ? 'receipt_id';

CREATE FUNCTION execution_dashboard_history() RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
 SELECT jsonb_build_object('version','execution_dashboard_history_v1',
   'scope','bounded_original_observations','wallet',c.execution_wallet,
   'signing_authorized',false,'submission_authorized',false,
   'active_release',(SELECT p.value FROM public.research_publication_summary p
     WHERE p.kind='release' AND p.id=c.execution_release_id),
   'point_limit',240,'trade_limit',25,
   'equity',coalesce((SELECT jsonb_agg(p ORDER BY p.sequence::bigint) FROM (
     SELECT e.sequence::text,e.at,e.event_hash,
       e.state->>'nav_lamports' AS nav_lamports,
       e.state->'observation'->>'observed_at' AS observed_at,
       e.state->'drawdown_fraction' AS drawdown_fraction,
       e.state->'reconciliation_required' AS reconciliation_required,
       e.state->'observation'->'complete' AS observation_complete
     FROM public.execution_risk_event e WHERE e.wallet=c.execution_wallet
       AND e.command->>'kind' IN ('observe','valuation')
     ORDER BY e.sequence DESC LIMIT 240) p),'[]'::jsonb),
   'trades',coalesce((SELECT jsonb_agg(t ORDER BY t.created_at DESC,t.id) FROM (
     SELECT i.id,i.created_at,i.phase,i.intent->>'side' AS side,i.intent->>'mint' AS mint,
       i.intent->>'release' AS release_id,i.intent->>'amount' AS requested_raw,
       w.at AS recorded_at,r.signature,r.slot::text,
       CASE WHEN w.id IS NULL THEN 'unavailable'
         WHEN w.result->'applied' IS DISTINCT FROM 'true'::jsonb THEN 'not_applied'
         WHEN last_effect.command->>'kind'='rollback' THEN 'reverted'
         WHEN r.receipt->'failed'='true'::jsonb THEN 'chain_failed'
         WHEN last_effect.command->>'kind'='finalize' THEN 'finalized'
         ELSE 'pending_finality' END AS accounting_status,
       CASE WHEN w.result->'applied'='true'::jsonb THEN
         CASE WHEN r.receipt->>'fee_payer'=c.execution_wallet THEN r.receipt->>'fee_lamports' ELSE '0' END END AS fee_lamports,
       CASE WHEN w.result->'applied'='true'::jsonb AND r.receipt->'failed'='false'::jsonb THEN
         (SELECT sum(CASE WHEN token->'after'->>'owner'=c.execution_wallet AND token->'after'->>'mint'=i.intent->>'mint' THEN (token->'after'->>'amount')::numeric ELSE 0 END
             -CASE WHEN token->'before'->>'owner'=c.execution_wallet AND token->'before'->>'mint'=i.intent->>'mint' THEN (token->'before'->>'amount')::numeric ELSE 0 END)::text
           FROM jsonb_array_elements(r.receipt->'tokens') token
           WHERE token->'after'->>'mint'=i.intent->>'mint' OR token->'before'->>'mint'=i.intent->>'mint') END AS token_delta_raw,
       CASE WHEN w.result->'applied'='true'::jsonb THEN
         (SELECT ((account->>'after')::numeric-(account->>'before')::numeric)::text
           FROM jsonb_array_elements(r.receipt->'accounts') account WHERE account->>'address'=c.execution_wallet LIMIT 1) END AS native_delta_lamports
     FROM (SELECT * FROM public.execution_intent WHERE wallet=c.execution_wallet
       ORDER BY created_at DESC,id LIMIT 25) i
     LEFT JOIN LATERAL(SELECT e.id,e.at,e.command,e.result FROM public.execution_journal j
       JOIN public.execution_wallet_event e ON e.source_event_id=j.id
       WHERE j.intent_id=i.id ORDER BY e.sequence DESC LIMIT 1) w ON true
     LEFT JOIN public.execution_wallet_receipt r ON r.id=(w.command->>'receipt_id')::uuid AND r.wallet=c.execution_wallet
     LEFT JOIN LATERAL(SELECT e.command FROM public.execution_wallet_event e
       WHERE e.wallet=c.execution_wallet AND e.command ? 'receipt_id'
         AND e.command->>'receipt_id'=w.command->>'receipt_id'
       ORDER BY e.sequence DESC LIMIT 1) last_effect ON true
   ) t),'[]'::jsonb))
 FROM public.control c WHERE c.singleton
$$;
REVOKE ALL ON FUNCTION execution_dashboard_history() FROM PUBLIC;
