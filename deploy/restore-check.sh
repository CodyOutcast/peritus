#!/usr/bin/env bash
set -euo pipefail
# Restores into one disposable, signing-free database. Never restores over peritus.
if [[ $EUID -ne 0 ]]; then
  echo 'Run as root.' >&2
  exit 2
fi
peritus_dump=$(python3 - <<'PY'
from pathlib import Path
import hashlib,json
paths=sorted(Path('/var/lib/peritus/backups').glob('peritus-*.dump'))
if not paths:
 raise SystemExit('No dump exists')
path=max(paths,key=lambda entry:entry.stat().st_mtime_ns)
manifest=json.loads(path.with_suffix('.json').read_text())
with path.open('rb') as source:
 assert hashlib.file_digest(source,'sha256').hexdigest()==manifest['sha256'], 'Backup checksum mismatch'
print(path)
PY
)
runuser -u postgres -- dropdb --if-exists peritus_restore_check
runuser -u postgres -- createdb peritus_restore_check
trap 'runuser -u postgres -- dropdb --if-exists peritus_restore_check' EXIT
# A --no-privileges restore recreates functions with default ACLs. Keep other
# local identities outside this disposable DB throughout the inspection.
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d postgres -c 'REVOKE CONNECT ON DATABASE peritus_restore_check FROM PUBLIC'
runuser -u postgres -- pg_restore --exit-on-error --no-owner --no-privileges --dbname=peritus_restore_check "$peritus_dump"
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d peritus_restore_check <<'SQL'
DO $$
BEGIN
  IF (SELECT count(*) FROM schema_migration) < 1 THEN
    RAISE EXCEPTION 'Missing schema identity';
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='015_jupiter_operations.sql') THEN
    IF NOT EXISTS(SELECT FROM jupiter_gate g JOIN jupiter_policy p ON p.hash=g.policy_hash WHERE g.singleton)
        OR EXISTS(SELECT FROM (VALUES('jupiter_build_operation','jupiter_operation_permanent'),
            ('jupiter_build_operation','jupiter_operation_guard'),('jupiter_request','jupiter_request_guard'),
            ('jupiter_request','jupiter_request_permanent'),('jupiter_policy','jupiter_policy_permanent'))
            required(table_name,trigger_name) WHERE NOT EXISTS(SELECT FROM pg_trigger t
              WHERE t.tgrelid=to_regclass('public.'||required.table_name)
                AND t.tgname=required.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.jupiter_build_once') AND indisunique AND indisvalid)
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.jupiter_wallet_outstanding') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Jupiter durable allowance or quote guards are missing';
    END IF;
    IF EXISTS(SELECT FROM (SELECT (started_at AT TIME ZONE 'UTC')::date AS day,count(*) AS calls,
        count(*) FILTER(WHERE category<>'price') AS background FROM jupiter_request GROUP BY 1) r
        FULL JOIN jupiter_usage u ON r.day=u.day WHERE coalesce(r.calls,0)<>coalesce(u.calls,0)
          OR coalesce(r.background,0)<>coalesce(u.background,0)) THEN
      RAISE EXCEPTION 'Jupiter request usage was lost or reset';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='016_account_probes.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_probe_guard'),('execution_probe_permanent')) required(trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.execution_account_probe')
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_probe_terminal') AND indisunique AND indisvalid)
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_probe_wallet') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Independent account evidence guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_account_probe p JOIN jupiter_request r ON r.id=p.request_id
        WHERE r.state<>'succeeded' OR r.category<>'build' OR p.build_hash<>r.evidence_hash
          OR (p.state='completed' AND (p.report->>'packet_hash' IS DISTINCT FROM p.packet_hash
            OR p.report->'core_state_verified' IS DISTINCT FROM 'true'::jsonb
            OR p.report->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR p.report->'fill_authorized' IS DISTINCT FROM 'false'::jsonb))) THEN
      RAISE EXCEPTION 'Restored account evidence bindings are inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='017_unsigned_simulation.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_simulation_guard'),('execution_simulation_permanent')) required(trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.execution_simulation_attempt')
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_simulation_terminal') AND indisunique AND indisvalid)
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_simulation_wallet') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Unsigned simulation evidence guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_simulation_attempt s JOIN execution_account_probe p ON p.id=s.probe_id
        WHERE p.state<>'completed' OR s.wallet<>p.wallet
          OR s.prepared->>'packet_hash' IS DISTINCT FROM p.packet_hash
          OR s.prepared->>'build_hash' IS DISTINCT FROM p.build_hash
          OR s.prepared->>'core_report_hash' IS DISTINCT FROM p.report_hash
          OR s.prepared->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
          OR s.prepared->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
          OR (s.diagnostic IS NOT NULL AND (s.diagnostic->>'candidate_hash' IS DISTINCT FROM s.candidate_hash
            OR s.diagnostic->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR s.diagnostic->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR s.diagnostic->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR s.diagnostic->'submission_authorized' IS DISTINCT FROM 'false'::jsonb))) THEN
      RAISE EXCEPTION 'Restored unsigned simulation bindings are inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='018_program_deployments.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_program_probe','execution_program_guard'),
        ('execution_program_probe','execution_program_permanent'),('execution_program_data','execution_program_data_permanent')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_program_terminal') AND indisunique AND indisvalid)
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_program_wallet') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Program deployment evidence guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_program_probe r JOIN execution_account_probe p ON p.id=r.probe_id
        WHERE p.state<>'completed' OR r.wallet<>p.wallet
          OR (r.packet IS NOT NULL AND (r.packet->>'core_packet_hash' IS DISTINCT FROM p.packet_hash
            OR r.packet->>'build_hash' IS DISTINCT FROM p.build_hash OR r.packet->>'review_hash' IS DISTINCT FROM r.review_hash))
          OR (r.report IS NOT NULL AND (r.report->>'packet_hash' IS DISTINCT FROM r.packet_hash
            OR r.report->>'review_hash' IS DISTINCT FROM r.review_hash OR r.report->>'verifier_hash' IS DISTINCT FROM r.verifier_hash
            OR r.report->'bpf_binary_identities_verified' IS DISTINCT FROM 'true'::jsonb
            OR r.report->'native_runtime_binary_verified' IS DISTINCT FROM 'false'::jsonb
            OR r.report->'program_binaries_verified' IS DISTINCT FROM 'false'::jsonb
            OR r.report->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR r.report->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR r.report->'submission_authorized' IS DISTINCT FROM 'false'::jsonb))) THEN
      RAISE EXCEPTION 'Restored program deployment bindings are inconsistent';
    END IF;
    IF EXISTS(SELECT FROM execution_program_data d WHERE octet_length(d.data)<>d.byte_size
          OR encode(sha256(d.data),'hex')<>d.data_sha256)
        OR EXISTS(SELECT FROM execution_program_probe p CROSS JOIN LATERAL jsonb_array_elements(p.packet->'bank'->'values') v
          WHERE NOT EXISTS(SELECT FROM execution_program_data d WHERE d.data_sha256=v->>'data_ref'
            AND d.byte_size=(v->>'space')::integer)) THEN
      RAISE EXCEPTION 'Restored program byte references are missing or corrupt';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='020_final_compute_simulation.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_final_guard'),('execution_final_permanent')) required(trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.execution_final_simulation')
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_final_terminal') AND indisunique AND indisvalid)
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_final_wallet') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Final compute simulation guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_final_simulation f JOIN execution_simulation_attempt s ON s.id=f.measurement_id
        WHERE s.state<>'completed' OR f.wallet<>s.wallet OR f.review_hash<>s.review_hash
          OR f.maximum_network_fee_lamports<>s.maximum_network_fee_lamports
          OR f.prepared->>'version' IS DISTINCT FROM 'unsigned_v0_compute_candidate_v2'
          OR f.prepared->>'parent_candidate_hash' IS DISTINCT FROM s.candidate_hash
          OR f.prepared->>'measurement_diagnostic_hash' IS DISTINCT FROM s.diagnostic_hash
          OR f.prepared->>'packet_hash' IS DISTINCT FROM s.prepared->>'packet_hash'
          OR f.prepared->'final_simulation_verified' IS DISTINCT FROM 'false'::jsonb
          OR f.prepared->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
          OR f.prepared->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
          OR (f.diagnostic IS NOT NULL AND (f.diagnostic->>'candidate_hash' IS DISTINCT FROM f.candidate_hash
            OR f.diagnostic->>'version' IS DISTINCT FROM 'unsigned_final_compute_diagnostic_v1'
            OR f.diagnostic->'compute_derivation'->>'parent_candidate_hash' IS DISTINCT FROM s.candidate_hash
            OR f.diagnostic->'compute_derivation'->>'measurement_diagnostic_hash' IS DISTINCT FROM s.diagnostic_hash
            OR f.diagnostic->'final_simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR f.diagnostic->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR f.diagnostic->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR f.diagnostic->'submission_authorized' IS DISTINCT FROM 'false'::jsonb))) THEN
      RAISE EXCEPTION 'Restored final compute simulation bindings are inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='021_shadow_reservations.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('shadow_book','shadow_book_guard'),('shadow_book','shadow_book_permanent'),
        ('shadow_event','shadow_event_guard'),('shadow_event','shadow_event_permanent')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR EXISTS(SELECT FROM (VALUES('shadow_target_once'),('shadow_reservation_once'),('shadow_release_once')) required(index_name)
            WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.'||required.index_name) AND indisunique AND indisvalid)) THEN
      RAISE EXCEPTION 'Shadow reservation journal guards are missing';
    END IF;
    IF EXISTS(SELECT FROM shadow_book b JOIN research_run r ON r.id=b.source_run_id JOIN strategy_variant v ON v.id=b.variant_id
        WHERE r.state<>'completed' OR b.manifest->>'source_hash' IS DISTINCT FROM r.source_hash
          OR b.manifest->>'config_hash' IS DISTINCT FROM v.config_hash OR b.manifest->'spec' IS DISTINCT FROM v.config
          OR b.manifest->>'scope' IS DISTINCT FROM CASE WHEN b.manifest->>'version'='shadow_book_native_sol_v1' THEN 'shadow_reservations_only' ELSE 'conservative_shadow_simulation' END
          OR coalesce(b.manifest->>'version','') NOT IN ('shadow_book_native_sol_v1','shadow_book_native_sol_v2')
          OR b.manifest->>'authorized_capital_lamports' IS DISTINCT FROM '0'
          OR b.manifest->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
          OR b.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb)
        OR EXISTS(SELECT FROM (SELECT e.*,b.book_hash,b.manifest,
            row_number() OVER(PARTITION BY book_id ORDER BY sequence) AS expected_sequence,
            lag(event_hash) OVER(PARTITION BY book_id ORDER BY sequence) AS predecessor
            FROM shadow_event e JOIN shadow_book b ON b.id=e.book_id) chain
          WHERE sequence<>expected_sequence OR previous_hash<>coalesce(predecessor,book_hash)
            OR projection->>'account_currency' IS DISTINCT FROM 'SOL'
            OR (manifest->>'version'='shadow_book_native_sol_v1' AND projection->'positions' IS DISTINCT FROM '[]'::jsonb)
            OR projection->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
            OR projection->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR projection->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
            OR (projection->>'cash_lamports')::numeric<>(projection->>'reserved_lamports')::numeric+(projection->>'available_lamports')::numeric) THEN
      RAISE EXCEPTION 'Restored shadow reservation source, chain or authority is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='035_shadow_accounting.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('shadow_quote_buy_once'),('shadow_position_sell_once')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.'||required.name) AND indisvalid AND indisunique))
        OR to_regprocedure('public.shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)') IS NULL THEN
      RAISE EXCEPTION 'Shadow accounting guards or uniqueness are missing';
    END IF;
    IF EXISTS(SELECT FROM (SELECT e.*,b.manifest,b.book_hash,
        lag(e.projection) OVER(PARTITION BY e.book_id ORDER BY e.sequence) AS prior
        FROM shadow_event e JOIN shadow_book b ON b.id=e.book_id WHERE b.manifest->>'version'='shadow_book_native_sol_v2') e
      WHERE e.projection IS DISTINCT FROM shadow_v2_transition(e.manifest||jsonb_build_object('book_hash',e.book_hash),
        coalesce(e.prior,shadow_v2_initial(e.manifest)),e.command,e.at)) THEN
      RAISE EXCEPTION 'Restored shadow accounting cash, inventory, costs or risk transition is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='021_shadow_reservations.sql') THEN
    IF EXISTS(SELECT FROM shadow_book WHERE manifest->>'version'='shadow_book_native_sol_v2')
        AND NOT EXISTS(SELECT FROM schema_migration WHERE name='043_shadow_opening_clock.sql') THEN
      RAISE EXCEPTION 'Shadow v2 books require the complete accounting migration chain';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='044_shadow_book_lifecycle.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('shadow_book_close','shadow_book_close_guard'),('shadow_book_close','shadow_book_close_permanent'),
        ('shadow_book','shadow_book_single_active'),('shadow_event','shadow_event_closed')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.shadow_book_successor_once') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Shadow book lifecycle guards are missing';
    END IF;
    IF EXISTS(SELECT b.wallet FROM shadow_book b WHERE NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=b.id)
        GROUP BY b.wallet HAVING count(*)>1)
      OR EXISTS(SELECT FROM shadow_book b LEFT JOIN shadow_book p ON p.id=(b.manifest->>'previous_book_id')::uuid
        LEFT JOIN shadow_book_close c ON c.book_id=p.id WHERE b.manifest->>'previous_book_id' IS NOT NULL
        AND (p.id IS NULL OR p.wallet<>b.wallet OR c.book_id IS NULL OR c.closed_at>(b.manifest->>'created_at')::timestamptz))
      OR EXISTS(SELECT FROM shadow_book_close c JOIN shadow_book b ON b.id=c.book_id
        LEFT JOIN LATERAL(SELECT * FROM shadow_event WHERE book_id=b.id ORDER BY sequence DESC LIMIT 1) e ON true
        WHERE c.sequence<>coalesce(e.sequence,0) OR c.head_hash<>coalesce(e.event_hash,b.book_hash)
          OR (e.id IS NOT NULL AND (c.projection IS DISTINCT FROM e.projection OR c.projection_hash<>e.projection_hash))
          OR (e.id IS NULL AND c.projection IS DISTINCT FROM CASE WHEN b.manifest->>'version'='shadow_book_native_sol_v2'
            THEN shadow_v2_initial(b.manifest) ELSE jsonb_build_object('version','shadow_reservation_projection_v1','account_currency','SOL',
              'cash_lamports',b.manifest->'spec'->>'initial_cash_units','reserved_lamports','0',
              'available_lamports',b.manifest->'spec'->>'initial_cash_units','target',NULL,'entries','[]'::jsonb,
              'positions','[]'::jsonb,'quote_shadow_accepted',false,'fill_authorized',false,'trading_authorized',false) END)
          OR c.projection->'positions' IS DISTINCT FROM '[]'::jsonb OR c.projection->'entries' IS DISTINCT FROM '[]'::jsonb
          OR c.closed_at<coalesce(e.at,(b.manifest->>'created_at')::timestamptz)) THEN
      RAISE EXCEPTION 'Restored shadow book lifecycle, flat terminal receipt or successor is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='048_shadow_forward_decisions.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('shadow_session','shadow_session_guard'),('shadow_session','shadow_session_permanent'),
        ('shadow_decision','shadow_decision_guard'),('shadow_decision','shadow_decision_permanent')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Prospective shadow decision guards are missing';
    END IF;
    IF EXISTS(SELECT FROM shadow_session s JOIN shadow_book b ON b.id=s.book_id JOIN finalist_commitment c ON c.id=s.finalist_id
        WHERE b.source_run_id<>c.source_run_id OR b.variant_id<>c.variant_id
          OR b.manifest->>'source_hash' IS DISTINCT FROM c.source_hash OR b.manifest->>'config_hash' IS DISTINCT FROM c.config_hash
          OR s.armed_at>=c.begins_at OR (b.manifest->>'created_at')::timestamptz<c.committed_at
          OR c.ends_at<>c.begins_at+interval '3 days')
      OR EXISTS(SELECT FROM shadow_decision d JOIN shadow_session s ON s.book_id=d.book_id
        JOIN shadow_book b ON b.id=s.book_id JOIN finalist_commitment c ON c.id=s.finalist_id
        LEFT JOIN shadow_event e ON e.id=d.target_event_id
        WHERE d.decision_at<c.begins_at OR d.decision_at>=c.ends_at OR d.recorded_at<d.decision_at
          OR d.recorded_at-d.decision_at>make_interval(secs=>(b.manifest->'spec'->>'observation_max_age_seconds')::integer)
          OR d.evidence->>'book_hash' IS DISTINCT FROM b.book_hash
          OR d.evidence->>'source_hash' IS DISTINCT FROM b.manifest->>'source_hash'
          OR d.evidence->>'config_hash' IS DISTINCT FROM b.manifest->>'config_hash'
          OR d.evidence->>'review_hash' IS DISTINCT FROM b.manifest->>'review_hash'
          OR (d.evidence->>'decision_at')::timestamptz IS DISTINCT FROM d.decision_at
          OR (d.evidence->'decision'->>'decision_at')::timestamptz IS DISTINCT FROM d.decision_at
          OR d.evidence->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
          OR d.evidence->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
          OR d.evidence->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
          OR d.evidence->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR (d.evidence->'decision'->>'status'='formed') IS DISTINCT FROM (d.target_event_id IS NOT NULL)
          OR (d.target_event_id IS NOT NULL AND (e.book_id<>d.book_id OR e.command->>'kind'<>'target'
            OR e.command->'target'->>'id'<>d.id::text OR e.command->'target'->>'feature_evidence_hash'<>d.evidence_hash))) THEN
      RAISE EXCEPTION 'Restored prospective shadow source, calendar or decision binding is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='022_model_operations.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('model_operation','model_operation_guard'),('model_operation','model_operation_permanent'),
        ('llm_request','model_attempt_guard'),('llm_request','model_spend_permanent')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.model_request_slot') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Logical model operation guards are missing';
    END IF;
    IF EXISTS(SELECT FROM llm_request r LEFT JOIN model_operation o ON o.id=r.task_id
        WHERE r.route_slot IS NOT NULL AND (o.id IS NULL OR r.route_slot NOT BETWEEN 1 AND 3))
        OR EXISTS(SELECT task_id FROM llm_request WHERE route_slot IS NOT NULL GROUP BY task_id
            HAVING count(*)>3 OR count(*) FILTER(WHERE provider='deepseek')>1)
        OR EXISTS(SELECT FROM model_operation WHERE (state='completed') IS DISTINCT FROM (result IS NOT NULL)
            OR (result IS NULL) IS DISTINCT FROM (result_hash IS NULL)) THEN
      RAISE EXCEPTION 'Restored model operation identity, result or attempt allowance is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='023_model_schema_repair.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('model_schema_repair','model_schema_repair_guard'),
        ('model_schema_repair','model_schema_repair_permanent'),('model_operation','model_result_validation_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Model schema correction guards are missing';
    END IF;
    IF EXISTS(SELECT FROM model_schema_repair p JOIN model_operation o ON o.id=p.operation_id
        JOIN llm_request s ON s.id=p.source_request_id LEFT JOIN llm_request r ON r.id=p.request_id
        WHERE s.task_id<>o.id OR s.state<>'completed' OR s.validation_state IS DISTINCT FROM 'schema_invalid'
          OR s.response_sha256 IS DISTINCT FROM p.source_response_sha256 OR s.route_slot IS NULL OR s.route_slot>=3
          OR (p.request_id IS NOT NULL AND (r.task_id<>o.id OR r.route_slot IS NULL OR r.route_slot<=s.route_slot))
          OR (o.state='completed' AND (p.request_id IS DISTINCT FROM (o.result->>'request_id')::uuid
            OR p.contract_hash IS DISTINCT FROM o.result->>'response_contract_hash'
            OR o.result->'schema_repair_used' IS DISTINCT FROM 'true'::jsonb))) THEN
      RAISE EXCEPTION 'Restored schema correction source or single-request identity is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='024_research_tools.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('research_tool_call','research_tool_call_guard'),('research_tool_call','research_tool_call_permanent'),
        ('research_note','research_note_guard'),('research_note','research_note_permanent'),('research_note','research_note_receipt'),
        ('research_advancement_proposal','research_advancement_guard'),('research_advancement_proposal','research_advancement_permanent'),
        ('research_advancement_proposal','research_advancement_receipt'),
        ('research_run_job','research_run_job_guard'),('research_run_job','research_run_job_permanent'),
        ('research_source_reference','research_source_reference_permanent')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.research_run_job_serial') AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Typed research tool guards are missing';
    END IF;
    IF EXISTS(SELECT FROM research_tool_call WHERE request->>'action' IS DISTINCT FROM action OR result->>'action' IS DISTINCT FROM action
        OR result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb OR result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb)
        OR EXISTS(SELECT FROM research_source_reference WHERE encode(sha256(content),'hex')<>sha256)
        OR EXISTS(SELECT FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id JOIN research_batch b ON b.id=j.batch_id
            LEFT JOIN research_run r ON r.id=j.run_id WHERE j.config_hash<>v.config_hash OR v.idea_id<>b.idea_id
              OR j.begins_at<>b.starts_at
              OR j.ready_at<>j.ends_at+interval '2 minutes' OR j.source_path<>'research/requests/'||j.source_hash||'/source.tar.gz'
              OR v.legacy OR v.config->>'cost_model' IS DISTINCT FROM 'native_sol_rank_budget_v2'
              OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=j.batch_id AND variant_id=j.variant_id)
              OR (j.state='completed' AND j.run_id IS NULL) OR ((j.state='technical_failure')<>(j.error_code IS NOT NULL))
              OR (j.run_id IS NOT NULL AND (r.variant_id IS DISTINCT FROM j.variant_id OR r.batch_id IS DISTINCT FROM j.batch_id
                OR r.config_hash<>j.config_hash OR r.source_hash<>j.source_hash OR (j.state='completed' AND r.state<>'completed')))) THEN
      RAISE EXCEPTION 'Restored research tool identity, source or authority is inconsistent';
    END IF;
    IF EXISTS(SELECT FROM research_note n JOIN research_tool_call c ON c.id=n.tool_call_id WHERE c.action<>'record_note'
        OR c.request->>'idea_id' IS DISTINCT FROM n.idea_id::text OR c.request->>'variant_id' IS DISTINCT FROM n.variant_id::text
        OR c.request->>'run_id' IS DISTINCT FROM n.run_id::text OR c.request->>'kind' IS DISTINCT FROM n.kind
        OR c.request->>'text' IS DISTINCT FROM n.text OR c.result->'data'->>'note_id' IS DISTINCT FROM n.id::text)
      OR EXISTS(SELECT FROM research_advancement_proposal p JOIN research_tool_call c ON c.id=p.tool_call_id
        JOIN research_run r ON r.id=p.run_id WHERE c.action<>'propose_advancement' OR c.request->>'run_id' IS DISTINCT FROM p.run_id::text
        OR c.request->>'stage' IS DISTINCT FROM p.stage OR c.request->>'rationale' IS DISTINCT FROM p.rationale
        OR c.result->'data'->>'proposal_id' IS DISTINCT FROM p.id::text OR c.result->'data'->>'report_sha256' IS DISTINCT FROM p.report_sha256
        OR r.state<>'completed' OR NOT EXISTS(SELECT FROM research_artifact WHERE run_id=p.run_id AND name='report.json' AND sha256=p.report_sha256)) THEN
      RAISE EXCEPTION 'Restored research effects do not match their exact tool receipts';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='025_research_job_evidence.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('research_job_assignment','research_job_assignment_guard'),
        ('research_job_assignment','research_job_assignment_permanent'),('research_job_result','research_job_result_guard'),
        ('research_job_result','research_job_result_permanent'),('research_run_job','research_run_job_result_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Queued research evidence guards are missing';
    END IF;
    IF EXISTS(SELECT FROM research_job_assignment a JOIN research_run_job j ON j.id=a.job_id WHERE
        coalesce(a.catalog->>'version','') NOT IN ('queued_development_catalog_v1','queued_development_catalog_v2') OR a.catalog->>'job_id' IS DISTINCT FROM j.id::text
        OR a.catalog->>'source_hash' IS DISTINCT FROM j.source_hash OR a.catalog->>'config_hash' IS DISTINCT FROM j.config_hash
        OR a.catalog->>'period' IS DISTINCT FROM j.period OR (a.catalog->>'begins_at')::timestamptz IS DISTINCT FROM j.begins_at
        OR (a.catalog->>'ends_at')::timestamptz IS DISTINCT FROM j.ends_at
        OR (a.inputs IS NOT NULL AND a.inputs->'source.tar.gz'->>'sha256' IS DISTINCT FROM j.source_hash))
      OR EXISTS(SELECT FROM research_job_result r JOIN research_job_assignment a ON a.job_id=r.job_id
        JOIN research_run_job j ON j.id=r.job_id WHERE r.run_id IS DISTINCT FROM j.run_id OR r.ordinal<>j.attempt
        OR j.state NOT IN ('running','completed') OR r.report->>'dataset_hash' IS DISTINCT FROM a.dataset_hash
        OR r.report->>'source_hash' IS DISTINCT FROM j.source_hash OR r.report->>'config_hash' IS DISTINCT FROM j.config_hash
        OR r.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb OR r.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
        OR r.report->'execution_pnl' IS DISTINCT FROM 'null'::jsonb) THEN
      RAISE EXCEPTION 'Restored queued research assignment/result scope is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='026_research_job_archive.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('research_job_archive_guard'),('research_job_archive_permanent')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.research_job_archive')
          AND tgname=required.name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Private job archive guards are missing';
    END IF;
    IF EXISTS(SELECT FROM research_job_archive a JOIN research_run_job j ON j.id=a.job_id WHERE
        a.stage_path<>'job-archive/objects/'||a.sha256
        OR (a.remote_key IS NOT NULL AND a.remote_key<>'peritus/research/job-objects/'||a.sha256)
        OR (a.phase='source' AND (a.name<>'source.tar.gz' OR a.sha256<>j.source_hash OR a.relative_path<>j.source_path))
        OR ((a.stage_pruned_at IS NOT NULL OR a.original_pruned_at IS NOT NULL) AND a.verified_remote_at IS NULL)) THEN
      RAISE EXCEPTION 'Restored private job archive identity/delivery is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='027_model_budget_wait.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('model_budget_wait','model_budget_wait_guard'),('model_budget_wait','model_budget_wait_permanent'),
        ('model_operation','model_budget_resume_guard'),('llm_request','model_budget_attempt_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Model budget deadline guards are missing';
    END IF;
    IF EXISTS(SELECT FROM model_budget_wait w JOIN model_operation o ON o.id=w.operation_id WHERE w.observed_at<o.created_at
        OR w.wait_until IS DISTINCT FROM ((CASE WHEN w.kind='monthly' THEN date_trunc('month',w.observed_at AT TIME ZONE 'UTC')+interval '1 month'
          ELSE date_trunc('day',w.observed_at AT TIME ZONE 'UTC')+interval '1 day' END) AT TIME ZONE 'UTC')) THEN
      RAISE EXCEPTION 'Restored model budget deadline is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='028_collection_monitor.sql') THEN
    IF to_regprocedure('public.collection_health()') IS NULL OR NOT EXISTS(
        SELECT FROM pg_trigger WHERE tgrelid='public.issue'::regclass
          AND tgname='issue_alert_revision' AND NOT tgisinternal AND tgenabled IN ('O','A')) THEN
      RAISE EXCEPTION 'Collection monitoring or incident revision guard is missing';
    END IF;
    IF EXISTS(SELECT FROM issue WHERE alert_revision<1
        OR alert_attempt_revision NOT BETWEEN 1 AND alert_revision
        OR alert_delivered_revision NOT BETWEEN 1 AND alert_revision) THEN
      RAISE EXCEPTION 'Incident delivery revisions are inconsistent';
    END IF;
  END IF;
  IF NOT EXISTS(SELECT FROM control WHERE singleton AND execution_mode='disabled' AND authorized_capital=0) THEN
    RAISE EXCEPTION 'Restore is not a signing-disabled foundation snapshot';
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='029_collection_integrity.sql') THEN
    IF to_regprocedure('public.collection_round_identity(uuid)') IS NULL OR EXISTS(
        SELECT FROM (VALUES('collection_audit_guard'),('collection_audit_permanent')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='public.collection_audit'::regclass
          AND tgname=required.name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.collection_audit_round') AND indisvalid) THEN
      RAISE EXCEPTION 'Native collection audit identity or permanence guards are missing';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='030_collection_audit_utc.sql') AND NOT EXISTS(
      SELECT FROM pg_proc WHERE oid='public.collection_round_identity(uuid)'::regprocedure
        AND proconfig @> ARRAY['TimeZone=UTC']) THEN
    RAISE EXCEPTION 'Native audit identity is not bound to UTC';
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='031_prospective_research_calendar.sql') THEN
    IF EXISTS(SELECT FROM research_run_job j JOIN research_batch b ON b.id=j.batch_id WHERE
        j.ends_at IS DISTINCT FROM (research_evidence_windows(b.id,j.period)->-1->>'ends_at')::timestamptz)
      OR EXISTS(SELECT FROM research_job_assignment a JOIN research_run_job j ON j.id=a.job_id
        JOIN research_batch b ON b.id=j.batch_id WHERE a.catalog->>'version' IS DISTINCT FROM
          CASE WHEN b.calendar_version='prospective_v2' THEN 'queued_development_catalog_v2' ELSE 'queued_development_catalog_v1' END
        OR (b.calendar_version='prospective_v2' AND a.catalog->'evidence_windows' IS DISTINCT FROM research_evidence_windows(b.id,j.period))) THEN
      RAISE EXCEPTION 'Restored actual job/calendar intervals are inconsistent';
    END IF;
    IF to_regprocedure('public.research_evidence_windows(uuid,text)') IS NULL OR NOT EXISTS(
        SELECT FROM pg_trigger WHERE tgrelid='public.evaluation_run'::regclass AND tgname='evaluation_actual_calendar'
          AND NOT tgisinternal AND tgenabled IN ('O','A')) THEN
      RAISE EXCEPTION 'Actual research calendar guards are missing';
    END IF;
    IF EXISTS(SELECT FROM validation_commitment c JOIN research_batch b ON b.id=c.batch_id
        WHERE b.calendar_version='prospective_v2' AND (c.begins_at<b.development_end OR c.ends_at<>c.begins_at+interval '7 days'
          OR c.committed_at>=c.begins_at OR c.begins_at<>(date_trunc('day',c.begins_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
          OR c.numeric_gate->>'outcome' IS DISTINCT FROM 'passed')) THEN
      RAISE EXCEPTION 'Restored actual validation dates/freeze/gate are inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='025_research_job_evidence.sql') THEN
    IF NOT EXISTS(SELECT FROM schema_migration WHERE name='031_prospective_research_calendar.sql') THEN
      IF EXISTS(SELECT FROM research_job_assignment WHERE catalog->>'version' IS DISTINCT FROM 'queued_development_catalog_v1')
        OR EXISTS(SELECT FROM research_run_job j JOIN research_batch b ON b.id=j.batch_id
          WHERE j.ends_at<>(CASE WHEN j.period='development' THEN b.development_end ELSE b.validation_end END)) THEN
        RAISE EXCEPTION 'Historical queued job calendar is inconsistent';
      END IF;
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='032_complete_actual_periods.sql') AND EXISTS(
      SELECT FROM (VALUES('evaluation_run','evaluation_complete_actual_period'),('evaluation_release','release_complete_actual_period'),
        ('validation_commitment','validation_observed_coverage'),('finalist_commitment','finalist_observed_coverage')) required(table_name,trigger_name)
      WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
        AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
    RAISE EXCEPTION 'Complete actual-period or observed-minute guards are missing';
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='034_calendar_trial_phases.sql') AND NOT EXISTS(
      SELECT FROM pg_trigger WHERE tgrelid='public.strategy_trial'::regclass AND tgname='strategy_trial_phase'
        AND NOT tgisinternal AND tgenabled IN ('O','A')) THEN
    RAISE EXCEPTION 'Prospective configuration trial-phase guard is missing';
  END IF;
  IF to_regclass('public.alpha_idea') IS NULL OR to_regclass('public.strategy_trial') IS NULL
      OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgname='alpha_idea_permanent' AND NOT tgisinternal) THEN
    RAISE EXCEPTION 'Permanent strategy memory or its protection is missing';
  END IF;
  -- Older foundation snapshots can predate evaluation. If the migration was
  -- present, its immutable evidence and retry protections must survive restore.
  IF EXISTS(SELECT FROM schema_migration WHERE name='013_private_evaluation.sql') THEN
    IF EXISTS(SELECT FROM (VALUES
        ('evaluation_run','evaluation_run_guard'),('evaluation_run','evaluation_run_permanent'),
        ('evaluation_attempt','evaluation_attempt_guard'),('evaluation_attempt','evaluation_attempt_permanent'),
        ('evaluation_release','evaluation_release_guard'),('evaluation_release','evaluation_release_consumed'),
        ('evaluation_release','evaluation_release_permanent'),('evaluation_artifact','evaluation_artifact_guard'),
        ('evaluation_artifact','evaluation_artifact_identity'),('evaluation_artifact','evaluation_artifact_permanent'))
        required(table_name,trigger_name) WHERE NOT EXISTS(SELECT FROM pg_trigger t
          WHERE t.tgrelid=to_regclass('public.'||required.table_name)
            AND t.tgname=required.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.evaluation_once')
            AND indisunique AND indisvalid AND indpred IS NOT NULL) THEN
      RAISE EXCEPTION 'Evaluation immutability or once-only guards are missing';
    END IF;
    IF EXISTS(SELECT FROM evaluation_release p JOIN evaluation_run r ON r.id=p.run_id
        JOIN evaluation_attempt t ON t.id=p.attempt_id
        WHERE t.run_id<>r.id OR t.state<>'completed' OR r.dataset_hash IS NULL
          OR p.source_hash<>r.source_hash OR p.source_hash IS DISTINCT FROM t.result->>'source_hash'
          OR p.outcome IS DISTINCT FROM t.result->>'outcome' OR p.summary IS DISTINCT FROM t.result->'summary'
          OR NOT EXISTS(SELECT FROM research_disclosure d WHERE d.kind='released_evaluation'
            AND (d.commitment_id=r.finalist_id OR d.validation_id=r.validation_id)))
        OR EXISTS(SELECT FROM evaluation_artifact a JOIN evaluation_release p ON p.run_id=a.run_id
          JOIN evaluation_run r ON r.id=p.run_id JOIN evaluation_attempt t ON t.id=p.attempt_id
          WHERE a.relative_path<>'research/evaluations/'||r.id::text||'/'||a.name
            OR a.sha256 IS DISTINCT FROM (r.inputs||t.outputs)->a.name->>'sha256'
            OR a.byte_size IS DISTINCT FROM ((r.inputs||t.outputs)->a.name->>'byte_size')::bigint) THEN
      RAISE EXCEPTION 'Restored evaluation identity or disclosure is inconsistent';
    END IF;
    IF EXISTS(SELECT FROM schema_migration WHERE name='014_evaluation_cache_presence.sql') AND
        NOT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public'
          AND table_name='evaluation_artifact' AND column_name='private_pruned_at') THEN
      RAISE EXCEPTION 'Evaluation cache-presence metadata is missing';
    END IF;
  END IF;
END $$;
SELECT 'isolated_restore_ok' AS result, count(*) AS market_count FROM market;
SELECT 'permanent_library_restored' AS result,
    (SELECT count(*) FROM alpha_idea) AS ideas,
    (SELECT count(*) FROM strategy_variant) AS variants,
    (SELECT count(*) FROM strategy_trial) AS trials,
    (SELECT count(*) FROM strategy_review) AS reviews;
SQL
/opt/peritus/app/.venv/bin/python - "$peritus_dump" <<'PY'
import hashlib,json,os,sys
from pathlib import Path
from peritus.settings import load_settings
from peritus.operations.cos import put_verified
path=Path(sys.argv[1]).with_suffix('.json')
manifest=json.loads(path.read_text())
manifest['restore_tested']=True
temporary=path.with_suffix('.tmp-json')
descriptor=os.open(temporary,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
with os.fdopen(descriptor,'w') as out:
 out.write(json.dumps(manifest)+'\n')
 out.flush(); os.fsync(out.fileno())
os.chown(temporary,path.stat().st_uid,path.stat().st_gid)
os.replace(temporary,path)
if manifest.get('remote_verified') and manifest.get('remote_manifest_key'):
 settings=load_settings(Path('/etc/peritus/backup.env'))
 payload=path.read_bytes()
 put_verified(settings,manifest['remote_manifest_key'],payload,hashlib.sha256(payload).hexdigest())
PY
echo 'Checksum and isolated database restore passed. Production data was not changed.'
