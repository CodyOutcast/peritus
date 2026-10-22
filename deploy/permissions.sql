-- Idempotent least-privilege reset: remove obsolete broad grants on upgrade.
-- The trusted evaluator runs reviewed fixed data/export/retention operations.
-- Neither model/research nor web can query native financial projections.
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM peritus_model;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM peritus_model;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM peritus_model;
REVOKE ALL PRIVILEGES ON model_budget_wait FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE INSERT(numeric_gate),UPDATE(numeric_gate) ON validation_commitment FROM peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
REVOKE INSERT(numeric_gate),UPDATE(numeric_gate) ON finalist_commitment FROM peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
REVOKE ALL PRIVILEGES ON collection_audit FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE SELECT(id,round_id,auditor_hash,input_hash,checked_at,outcome,error_code,observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark),INSERT(id,round_id,auditor_hash,input_hash,checked_at,outcome,error_code,observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark),UPDATE(id,round_id,auditor_hash,input_hash,checked_at,outcome,error_code,observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark) ON collection_audit FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION collection_round_identity(uuid) FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION collection_round_identity(uuid) TO peritus_evaluator;
REVOKE ALL ON FUNCTION research_evidence_windows(uuid,text) FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_evidence_windows(uuid,text) TO peritus_evaluator;
GRANT SELECT,INSERT ON collection_audit TO peritus_evaluator;
GRANT USAGE,SELECT ON SEQUENCE collection_audit_id_seq TO peritus_evaluator;
REVOKE SELECT(operation_id,kind,observed_at,wait_until),INSERT(operation_id,kind,observed_at,wait_until),UPDATE(operation_id,kind,observed_at,wait_until) ON model_budget_wait FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
-- The new narrowly scoped identity also drops stale column privileges. Table
-- REVOKE alone cannot repair an accidentally broad earlier column grant.
DO $$ DECLARE item record; BEGIN
  FOR item IN SELECT c.table_schema,c.table_name,c.column_name FROM information_schema.column_privileges c
      WHERE c.grantee='peritus_model' AND c.table_schema='public' LOOP
    EXECUTE format('REVOKE ALL PRIVILEGES (%I) ON TABLE %I.%I FROM peritus_model',item.column_name,item.table_schema,item.table_name);
  END LOOP;
END $$;
-- Category-only collector/check wrappers never inherit old broad access to
-- private execution, model or research evidence. Explicit check model grants
-- are restored below; table and column privileges both need revocation.
REVOKE ALL PRIVILEGES ON jupiter_build_operation,jupiter_request,execution_account_probe,
    execution_simulation_attempt,execution_final_simulation,execution_program_probe,execution_program_data,
    shadow_book,shadow_event,shadow_book_close,shadow_session,shadow_decision,model_operation,model_schema_repair,research_tool_call,research_note,
    research_advancement_proposal,research_run_job,research_source_reference,research_job_assignment,research_job_result
    FROM peritus_collector,peritus_check;
REVOKE ALL PRIVILEGES ON research_job_archive FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(job_id,phase,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,stage_pruned_at,original_pruned_at,created_at),INSERT(job_id,phase,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,stage_pruned_at,original_pruned_at,created_at),UPDATE(job_id,phase,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,stage_pruned_at,original_pruned_at,created_at) ON research_job_archive FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
-- Table-level REVOKE does not remove earlier column-level grants.
REVOKE UPDATE(local_pruned_at) ON research_artifact FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE UPDATE(local_pruned_at,private_pruned_at) ON evaluation_artifact FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE UPDATE(state,error_code,packet,packet_hash,report,report_hash) ON execution_account_probe FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE UPDATE(state,error_code,diagnostic,diagnostic_hash) ON execution_simulation_attempt FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE UPDATE(state,error_code,diagnostic,diagnostic_hash) ON execution_final_simulation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE UPDATE(state,error_code,packet,packet_hash,report,report_hash) ON execution_program_probe FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator;
REVOKE SELECT(data_sha256,byte_size,data,first_observed_at),INSERT(data_sha256,byte_size,data,first_observed_at),UPDATE(data_sha256,byte_size,data,first_observed_at) ON execution_program_data FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,wallet,source_run_id,variant_id,book_hash,manifest),INSERT(id,wallet,source_run_id,variant_id,book_hash,manifest),UPDATE(id,wallet,source_run_id,variant_id,book_hash,manifest) ON shadow_book FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,book_id,sequence,previous_hash,command,command_hash,projection,projection_hash,event_hash,at,operation_id,created_at),INSERT(id,book_id,sequence,previous_hash,command,command_hash,projection,projection_hash,event_hash,at,operation_id,created_at),UPDATE(id,book_id,sequence,previous_hash,command,command_hash,projection,projection_hash,event_hash,at,operation_id,created_at) ON shadow_event FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(book_id,sequence,head_hash,projection_hash,reason,closed_at,projection),INSERT(book_id,sequence,head_hash,projection_hash,reason,closed_at,projection),UPDATE(book_id,sequence,head_hash,projection_hash,reason,closed_at,projection) ON shadow_book_close FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(book_id,finalist_id,armed_at),INSERT(book_id,finalist_id,armed_at),UPDATE(book_id,finalist_id,armed_at) ON shadow_session FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,book_id,decision_at,recorded_at,evidence_hash,evidence,target_event_id),INSERT(id,book_id,decision_at,recorded_at,evidence_hash,evidence,target_event_id),UPDATE(id,book_id,decision_at,recorded_at,evidence_hash,evidence,target_event_id) ON shadow_decision FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,request_hash,policy_hash,state,result,result_hash,created_at,finished_at,retry_at),INSERT(id,request_hash,policy_hash,state,result,result_hash,created_at,finished_at,retry_at),UPDATE(id,request_hash,policy_hash,state,result,result_hash,created_at,finished_at,retry_at) ON model_operation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(operation_id,source_request_id,source_response_sha256,contract_hash,prompt_hash,error_codes,request_id,created_at),INSERT(operation_id,source_request_id,source_response_sha256,contract_hash,prompt_hash,error_codes,request_id,created_at),UPDATE(operation_id,source_request_id,source_response_sha256,contract_hash,prompt_hash,error_codes,request_id,created_at) ON model_schema_repair FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,action,request,request_hash,result,result_hash,created_at),INSERT(id,action,request,request_hash,result,result_hash,created_at),UPDATE(id,action,request,request_hash,result,result_hash,created_at) ON research_tool_call FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,tool_call_id,idea_id,variant_id,run_id,kind,text,created_at),INSERT(id,tool_call_id,idea_id,variant_id,run_id,kind,text,created_at),UPDATE(id,tool_call_id,idea_id,variant_id,run_id,kind,text,created_at) ON research_note FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,tool_call_id,run_id,stage,rationale,report_sha256,scope,created_at),INSERT(id,tool_call_id,run_id,stage,rationale,report_sha256,scope,created_at),UPDATE(id,tool_call_id,run_id,stage,rationale,report_sha256,scope,created_at) ON research_advancement_proposal FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,variant_id,batch_id,period,config_hash,source_hash,source_path,begins_at,ends_at,ready_at,state,attempt,run_id,error_code,created_at,finished_at),INSERT(id,variant_id,batch_id,period,config_hash,source_hash,source_path,begins_at,ends_at,ready_at,state,attempt,run_id,error_code,created_at,finished_at),UPDATE(id,variant_id,batch_id,period,config_hash,source_hash,source_path,begins_at,ends_at,ready_at,state,attempt,run_id,error_code,created_at,finished_at) ON research_run_job FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,url,title,claim,excerpt,sha256,content,retrieved_at),INSERT(id,url,title,claim,excerpt,sha256,content,retrieved_at),UPDATE(id,url,title,claim,excerpt,sha256,content,retrieved_at) ON research_source_reference FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(job_id,catalog,catalog_hash,catalog_byte_size,dataset_hash,inputs,created_at),INSERT(job_id,catalog,catalog_hash,catalog_byte_size,dataset_hash,inputs,created_at),UPDATE(job_id,catalog,catalog_hash,catalog_byte_size,dataset_hash,inputs,created_at) ON research_job_assignment FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(job_id,run_id,report,report_hash,outputs,ordinal,created_at),INSERT(job_id,run_id,report,report_hash,outputs,ordinal,created_at),UPDATE(job_id,run_id,report,report_hash,outputs,ordinal,created_at) ON research_job_result FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;

GRANT SELECT ON control,service_status,issue TO peritus_lab;
GRANT SELECT ON llm_request TO peritus_lab;
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard_session,login_attempt TO peritus_lab;
GRANT USAGE,SELECT ON SEQUENCE login_attempt_id_seq TO peritus_lab;
GRANT SELECT,INSERT,UPDATE ON market,coverage_gap,artifact,service_status,issue TO peritus_collector;
GRANT USAGE,SELECT ON SEQUENCE coverage_gap_id_seq TO peritus_collector;
GRANT SELECT,INSERT,UPDATE ON pool_tracking,provider_cursor TO peritus_collector;
GRANT SELECT,INSERT,UPDATE ON snapshot_round TO peritus_collector;
GRANT EXECUTE ON FUNCTION capture_health_counts() TO peritus_lab;
REVOKE ALL ON FUNCTION collection_health() FROM PUBLIC,peritus_lab,peritus_agent,peritus_research,peritus_evaluator,peritus_collector,peritus_model;
GRANT EXECUTE ON FUNCTION collection_health() TO peritus_check;
GRANT SELECT ON market,artifact,service_status,issue,control TO peritus_check,peritus_evaluator;
GRANT SELECT,INSERT,UPDATE ON llm_request TO peritus_check,peritus_evaluator;
GRANT INSERT,UPDATE ON service_status,issue TO peritus_check,peritus_evaluator;
GRANT SELECT ON snapshot_round,coverage_gap,pool_tracking TO peritus_evaluator;
GRANT SELECT,INSERT,UPDATE ON research_run TO peritus_evaluator;
GRANT SELECT,INSERT ON research_artifact TO peritus_evaluator;
GRANT SELECT,INSERT ON research_run_reference TO peritus_evaluator;
GRANT SELECT ON research_run_reference TO peritus_lab;
GRANT SELECT ON research_run,research_artifact TO peritus_lab,peritus_collector;
GRANT UPDATE(remote_key,verified_remote_at,upload_attempts) ON research_artifact TO peritus_collector;
GRANT SELECT,INSERT ON alpha_idea,strategy_variant,research_batch,strategy_trial,strategy_review TO peritus_evaluator;
GRANT SELECT ON alpha_idea,strategy_variant,research_batch,strategy_trial,strategy_review TO peritus_lab;
GRANT SELECT,INSERT ON activity_log TO peritus_evaluator,peritus_collector,peritus_check;
GRANT SELECT ON activity_log TO peritus_lab;
GRANT USAGE,SELECT ON SEQUENCE activity_log_id_seq TO peritus_evaluator,peritus_collector,peritus_check;
GRANT DELETE ON activity_log TO peritus_evaluator;
GRANT UPDATE(local_pruned_at) ON research_artifact TO peritus_evaluator;
GRANT SELECT,INSERT ON finalist_commitment,research_disclosure TO peritus_evaluator;
GRANT SELECT ON finalist_commitment,research_disclosure TO peritus_lab,peritus_evaluator;
GRANT INSERT ON research_disclosure TO peritus_evaluator;
GRANT SELECT,INSERT ON validation_commitment,evaluation_run,evaluation_attempt,evaluation_release,evaluation_artifact TO peritus_evaluator;
GRANT UPDATE ON evaluation_run,evaluation_attempt TO peritus_evaluator;
GRANT SELECT ON evaluation_release,evaluation_artifact TO peritus_lab,peritus_collector;
GRANT SELECT ON validation_commitment TO peritus_lab;
GRANT UPDATE(remote_key,verified_remote_at,upload_attempts) ON evaluation_artifact TO peritus_collector;
GRANT UPDATE(local_pruned_at,private_pruned_at) ON evaluation_artifact TO peritus_evaluator;
-- Only fixed category wrappers can spend Jupiter quota. Capture/check roles do
-- not read candidate quote payloads or edit shared counters/policy/backoff.
GRANT EXECUTE ON FUNCTION reserve_jupiter_price(text),finish_jupiter_price(uuid,text,integer,text,double precision,boolean) TO peritus_collector;
GRANT EXECUTE ON FUNCTION reserve_jupiter_check(text),finish_jupiter_check(uuid,text,integer,text,double precision,boolean) TO peritus_check;
GRANT SELECT,INSERT ON jupiter_build_operation TO peritus_evaluator;
GRANT SELECT ON jupiter_request TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION reserve_jupiter_build(uuid,text),finish_jupiter_build(uuid,text,integer,text,boolean,double precision,boolean,jsonb,text) TO peritus_evaluator;
GRANT SELECT,INSERT ON execution_account_probe TO peritus_evaluator;
GRANT UPDATE(state,error_code,packet,packet_hash,report,report_hash) ON execution_account_probe TO peritus_evaluator;
GRANT SELECT,INSERT,UPDATE ON provider_cursor TO peritus_evaluator;
GRANT SELECT,INSERT ON execution_simulation_attempt TO peritus_evaluator;
GRANT UPDATE(state,error_code,diagnostic,diagnostic_hash) ON execution_simulation_attempt TO peritus_evaluator;
GRANT SELECT,INSERT ON execution_final_simulation TO peritus_evaluator;
GRANT UPDATE(state,error_code,diagnostic,diagnostic_hash) ON execution_final_simulation TO peritus_evaluator;
GRANT SELECT,INSERT ON execution_program_probe TO peritus_evaluator;
GRANT UPDATE(state,error_code,packet,packet_hash,report,report_hash) ON execution_program_probe TO peritus_evaluator;
GRANT SELECT,INSERT ON execution_program_data TO peritus_evaluator;
GRANT SELECT,INSERT ON shadow_book,shadow_event TO peritus_evaluator;
-- PostgreSQL row locks require UPDATE on a column. Actual UPDATE remains
-- forbidden by shadow_book_permanent, including id-only changes.
GRANT UPDATE(id) ON shadow_book TO peritus_evaluator;
GRANT SELECT,INSERT ON shadow_book_close TO peritus_evaluator;
GRANT SELECT,INSERT ON shadow_session,shadow_decision TO peritus_evaluator;
REVOKE ALL ON FUNCTION shadow_uint(text),shadow_v2_initial(jsonb),shadow_v2_value(jsonb,jsonb,timestamptz),
    shadow_v2_post(jsonb,jsonb),shadow_v2_quote(jsonb,jsonb,timestamptz,text),shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)
    FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION shadow_uint(text),shadow_v2_initial(jsonb),shadow_v2_value(jsonb,jsonb,timestamptz),
    shadow_v2_post(jsonb,jsonb),shadow_v2_quote(jsonb,jsonb,timestamptz,text),shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz) TO peritus_evaluator;
REVOKE ALL ON FUNCTION shadow_stamp(timestamptz) FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION shadow_stamp(timestamptz) TO peritus_evaluator;
REVOKE ALL ON FUNCTION shadow_ratio_uint(text) FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION shadow_ratio_uint(text) TO peritus_evaluator;
GRANT SELECT,INSERT ON model_operation TO peritus_evaluator,peritus_check;
GRANT UPDATE(state,result,result_hash) ON model_operation TO peritus_evaluator,peritus_check;
GRANT SELECT,INSERT ON model_schema_repair TO peritus_evaluator,peritus_check;
GRANT UPDATE(request_id) ON model_schema_repair TO peritus_evaluator,peritus_check;
GRANT SELECT,INSERT,UPDATE ON llm_request TO peritus_model;
GRANT SELECT,INSERT ON model_operation,model_schema_repair TO peritus_model;
GRANT UPDATE(state,result,result_hash) ON model_operation TO peritus_model;
GRANT UPDATE(request_id) ON model_schema_repair TO peritus_model;
GRANT SELECT,INSERT ON model_budget_wait TO peritus_model,peritus_evaluator,peritus_check;
GRANT SELECT,INSERT ON research_tool_call,research_note,research_advancement_proposal,research_run_job,research_source_reference TO peritus_evaluator;
GRANT UPDATE(state,attempt,run_id,error_code) ON research_run_job TO peritus_evaluator;
GRANT SELECT,INSERT ON research_job_assignment,research_job_result TO peritus_evaluator;
GRANT UPDATE(dataset_hash,inputs) ON research_job_assignment TO peritus_evaluator;
GRANT SELECT,INSERT ON research_job_archive TO peritus_evaluator;
GRANT UPDATE(stage_pruned_at,original_pruned_at) ON research_job_archive TO peritus_evaluator;
GRANT SELECT ON research_job_archive TO peritus_collector;
GRANT UPDATE(remote_key,verified_remote_at,upload_attempts) ON research_job_archive TO peritus_collector;
-- Future model identity: metadata only. No raw catalogs, artifact access,
-- registry writes, evidence publication, or abandonment authority.
GRANT SELECT ON alpha_idea,strategy_variant,research_batch,strategy_trial,strategy_review,
    research_run,research_run_reference,finalist_commitment,validation_commitment,research_disclosure,evaluation_release TO peritus_agent,peritus_research;
-- Neither service can change control or schema_migration, create tables, or own approvals.
