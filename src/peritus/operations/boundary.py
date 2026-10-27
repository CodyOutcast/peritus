"""Read-only preflight of the deployed native capture permission boundary.

This is a necessary gate for future sealed work, never a certification that an
evaluator, source release or accepted dataset exists. It reads metadata only.
"""
import grp
import os
from pathlib import Path
import pwd
import stat

import psycopg
from psycopg.rows import dict_row

RESTRICTED=('peritus_agent','peritus_research','peritus_lab')
NATIVE_TABLES=('market','artifact','snapshot_round','pool_tracking','provider_cursor','coverage_gap',
    'jupiter_build_operation','jupiter_request','execution_account_probe','execution_simulation_attempt','execution_final_simulation','execution_program_probe','execution_program_data','shadow_book','shadow_event','shadow_book_close','shadow_session','shadow_decision','model_operation','model_schema_repair',
                'research_tool_call','research_note','research_advancement_proposal','research_run_job','research_source_reference','research_round','research_round_trial','execution_target','execution_signing','execution_sender_attempt','execution_chain_observation','execution_source_review',
    'research_job_assignment','research_job_result','research_job_archive','shadow_publication','shadow_artifact','historical_export','historical_artifact','research_web_operation','execution_semantics_review','execution_acceptance','execution_control_event','shadow_execution_acceptance','strategy_qualification','strategy_release','strategy_revalidation','research_batch_selection','execution_intent','execution_journal','execution_risk_book','execution_risk_event','execution_wallet_book','execution_wallet_receipt','execution_wallet_event','research_control_event','research_publication_summary','model_budget_wait','collection_audit')
PRIVILEGED_ROLES=('peritus_owner','peritus_evaluator','peritus_collector','peritus_check','peritus_signer','peritus_executor',
    'pg_read_all_data','pg_write_all_data','pg_read_server_files','pg_write_server_files','pg_execute_server_program')
MODEL_TABLES=('llm_request','model_operation','model_schema_repair','model_budget_wait','research_web_operation')
ROUND_GUARDS_QUERY="""SELECT research_round_guards_intact()
 AND to_regprocedure('public.research_reviewed_signal_lineage(text)') IS NOT NULL
 AND to_regprocedure('public.research_discovery_order()') IS NOT NULL
 AND to_regprocedure('public.research_discovery_status(text,text)') IS NOT NULL AS intact"""


def discovery_privileges(conn,role,*,status_allowed=False):
    row=conn.execute('''SELECT has_function_privilege(%s,'research_discovery_status(text,text)','EXECUTE') AS status,
        has_function_privilege(%s,'research_discovery_order()','EXECUTE') AS ordering''',(role,role)).fetchone()
    return {'passed':row['status']==status_allowed and not row['ordering'],'bounded_status_callable':row['status'],
        'private_ordering_callable':row['ordering']}


def control_privileges(conn,role,*,dashboard=False):
    row=conn.execute("""SELECT
        has_function_privilege(%s,'research_approve_source(uuid,text,text,bigint)','EXECUTE') AS source_approval,
        has_function_privilege(%s,'research_set_enabled(uuid,text,text,text,bigint,text,text)','EXECUTE') AS toggle,
        has_function_privilege(%s,'research_operator_state(text,text)','EXECUTE') AS status,
        has_function_privilege(%s,'research_published_status()','EXECUTE') AS published_status,
        has_function_privilege(%s,'research_published_document(text,uuid)','EXECUTE') AS published_document,
        has_any_column_privilege(%s,'control','UPDATE') OR has_any_column_privilege(%s,'control','INSERT')
          OR has_table_privilege(%s,'control','DELETE,TRUNCATE') AS raw_control,
        has_column_privilege(%s,'control','execution_envelope','SELECT') AS private_execution_control""",(role,role,role,role,role,role,role,role,role)).fetchone()
    return {'passed':not row['private_execution_control'] and not row['source_approval'] and not row['raw_control'] and row['toggle']==dashboard and row['status']==dashboard and row['published_status']==dashboard and row['published_document']==dashboard,
        'private_execution_control_readable':row['private_execution_control'],'source_approval_callable':row['source_approval'],'raw_control_writable':row['raw_control'],
        'research_toggle_callable':row['toggle'],'research_status_callable':row['status'],'published_status_callable':row['published_status'],
        'published_document_callable':row['published_document']}


def model_database_checks(conn,role='peritus_model'):
    row=conn.execute('SELECT rolsuper,rolcreaterole,rolcreatedb,rolbypassrls,rolreplication FROM pg_roles WHERE rolname=%s',(role,)).fetchone()
    if row is None:return {'passed':False,'reason':'identity_missing'}
    membership=conn.execute('''SELECT coalesce(bool_or(pg_has_role(%s,oid,'MEMBER')),false) AS elevated FROM pg_roles
        WHERE rolname=ANY(%s)''',(role,[*PRIVILEGED_ROLES,'peritus_agent','peritus_research'])).fetchone()['elevated']
    outside=conn.execute('''SELECT coalesce(bool_or(has_any_column_privilege(%s,c.oid,'SELECT')
        OR has_any_column_privilege(%s,c.oid,'INSERT') OR has_any_column_privilege(%s,c.oid,'UPDATE')
        OR has_table_privilege(%s,c.oid,'DELETE,TRUNCATE,REFERENCES,TRIGGER')),false) AS allowed
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND c.relname<>ALL(%s)''',
        (role,role,role,role,list(MODEL_TABLES))).fetchone()['allowed']
    ddl=conn.execute('''SELECT has_schema_privilege(%s,'public','CREATE') OR
        has_database_privilege(%s,current_database(),'CREATE') AS allowed''',(role,role)).fetchone()['allowed']
    required=conn.execute('''SELECT bool_and(has_table_privilege(%s,name,'SELECT') AND has_table_privilege(%s,name,'INSERT')) AS allowed
        FROM unnest(%s::text[]) name''',(role,role,list(MODEL_TABLES))).fetchone()['allowed']
    updates=conn.execute('''SELECT has_table_privilege(%s,'llm_request','UPDATE') AND
        has_column_privilege(%s,'model_operation','state','UPDATE') AND has_column_privilege(%s,'model_operation','result','UPDATE') AND
        has_column_privilege(%s,'model_operation','result_hash','UPDATE') AND has_column_privilege(%s,'model_schema_repair','request_id','UPDATE')
        AND (SELECT bool_and(has_column_privilege(%s,'research_web_operation',name,'UPDATE'))
          FROM unnest(ARRAY['state','attempts','retry_at','result','result_hash','response','response_hash','cached_from']) name) AS allowed''',
        (role,role,role,role,role,role)).fetchone()['allowed']
    mutations=conn.execute('''SELECT EXISTS(SELECT FROM unnest(%s::text[]) name
        WHERE has_table_privilege(%s,name,'DELETE,TRUNCATE,REFERENCES,TRIGGER')) OR
        has_any_column_privilege(%s,'model_budget_wait','UPDATE') OR EXISTS(
        SELECT FROM pg_attribute a WHERE a.attrelid='model_operation'::regclass AND a.attnum>0 AND NOT a.attisdropped
        AND a.attname NOT IN ('state','result','result_hash') AND has_column_privilege(%s,a.attrelid,a.attnum,'UPDATE')) OR EXISTS(
        SELECT FROM pg_attribute a WHERE a.attrelid='model_schema_repair'::regclass AND a.attnum>0 AND NOT a.attisdropped
        AND a.attname<>'request_id' AND has_column_privilege(%s,a.attrelid,a.attnum,'UPDATE')) OR EXISTS(
        SELECT FROM pg_attribute a WHERE a.attrelid='research_web_operation'::regclass AND a.attnum>0 AND NOT a.attisdropped
        AND a.attname NOT IN ('state','attempts','retry_at','result','result_hash','response','response_hash','cached_from')
        AND has_column_privilege(%s,a.attrelid,a.attnum,'UPDATE')) AS allowed''',
        (list(MODEL_TABLES),role,role,role,role,role)).fetchone()['allowed']
    controls=control_privileges(conn,role)
    search=conn.execute("""SELECT has_function_privilege(%s,'public.research_search_quota()','EXECUTE')
      AND has_function_privilege(%s,'public.research_prepared_search(uuid,text)','EXECUTE')
      AND NOT EXISTS(SELECT FROM (VALUES('llm_request','research_search_attempt_guard'),('llm_request','model_attempt_guard'),
        ('llm_request','model_spend_permanent'),('research_web_operation','research_web_guard'),
        ('research_web_operation','research_web_permanent')) r(relation,name) WHERE NOT EXISTS(
        SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation) AND t.tgname=r.name
          AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) AS passed""",(role,role)).fetchone()['passed']
    rounds=conn.execute(ROUND_GUARDS_QUERY).fetchone()['intact']
    discovery=discovery_privileges(conn,role)
    return {'passed':discovery['passed'] and rounds and search and controls['passed'] and not any(row.values()) and not membership and not outside and not ddl and not mutations and bool(required) and bool(updates),
        'discovery_status_privileges':discovery,
        'shared_research_round_guards':rounds,
        'research_search_quota_and_original_guards':search,
        'role_flags_restricted':not any(row.values()),'privileged_membership':membership,'non_model_tables_accessible':outside,
        'schema_or_database_creation':ddl,'unexpected_model_mutations':mutations,'model_records_accessible':bool(required),
        'model_updates_available':bool(updates),'operator_controls':controls}


def database_checks(conn,identities=None):
    identities=identities or {name:name for name in RESTRICTED}
    results={}
    for label,role in identities.items():
        row=conn.execute('SELECT rolsuper,rolcreaterole,rolcreatedb,rolbypassrls,rolreplication FROM pg_roles WHERE rolname=%s',(role,)).fetchone()
        if row is None:
            results[label]={'passed':False,'reason':'identity_missing'}
            continue
        flags=not any(row.values())
        membership=conn.execute('''SELECT coalesce(bool_or(pg_has_role(%s,oid,'MEMBER')),false) AS elevated
            FROM pg_roles WHERE rolname=ANY(%s)''',(role,list(PRIVILEGED_ROLES))).fetchone()['elevated']
        raw=conn.execute('''SELECT bool_or(has_any_column_privilege(%s,'public.'||name,'SELECT')) AS readable
            FROM unnest(%s::text[]) name''',(role,list(NATIVE_TABLES))).fetchone()['readable']
        writes=conn.execute('''SELECT bool_or(has_any_column_privilege(%s,'public.'||name,'INSERT')
            OR has_any_column_privilege(%s,'public.'||name,'UPDATE')
            OR has_table_privilege(%s,'public.'||name,'DELETE')) AS writable
            FROM unnest(%s::text[]) name''',(role,role,role,
                ['research_run','research_artifact','finalist_commitment','validation_commitment','research_disclosure',
                 'evaluation_run','evaluation_attempt','evaluation_release','evaluation_artifact','execution_source_review',
                 'jupiter_build_operation','jupiter_request','jupiter_usage','jupiter_gate','jupiter_policy','execution_account_probe',
                 'execution_simulation_attempt','execution_final_simulation','execution_program_probe','execution_program_data','shadow_book','shadow_event','shadow_book_close','shadow_session','shadow_decision','model_operation','model_schema_repair',
                 'research_tool_call','research_note','research_advancement_proposal','research_run_job','research_source_reference','research_round','research_round_trial',
                 'research_job_assignment','research_job_result','research_job_archive','shadow_publication','shadow_artifact','historical_export','historical_artifact','research_web_operation','execution_semantics_review','execution_acceptance','execution_control_event','shadow_execution_acceptance','strategy_qualification','strategy_release','strategy_revalidation','research_batch_selection','execution_intent','execution_journal','execution_risk_book','execution_risk_event','execution_wallet_book','execution_wallet_receipt','execution_wallet_event','research_control_event','research_publication_summary','model_budget_wait','collection_audit'])).fetchone()['writable']
        private=conn.execute('''SELECT bool_or(has_any_column_privilege(%s,'public.'||name,'SELECT')) AS readable
            FROM unnest(%s::text[]) name''',(role,['evaluation_run','evaluation_attempt'])).fetchone()['readable']
        report_access=conn.execute("SELECT has_any_column_privilege(%s,'public.research_artifact','SELECT') AS allowed",(role,)).fetchone()['allowed']
        health_access=conn.execute("SELECT has_function_privilege(%s,'public.capture_health_counts()','EXECUTE') AS allowed",(role,)).fetchone()['allowed']
        provider_tools=conn.execute('''SELECT coalesce(bool_or(has_function_privilege(%s,p.oid,'EXECUTE')),false) AS allowed
            FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
            AND p.proname=ANY(%s)''',(role,['reserve_jupiter_price','reserve_jupiter_check','reserve_jupiter_build',
                'finish_jupiter_price','finish_jupiter_check','finish_jupiter_build','complete_jupiter_request',
                'collection_round_identity','record_execution_supervision','research_evidence_windows','original_hypothesis_card','research_prepared_search','reserve_research_round_trial','research_round_scope_clear',
                'research_experiment_plan_valid','guard_research_experiment_plan','research_experiment_admission_valid',
                'guard_grounded_experiment','research_next_development_scope','execution_target_valid','guard_execution_target','execution_signing_valid','guard_execution_signing','require_original_execution_signing',
                'execution_sender_attempt_valid','guard_execution_sender_attempt','require_sender_outcome_before_settlement',
                'execution_chain_observation_valid','guard_execution_chain_observation','guard_execution_source_review',
                'guard_execution_policy_adoption','require_execution_policy_owner','guard_jupiter_operation','guard_jupiter_intent_binding',
                'shadow_uint','shadow_ratio_uint','shadow_stamp',
                'shadow_original_quotes','shadow_technical_quotes_verified','shadow_v2_initial','shadow_v2_value','shadow_v2_post','shadow_v2_quote','shadow_v2_transition',
                'research_display_fields','research_display_reasons','research_display_metrics','research_publication_value','publish_research_summary','guard_research_publication_summary'])).fetchone()['allowed']
        controls=control_privileges(conn,role,dashboard=label=='peritus_lab')
        discovery=discovery_privileges(conn,role,status_allowed=label in ('peritus_lab','peritus_agent'))
        rounds=conn.execute(ROUND_GUARDS_QUERY).fetchone()['intact']
        passed=rounds and controls['passed'] and flags and not membership and not raw and not writes and not private
        passed=passed and not provider_tools and discovery['passed']
        passed=passed and report_access==(label=='peritus_lab') and health_access==(label=='peritus_lab')
        results[label]={'passed':bool(passed),'shared_research_round_guards':rounds,'role_flags_restricted':flags,'privileged_membership':membership,
            'native_sql_readable':raw,'private_evaluation_readable':private,'evidence_writable':writes,'published_artifact_catalog':report_access,
            'aggregate_health':health_access,'provider_tools_callable':provider_tools,'operator_controls':controls,'discovery_status_privileges':discovery}
    return results


def filesystem_checks(root,*,private_roots=True):
    results={}
    try:
        capture=grp.getgrnam('peritus_capture');published=grp.getgrnam('peritus_data');transport=grp.getgrnam('peritus_job_archive')
        collector=pwd.getpwnam('peritus_collector');evaluator=pwd.getpwnam('peritus_evaluator')
        members={group.gr_gid:{user.pw_name for user in pwd.getpwall()
            if group.gr_gid in os.getgrouplist(user.pw_name,user.pw_gid)} for group in (capture,published,transport)}
        paths=[('raw',collector,capture,0o2750),
                ('normalized',collector,capture,0o2750),('research',evaluator,published,0o2750),
                ('evaluation',evaluator,grp.getgrnam('peritus_evaluator'),0o700),
                ('job-archive',evaluator,transport,0o2750)]
        if private_roots:paths.extend([('research/jobs',evaluator,grp.getgrnam('peritus_evaluator'),0o700),
            ('research/requests',evaluator,grp.getgrnam('peritus_evaluator'),0o700)])
        for name,owner,group,mode in paths:
            path=Path(root)/name
            info=path.lstat()
            acl=any(key in ('system.posix_acl_access','system.posix_acl_default') for key in os.listxattr(path,follow_symlinks=False))
            good=(stat.S_ISDIR(info.st_mode) and info.st_uid==owner.pw_uid and info.st_gid==group.gr_gid
                and stat.S_IMODE(info.st_mode)==mode and not acl)
            results[name]={'passed':good,'acl_present':acl,'symlink':stat.S_ISLNK(info.st_mode)}
        results['capture_membership']={'passed':members[capture.gr_gid]=={'peritus_collector','peritus_evaluator'}}
        results['published_membership']={'passed':members[published.gr_gid]=={'peritus_collector','peritus_evaluator','peritus_lab'}}
        results['job_transport_membership']={'passed':members[transport.gr_gid]=={'peritus_collector','peritus_evaluator'}}
    except (KeyError,OSError):
        results['layout']={'passed':False,'reason':'identity_or_layout_unavailable'}
    return results


def check(settings):
    # An actual deployed identity/layout is mandatory. Never silently replace
    # missing roles with the operator identity, ignore ACLs or assume installation.
    with psycopg.connect(settings.database_dsn,row_factory=dict_row,connect_timeout=5,
            options='-c statement_timeout=5000') as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        database=database_checks(conn)
        database['peritus_model']=model_database_checks(conn)
    filesystem=filesystem_checks(settings.data_dir)
    passed=all(row['passed'] for row in [*database.values(),*filesystem.values()])
    return {'state':'passed' if passed else 'blocked','scope':'native_capture_access_preflight',
        'database':database,'filesystem':filesystem,'verifies_evaluation_results':False,
        'trading_authorized':False}
