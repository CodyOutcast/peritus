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
REVOKE ALL ON FUNCTION native_round_identity_window_v1(timestamptz,timestamptz) FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION native_round_identity_window_v1(timestamptz,timestamptz) TO peritus_evaluator;
REVOKE ALL ON TABLE native_round_identity_projection,native_round_identity_mutation FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_collector,peritus_check,peritus_model,peritus_evaluator;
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
REVOKE ALL ON FUNCTION record_execution_supervision(text,boolean,boolean)
 FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON execution_source_review FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION guard_execution_source_review() FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION guard_execution_policy_adoption(),require_execution_policy_owner()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE SELECT(id,wallet,sequence,previous_hash,packet,canonical_packet,packet_hash,created_at),
 INSERT(id,wallet,sequence,previous_hash,packet,canonical_packet,packet_hash,created_at),
 UPDATE(id,wallet,sequence,previous_hash,packet,canonical_packet,packet_hash,created_at)
 ON execution_source_review FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL PRIVILEGES ON jupiter_build_operation,jupiter_request,execution_account_probe,
    execution_simulation_attempt,execution_final_simulation,execution_program_probe,execution_program_data,
    shadow_book,shadow_event,shadow_book_close,shadow_session,shadow_decision,shadow_publication,shadow_artifact,model_operation,model_schema_repair,research_tool_call,research_note,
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
REVOKE SELECT(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files,published_at),INSERT(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files,published_at),UPDATE(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files,published_at) ON shadow_publication FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(book_id,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,created_at),INSERT(book_id,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,created_at),UPDATE(book_id,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,created_at,private_pruned_at,stage_pruned_at) ON shadow_artifact FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(id,request_hash,policy_hash,state,result,result_hash,created_at,finished_at,retry_at,graph_task_id,graph_decision),INSERT(id,request_hash,policy_hash,state,result,result_hash,created_at,finished_at,retry_at),UPDATE(id,request_hash,policy_hash,state,result,result_hash,created_at,finished_at,retry_at) ON model_operation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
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
REVOKE ALL ON FUNCTION collection_daily_evidence(date) FROM PUBLIC,peritus_lab,peritus_agent,peritus_research,peritus_evaluator,peritus_collector,peritus_model;
GRANT EXECUTE ON FUNCTION collection_daily_evidence(date) TO peritus_check;
REVOKE ALL ON FUNCTION execution_dashboard_status() FROM PUBLIC,peritus_agent,peritus_research,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION execution_dashboard_status() TO peritus_lab;
REVOKE ALL ON FUNCTION execution_dashboard_history() FROM PUBLIC,peritus_agent,peritus_research,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION execution_dashboard_history() TO peritus_lab;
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
GRANT SELECT,INSERT ON shadow_publication,shadow_artifact TO peritus_evaluator;
GRANT SELECT ON shadow_artifact TO peritus_collector;
GRANT UPDATE(remote_key,verified_remote_at,upload_attempts) ON shadow_artifact TO peritus_collector;
-- Original supplied-export evidence remains evaluator-private; collector only transports.
REVOKE ALL PRIVILEGES ON historical_export,historical_artifact FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,begins_at,ends_at,report,files,published_at),INSERT(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,begins_at,ends_at,report,files,published_at),UPDATE(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,begins_at,ends_at,report,files,published_at) ON historical_export FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
REVOKE SELECT(export_hash,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,created_at),INSERT(export_hash,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,created_at),UPDATE(export_hash,name,sha256,byte_size,relative_path,stage_path,remote_key,verified_remote_at,upload_attempts,created_at,private_pruned_at,stage_pruned_at) ON historical_artifact FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;
GRANT SELECT,INSERT ON historical_export,historical_artifact TO peritus_evaluator;
GRANT SELECT ON historical_artifact TO peritus_collector;
GRANT UPDATE(remote_key,verified_remote_at,upload_attempts) ON historical_artifact TO peritus_collector;
GRANT UPDATE(private_pruned_at,stage_pruned_at) ON historical_artifact,shadow_artifact TO peritus_evaluator;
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
REVOKE ALL ON FUNCTION original_hypothesis_card(uuid)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION original_hypothesis_card(uuid) TO peritus_evaluator;
REVOKE ALL ON FUNCTION research_experiment_plan_valid(jsonb),guard_research_experiment_plan()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION research_experiment_admission_valid(jsonb),guard_grounded_experiment()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON research_round,research_round_trial
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION research_calculation_hash_v1(jsonb),research_round_scope_clear(timestamptz,timestamptz),
 guard_research_round(),guard_research_round_trial(),reserve_research_round_trial(uuid,uuid),bind_new_research_trial(),guard_research_round_compute(),research_round_status(),research_round_guards_intact()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT ON research_round,research_round_trial TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION reserve_research_round_trial(uuid,uuid),research_calculation_hash_v1(jsonb),research_round_scope_clear(timestamptz,timestamptz) TO peritus_evaluator;
REVOKE ALL ON FUNCTION research_reviewed_signal_lineage(text)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_reviewed_signal_lineage(text) TO peritus_evaluator;
-- Metadata-only preflight is also run by the isolated model broker. This
-- boolean exposes no trial/card/configuration rows or reservation authority.
GRANT EXECUTE ON FUNCTION research_round_guards_intact()
 TO peritus_evaluator,peritus_model,peritus_agent,peritus_research,peritus_lab,peritus_collector,peritus_check;
GRANT EXECUTE ON FUNCTION research_round_status() TO peritus_evaluator,peritus_agent,peritus_lab;
GRANT EXECUTE ON FUNCTION research_program_guards_intact()
 TO peritus_evaluator,peritus_model,peritus_agent,peritus_research,peritus_lab,peritus_collector,peritus_check;
GRANT EXECUTE ON FUNCTION research_program_batch_valid(uuid,timestamptz,timestamptz),
 research_program_commitment_valid(jsonb,text) TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_program_status() TO peritus_evaluator,peritus_agent,peritus_lab;
REVOKE ALL ON FUNCTION research_discovery_order(),research_discovery_status(text,text)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_discovery_order() TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_discovery_status(text,text) TO peritus_evaluator,peritus_agent,peritus_lab;
REVOKE ALL ON FUNCTION research_next_development_scope()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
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

-- Agent orchestration owns library task context only, never evaluator/model facts.
REVOKE ALL ON research_graph_task,checkpoints,checkpoint_blobs,checkpoint_writes,checkpoint_migrations
  FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT,INSERT ON research_graph_task TO peritus_agent;
GRANT UPDATE(owner_pid,state,result) ON research_graph_task TO peritus_agent;
GRANT SELECT,INSERT,UPDATE,DELETE ON checkpoints,checkpoint_blobs,checkpoint_writes TO peritus_agent;
GRANT SELECT ON checkpoint_migrations TO peritus_agent;
GRANT SELECT ON research_graph_task TO peritus_evaluator;
GRANT SELECT,DELETE ON checkpoints,checkpoint_blobs,checkpoint_writes TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_graph_health() TO peritus_agent,peritus_evaluator;
REVOKE ALL ON FUNCTION research_frozen_discovery_available_v1() FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_graph_admitted(text) TO peritus_agent,peritus_evaluator,peritus_model;
GRANT EXECUTE ON FUNCTION research_graph_job(text,uuid) TO peritus_agent;

REVOKE ALL ON research_web_operation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT,INSERT ON research_web_operation TO peritus_model;
GRANT UPDATE(state,attempts,retry_at,result,result_hash,response,response_hash,cached_from) ON research_web_operation TO peritus_model;
GRANT SELECT ON research_web_operation TO peritus_evaluator;
REVOKE ALL ON FUNCTION research_search_day(timestamptz),research_search_quota(),research_prepared_search(uuid,text),guard_research_search_attempt()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_search_quota() TO peritus_model,peritus_evaluator,peritus_lab;
GRANT EXECUTE ON FUNCTION research_prepared_search(uuid,text) TO peritus_model;

GRANT EXECUTE ON FUNCTION research_graph_revision() TO peritus_agent,peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_context_status(text,text,integer) TO peritus_agent;
REVOKE ALL ON FUNCTION research_hypothesis_pending(uuid)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_hypothesis_pending(uuid) TO peritus_evaluator;

REVOKE SELECT(graph_task_id,graph_decision),INSERT(graph_task_id,graph_decision),UPDATE(graph_task_id,graph_decision) ON model_operation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check;

-- Trusted qualification reads immutable original evidence. No model/agent or web writes.
REVOKE ALL ON shadow_execution_acceptance,strategy_qualification,strategy_release FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT,INSERT ON shadow_execution_acceptance,strategy_qualification,strategy_release TO peritus_evaluator;
REVOKE ALL ON FUNCTION shadow_original_quotes(uuid,bigint),shadow_technical_quotes_verified(uuid,bigint) FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION shadow_original_quotes(uuid,bigint),shadow_technical_quotes_verified(uuid,bigint) TO peritus_evaluator;

-- Only owner infrastructure approves source/runtime/program semantics. The
-- private evaluator can consume those original reviews and append computed
-- unsigned technical receipts; neither table grants keys, signing or capital.
REVOKE ALL ON execution_semantics_review,execution_acceptance FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT ON execution_semantics_review TO peritus_evaluator;
GRANT SELECT,INSERT ON execution_acceptance TO peritus_evaluator;

-- Disabled transaction journal is not available to any currently deployed role.
-- Future executor/signer grants require a separately reviewed funded boundary.
REVOKE ALL ON execution_intent,execution_journal FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;

-- Wallet lifetime risk is diagnostic and private while funded execution is disabled.
REVOKE ALL ON execution_risk_book,execution_risk_event FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;

-- Actual node receipts/basis are private diagnostic evidence, not a new service.
REVOKE ALL ON execution_wallet_book,execution_wallet_receipt,execution_wallet_event FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;


-- The dashboard can read aggregate readiness and deliberately enable/pause
-- research for an already owner-approved source. It cannot approve source,
-- write control directly, alter events or read protected financial evidence.
REVOKE ALL ON research_control_event FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION research_enable_blockers(text,text),research_operator_state(text,text),research_approve_source(uuid,text,text,bigint),research_set_enabled(uuid,text,text,text,bigint,text,text)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_operator_state(text,text),research_set_enabled(uuid,text,text,text,bigint,text,text) TO peritus_lab;
GRANT EXECUTE ON FUNCTION research_enable_blockers(text,text) TO peritus_agent,peritus_evaluator;

-- Only compact, already-published evidence and nonfinancial arming metadata.
-- The web identity cannot access the projection table or its source builders.
REVOKE ALL ON research_publication_summary FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION research_display_fields(jsonb,text[]),research_display_reasons(jsonb),research_display_metrics(jsonb),research_publication_value(text,uuid),guard_research_publication_summary(),publish_research_summary(),research_published_status(),research_published_document(text,uuid)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_published_status(),research_published_document(text,uuid) TO peritus_lab;

REVOKE ALL ON research_learning_digest FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION research_learning_value(uuid),guard_research_learning(),publish_research_learning(),research_learning_read(uuid[]),research_learning_recent()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT ON research_learning_digest TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_learning_read(uuid[]),research_learning_recent() TO peritus_lab,peritus_evaluator;
REVOKE ALL ON FUNCTION research_strategy_jobs(uuid[]) FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_strategy_jobs(uuid[]) TO peritus_lab,peritus_evaluator;

-- Original fixed-rule assessments remain evaluator-owned. Models and browser
-- cannot author eligibility, change recent periods or inject review metrics.
REVOKE ALL ON strategy_revalidation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT,INSERT ON strategy_revalidation TO peritus_evaluator;
REVOKE ALL ON FUNCTION guard_fixed_revalidation_job(),guard_revalidation_catalog(),guard_strategy_revalidation(),guard_revalidation_not_development()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION fixed_strategy_entry_status(uuid)
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION fixed_strategy_entry_status(uuid) TO peritus_evaluator;

REVOKE ALL ON research_batch_selection FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT,INSERT ON research_batch_selection TO peritus_evaluator;
REVOKE ALL ON FUNCTION guard_research_batch_selection(),guard_frozen_batch_selection(),guard_qualification_batch_selection()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;

-- Table-level revocation alone cannot remove obsolete column-level writes.
REVOKE INSERT(singleton,research_running,execution_mode,authorized_capital,updated_at,research_engineering_hash,research_revision),UPDATE(singleton,research_running,execution_mode,authorized_capital,updated_at,research_engineering_hash,research_revision) ON control FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
-- Preserve the established public status fields without exposing the exact
-- private execution envelope or giving any current role activation authority.
REVOKE ALL ON execution_control_event,control FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE SELECT(execution_revision,execution_wallet,execution_release_id,execution_envelope,execution_engineering_hash,execution_head_hash),INSERT(execution_revision,execution_wallet,execution_release_id,execution_envelope,execution_engineering_hash,execution_head_hash),UPDATE(execution_revision,execution_wallet,execution_release_id,execution_envelope,execution_engineering_hash,execution_head_hash) ON control FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT(singleton,research_running,execution_mode,authorized_capital,updated_at,research_engineering_hash,research_revision) ON control TO peritus_lab,peritus_check,peritus_evaluator;
REVOKE ALL ON FUNCTION guard_execution_control_root(),guard_execution_control_event() FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
-- Released-engine entry targets remain private until the independent executor/
-- signer role boundary is prepared. No existing identity gains funded access.
REVOKE ALL ON execution_target FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON execution_signing FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON execution_sender_attempt FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON execution_chain_observation FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION execution_chain_observation_valid(public.execution_chain_observation),guard_execution_chain_observation()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION execution_sender_attempt_valid(public.execution_sender_attempt),guard_execution_sender_attempt()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION require_sender_outcome_before_settlement()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION execution_signing_valid(public.execution_signing),guard_execution_signing(),require_original_execution_signing()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION execution_target_valid(public.execution_target),guard_execution_target()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
REVOKE ALL ON FUNCTION guard_jupiter_operation(),guard_jupiter_intent_binding()
 FROM peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
-- Quality-only development interval validation exposes no original/private data.
REVOKE ALL ON FUNCTION research_development_windows_valid(jsonb,timestamptz,timestamptz),
 research_good_day_dates_valid(jsonb,timestamptz,timestamptz),research_good_day_scope_valid(jsonb),
 guard_good_day_batch(),guard_good_day_qualification()
 FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT EXECUTE ON FUNCTION research_development_windows_valid(jsonb,timestamptz,timestamptz) TO peritus_evaluator;
REVOKE ALL ON FUNCTION research_good_day_guards_intact()
 FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
-- The existing public round guard is invoker-security, so grant its boolean
-- dependency to the same metadata readers; this supplies no admission authority.
GRANT EXECUTE ON FUNCTION research_good_day_guards_intact()
 TO peritus_evaluator,peritus_model,peritus_agent,peritus_research,peritus_lab,peritus_collector,peritus_check;
-- Reviewed coordinator owns source-bound split creation. Models and the graph
-- receive metadata only, without raw holdout access or sealing authority.
REVOKE ALL ON research_program FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT ON research_program TO peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_check;
GRANT INSERT ON research_program TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_program_day_valid(date,jsonb) TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_round_status() TO peritus_evaluator,peritus_agent,peritus_lab;
GRANT EXECUTE ON FUNCTION research_program_guards_intact() TO peritus_evaluator,peritus_model,peritus_agent,peritus_research,peritus_lab,peritus_collector,peritus_check;
GRANT EXECUTE ON FUNCTION research_program_batch_valid(uuid,timestamptz,timestamptz),research_program_commitment_valid(jsonb,text) TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_program_status() TO peritus_evaluator,peritus_agent,peritus_lab;
REVOKE ALL ON research_program_end FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT ON research_program_end TO peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_check;
GRANT INSERT ON research_program_end TO peritus_evaluator;

-- Versioned eligible-day plans retain original program rows and trials.
GRANT EXECUTE ON FUNCTION public.research_eligible_windows_valid(jsonb,timestamptz,timestamptz,integer) TO peritus_evaluator;
REVOKE ALL ON research_program_eligible_plan,research_program_oos_selection FROM PUBLIC,peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_collector,peritus_check,peritus_model;
GRANT SELECT ON research_program_eligible_plan,research_program_oos_selection TO peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_check;
GRANT INSERT ON research_program_oos_selection TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_effective_program(uuid),research_program_validation_windows(uuid),research_windows_dates(jsonb),research_dates_windows(jsonb)
 TO peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_check;
GRANT EXECUTE ON FUNCTION research_program_oos_available(uuid) TO peritus_evaluator;
GRANT SELECT ON research_oos_exclusions TO peritus_evaluator;
