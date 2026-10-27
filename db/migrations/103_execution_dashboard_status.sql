-- Bounded original stored projections for the authenticated owner dashboard.
-- No journal replay, provider work, activation or raw private-book grants.
CREATE FUNCTION execution_dashboard_status() RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
 SELECT jsonb_build_object('version','execution_dashboard_status_v1','as_of',statement_timestamp(),
   'projection_only',true,'signing_authorized',false,'submission_authorized',false,
   'authority',jsonb_build_object('mode',c.execution_mode,'capital_lamports',c.authorized_capital::text,
      'revision',c.execution_revision,'wallet',c.execution_wallet,'release_id',c.execution_release_id,
      'event_hash',c.execution_head_hash,'engineering_hash',c.execution_engineering_hash,
      'approved_maximum_capital_lamports',c.execution_envelope->>'maximum_capital_lamports',
      'approved_policy',c.execution_envelope->'policy'),
   'wallet',CASE WHEN w.wallet IS NULL THEN NULL ELSE jsonb_build_object(
      'head_hash',w.head_hash,'sequence',w.sequence,'projection_present',we.id IS NOT NULL,
      'observed_at',we.state->'reconciled'->>'observed_at','history_complete',we.state->'history_complete',
      'reconciliation_required',we.state->'reconciliation_required','native_wallet_lamports',we.state->>'wallet_lamports',
      'network_fees_lamports',we.state->>'network_fees_lamports','realized_pnl_lamports',we.state->>'realized_pnl_lamports',
      'deposits_lamports',we.state->>'deposits_lamports','withdrawals_lamports',we.state->>'withdrawals_lamports',
      'pending_count',(SELECT count(*) FROM jsonb_object_keys(coalesce(we.state->'pending','{}'::jsonb))),
      'position_count',(SELECT count(*) FROM jsonb_each(coalesce(we.state->'positions','{}'::jsonb)) p WHERE p.value->>'units'<>'0'),
      'positions',coalesce((SELECT jsonb_agg(p) FROM (SELECT key AS mint,value->>'units' AS units,
         value->>'basis_lamports' AS basis_lamports,value->'basis_known' AS basis_known,
         value->>'release_id' AS release_id FROM jsonb_each(coalesce(we.state->'positions','{}'::jsonb))
         WHERE value->>'units'<>'0' ORDER BY key LIMIT 10) p),'[]'::jsonb)) END,
   'risk',CASE WHEN r.wallet IS NULL THEN NULL ELSE jsonb_build_object(
      'head_hash',r.head_hash,'sequence',r.sequence,'projection_present',re.id IS NOT NULL,
      'observed_at',re.state->'observation'->>'observed_at','last_event_at',re.at,
      'nav_lamports',re.state->>'nav_lamports','adjusted_peak_lamports',re.state->>'adjusted_peak_lamports',
      'drawdown_fraction',re.state->'drawdown_fraction','lifetime_maximum_drawdown_fraction',re.state->'lifetime_maximum_drawdown_fraction',
      'latched_reasons',re.state->'latched_reasons','reconciliation_required',re.state->'reconciliation_required',
      'consecutive_chain_failures',re.state->'consecutive_chain_failures','clearance_sequence',re.state->'clearance_sequence',
      'effective_policy',coalesce(re.state->'adopted_policy',r.manifest->'policy')) END,
   'daily',CASE WHEN d.job_id IS NULL THEN NULL ELSE jsonb_build_object('job_id',d.job_id,
      'ends_at',d.ends_at,'recorded_at',d.created_at,'recorded_eligible',d.assessment->'eligible',
      'assessment_hash',d.assessment_hash,'report_hash',d.report_hash) END,
   'monitor', (SELECT jsonb_build_object('state',state,'updated_at',updated_at,
      'funded_delivery_witnessed',details->'funded_monitoring_ready','checks_failed',details->'checks_failed')
      FROM public.service_status WHERE name='collection_monitor'),
   'nonterminal_intents',(SELECT count(*) FROM public.execution_intent i WHERE i.wallet=c.execution_wallet AND i.phase NOT IN ('finalized','cancelled')),
   'limitations',jsonb_build_array('Stored original projections, not current executable quotes or replayed financial acceptance.',
      'Activation and entry rederive original owner, release, daily, wallet, risk and monitoring gates.',
      'Page reads never clear stops, change capital, start services, sign or submit.'))
 FROM public.control c
 LEFT JOIN public.execution_wallet_book w ON w.wallet=c.execution_wallet
 LEFT JOIN public.execution_wallet_event we ON we.wallet=w.wallet AND we.sequence=w.sequence AND we.event_hash=w.head_hash
 LEFT JOIN public.execution_risk_book r ON r.wallet=c.execution_wallet
 LEFT JOIN public.execution_risk_event re ON re.wallet=r.wallet AND re.sequence=r.sequence AND re.event_hash=r.head_hash
 LEFT JOIN LATERAL(SELECT * FROM public.strategy_revalidation d WHERE d.release_id=c.execution_release_id ORDER BY d.ends_at DESC LIMIT 1) d ON true
 WHERE c.singleton
$$;
REVOKE ALL ON FUNCTION execution_dashboard_status() FROM PUBLIC;
