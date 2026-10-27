-- Separate, manually reviewed funded preparation. Collection install does not
-- run this file or create the peritus_signer/peritus_executor OS/SQL identities.
-- Run only after explicit authority, against the reviewed database as its owner.
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM peritus_signer;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM peritus_signer;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM peritus_signer;
REVOKE ALL PRIVILEGES ON SCHEMA public FROM peritus_signer;
DO $$ DECLARE item record; BEGIN
 FOR item IN SELECT table_schema,table_name,column_name FROM information_schema.column_privileges
   WHERE grantee='peritus_signer' AND table_schema='public' LOOP
  EXECUTE format('REVOKE ALL PRIVILEGES (%I) ON TABLE %I.%I FROM peritus_signer',item.column_name,item.table_schema,item.table_name);
 END LOOP;
END $$;
GRANT USAGE ON SCHEMA public TO peritus_signer;
GRANT SELECT ON control,service_status,execution_control_event,
 strategy_release,strategy_qualification,strategy_revalidation,research_run_job,research_job_result,
 execution_intent,execution_journal,execution_signing,execution_target,
 execution_risk_book,execution_risk_event,execution_wallet_book,execution_wallet_event,execution_wallet_receipt,execution_source_review,
 execution_acceptance,execution_semantics_review,execution_final_simulation,execution_simulation_attempt,
 execution_account_probe,execution_program_probe,execution_program_data,jupiter_request,jupiter_build_operation,
 snapshot_round,artifact,coverage_gap TO peritus_signer;
-- PostgreSQL row locks require UPDATE on at least one column. Permanent root
-- guards still reject direct changes; no authority column update is granted.
GRANT UPDATE(updated_at) ON control TO peritus_signer;
GRANT UPDATE(sequence,head_hash,phase) ON execution_intent TO peritus_signer;
GRANT UPDATE(sequence,head_hash) ON execution_risk_book TO peritus_signer;
GRANT UPDATE(sequence) ON execution_wallet_book TO peritus_signer;
GRANT INSERT ON execution_journal,execution_signing,execution_target,execution_risk_event TO peritus_signer;
GRANT EXECUTE ON FUNCTION collection_round_identity(uuid),execution_target_valid(public.execution_target),
 execution_signing_valid(public.execution_signing),execution_signed_wire_valid(jsonb) TO peritus_signer;
