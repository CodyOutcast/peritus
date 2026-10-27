-- Separately reviewed future executor identity. No role creation or service
-- activation; collection install must not run this recipe. This bounded grant
-- set supports original intent/quote/technical work, Sender and chain/wallet
-- recovery and native target/entry/mark/protection scheduling. The fixed
-- operational reporter cannot overwrite collection health or other incidents.
-- It grants no owner controls or key/signature creation.
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM peritus_executor;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM peritus_executor;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM peritus_executor;
REVOKE ALL PRIVILEGES ON SCHEMA public FROM peritus_executor;
DO $$ DECLARE item record; BEGIN
 FOR item IN SELECT table_schema,table_name,column_name FROM information_schema.column_privileges
   WHERE grantee='peritus_executor' AND table_schema='public' LOOP
  EXECUTE format('REVOKE ALL PRIVILEGES (%I) ON TABLE %I.%I FROM peritus_executor',item.column_name,item.table_schema,item.table_name);
 END LOOP;
END $$;
GRANT USAGE ON SCHEMA public TO peritus_executor;
GRANT SELECT ON control,service_status,execution_control_event,strategy_release,strategy_qualification,
 strategy_revalidation,research_run_job,research_job_result,execution_intent,execution_journal,
 execution_signing,execution_target,execution_risk_book,execution_risk_event,execution_wallet_book,
 execution_wallet_event,execution_wallet_receipt,execution_acceptance,execution_semantics_review,
 execution_final_simulation,execution_simulation_attempt,execution_account_probe,execution_program_probe,
 execution_program_data,jupiter_request,jupiter_build_operation,snapshot_round,artifact,coverage_gap,
 execution_sender_attempt,execution_chain_observation,execution_source_review,provider_cursor TO peritus_executor;
GRANT UPDATE(updated_at) ON control TO peritus_executor;
GRANT UPDATE(sequence,head_hash,phase) ON execution_intent TO peritus_executor;
GRANT UPDATE(sequence,head_hash) ON execution_risk_book TO peritus_executor;
GRANT UPDATE(sequence,head_hash) ON execution_wallet_book TO peritus_executor;
GRANT INSERT ON execution_wallet_receipt,execution_wallet_event,execution_chain_observation TO peritus_executor;
GRANT INSERT ON execution_intent,execution_target,jupiter_build_operation TO peritus_executor;
GRANT INSERT ON execution_account_probe,execution_program_probe,execution_program_data,
 execution_simulation_attempt,execution_final_simulation,execution_acceptance TO peritus_executor;
-- The original probe trigger locks its source request. This column privilege
-- permits that row lock; the permanent request guard forbids identity updates.
GRANT UPDATE(id) ON jupiter_request TO peritus_executor;
GRANT UPDATE(state,error_code,packet,packet_hash,report,report_hash) ON execution_account_probe,execution_program_probe TO peritus_executor;
GRANT UPDATE(state,error_code,diagnostic,diagnostic_hash) ON execution_simulation_attempt,execution_final_simulation TO peritus_executor;
GRANT INSERT ON execution_journal,execution_risk_event,execution_sender_attempt,provider_cursor TO peritus_executor;
GRANT UPDATE(state,result_event_id,http_status,response_hash,error_code,retry_after_seconds) ON execution_sender_attempt TO peritus_executor;
GRANT UPDATE(details,updated_at) ON provider_cursor TO peritus_executor;
GRANT EXECUTE ON FUNCTION collection_round_identity(uuid),execution_target_valid(public.execution_target),
 execution_signing_valid(public.execution_signing),execution_signed_wire_valid(jsonb),
 execution_sender_attempt_valid(public.execution_sender_attempt),execution_chain_observation_valid(public.execution_chain_observation) TO peritus_executor;
GRANT EXECUTE ON FUNCTION reserve_jupiter_build(uuid,text),
 finish_jupiter_build(uuid,text,integer,text,boolean,double precision,boolean,jsonb,text) TO peritus_executor;
GRANT EXECUTE ON FUNCTION record_execution_supervision(text,boolean,boolean) TO peritus_executor;
