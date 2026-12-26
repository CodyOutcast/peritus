#!/usr/bin/env bash
set -euo pipefail
# Restores into one disposable, signing-free database. Never restores over peritus.
if [[ $EUID -ne 0 ]]; then
  echo 'Run as root.' >&2
  exit 2
fi
# The existing test lock is owned by ubuntu; privileged O_CREAT opens can be
# refused by protected_regular. Keep an ubuntu-held flock alive for this entire
# root restore, without a bypass flag or changing lock ownership/permissions.
coproc PERITUS_TEST_LOCK {
  runuser -u ubuntu -- flock /tmp/peritus-test.lock bash -c 'printf "locked\n"; read -r release'
}
peritus_lock_pid=$PERITUS_TEST_LOCK_PID
peritus_lock_input=${PERITUS_TEST_LOCK[1]}
peritus_lock_output=${PERITUS_TEST_LOCK[0]}
read -r peritus_lock_ready <&"$peritus_lock_output"
[[ $peritus_lock_ready == locked ]]
peritus_unlock() {
  printf 'release\n' >&"$peritus_lock_input" || true
  wait "$peritus_lock_pid" || true
}
trap peritus_unlock EXIT
peritus_dump=$(python3 - <<'PY'
from pathlib import Path
import hashlib,json
paths=[path for path in Path('/var/lib/peritus/backups').glob('peritus-*.dump')
       if path.with_suffix('.json').is_file()
       and json.loads(path.with_suffix('.json').read_text()).get('remote_verified') is True]
if not paths:
 raise SystemExit('No dump exists')
path=max(paths,key=lambda entry:entry.stat().st_mtime_ns)
manifest=json.loads(path.with_suffix('.json').read_text())
assert manifest['file']==path.name and manifest['size']==path.stat().st_size, 'Backup manifest identity mismatch'
with path.open('rb') as source:
 assert hashlib.file_digest(source,'sha256').hexdigest()==manifest['sha256'], 'Backup checksum mismatch'
print(path)
PY
)
if [[ $(runuser -u postgres -- psql -XAt -d postgres -c "SELECT count(*) FROM pg_database WHERE datname='peritus_test'") == 0 ]]; then
  runuser -u postgres -- createdb --owner=ubuntu peritus_test
fi
[[ $(runuser -u postgres -- psql -XAt -d peritus_test -c 'SELECT current_database()') == peritus_test ]]
# A --no-privileges restore recreates functions with default ACLs. Keep other
# local identities outside this disposable DB throughout the inspection.
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d postgres -c 'REVOKE CONNECT ON DATABASE peritus_test FROM PUBLIC'
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d peritus_test -c 'DROP SCHEMA IF EXISTS public CASCADE'
peritus_dump_has_public=$(python3 - "$peritus_dump" <<'PY'
import subprocess,sys
catalog=subprocess.run(['pg_restore','--list',sys.argv[1]],capture_output=True,text=True,check=True).stdout
print('yes' if any(' SCHEMA - public ' in line for line in catalog.splitlines()) else 'no')
PY
)
if [[ $peritus_dump_has_public == no ]]; then
  runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d peritus_test -c 'CREATE SCHEMA public AUTHORIZATION ubuntu'
fi
runuser -u postgres -- pg_restore --exit-on-error --no-owner --no-privileges --dbname=peritus_test "$peritus_dump"
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d peritus_test <<'SQL'
-- Frozen JSON intervals use UTC. Database/session defaults may differ after
-- restore; compare the original instants in their canonical timezone.
SET TIME ZONE 'UTC';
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
  -- shadow_balance_binary_order_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='105_shadow_balance_binary_order.sql') THEN
    IF position('ORDER BY asset COLLATE "C",account COLLATE "C"' IN
        pg_get_functiondef('public.shadow_v2_post(jsonb,jsonb)'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Restored shadow balance ordering must be canonical and locale independent';
    END IF;
  END IF;
  -- shadow_balance_binary_order_restore_v1_end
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
  IF EXISTS(SELECT FROM schema_migration WHERE name='051_shadow_prospective_events.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('shadow_event_prospective'),('shadow_target_receipt')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='shadow_event'::regclass
          AND tgname=required.name AND NOT tgisinternal AND tgenabled IN ('O','A')))
        OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='shadow_event'::regclass AND tgname='shadow_target_receipt'
          AND tgdeferrable AND tginitdeferred) THEN
      RAISE EXCEPTION 'Prospective shadow event guards are missing';
    END IF;
    IF EXISTS(SELECT FROM shadow_event e JOIN shadow_session s ON s.book_id=e.book_id
        WHERE e.command->>'kind' IN ('cash_flow','modeled_failure')
          OR (e.command->>'kind'='target' AND NOT EXISTS(SELECT FROM shadow_decision d WHERE d.target_event_id=e.id))
          OR (e.command->>'kind' IN ('shadow_buy','shadow_sell') AND e.command->'quote'->>'origin' IS DISTINCT FROM 'jupiter_build')
          OR (e.command->>'kind'='mark' AND EXISTS(SELECT FROM jsonb_array_elements(e.command->'quotes') q
            WHERE q->'quote'<>'null'::jsonb AND q->'quote'->>'origin' IS DISTINCT FROM 'jupiter_build'))) THEN
      RAISE EXCEPTION 'Restored prospective shadow cannot mix fixture events or unbound targets';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='055_shadow_publication.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('shadow_publication','shadow_publication_guard'),('shadow_publication','shadow_publication_permanent'),
        ('shadow_publication','shadow_publication_consumed'),('shadow_artifact','shadow_artifact_guard'),
        ('shadow_artifact','shadow_artifact_permanent'),('shadow_decision','shadow_decision_published')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.table_name)
          AND tgname=required.trigger_name AND NOT tgisinternal AND tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Shadow publication or transport guards are missing';
    END IF;
    IF EXISTS(SELECT FROM shadow_publication p JOIN shadow_book b ON b.id=p.book_id JOIN finalist_commitment c ON c.id=p.finalist_id
        LEFT JOIN shadow_event e ON e.book_id=p.book_id AND e.sequence=p.sequence
        WHERE p.as_of<c.ends_at OR p.head_hash IS DISTINCT FROM CASE WHEN p.sequence=0 THEN b.book_hash ELSE e.event_hash END
          OR p.report->>'head_hash' IS DISTINCT FROM p.head_hash OR p.report->>'book_hash' IS DISTINCT FROM b.book_hash
          OR p.report->>'source_hash' IS DISTINCT FROM b.manifest->>'source_hash'
          OR p.report->>'config_hash' IS DISTINCT FROM b.manifest->>'config_hash'
          OR p.files->'source.tar.gz'->>'sha256' IS DISTINCT FROM b.manifest->>'source_hash'
          OR p.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'numeric_gate'->'execution_accepted' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'numeric_gate'->'operational_ok' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'numeric_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'numeric_gate'->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'summary'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'summary'->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'summary'->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
          OR p.report->'summary'->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR NOT EXISTS(SELECT FROM research_disclosure d WHERE d.kind='released_shadow' AND d.commitment_id=c.id
            AND d.begins_at=c.begins_at AND d.ends_at=c.ends_at))
      OR EXISTS(SELECT FROM shadow_artifact a JOIN shadow_publication p ON p.book_id=a.book_id
        WHERE a.sha256 IS DISTINCT FROM p.files->a.name->>'sha256'
          OR a.byte_size IS DISTINCT FROM (p.files->a.name->>'byte_size')::bigint
          OR a.relative_path<>'evaluation/shadow/'||a.book_id||'/'||a.name
          OR a.stage_path<>'job-archive/objects/'||a.sha256
          OR (a.remote_key IS NULL)<>(a.verified_remote_at IS NULL)
          OR (a.remote_key IS NOT NULL AND a.remote_key<>'peritus/research/job-objects/'||a.sha256)) THEN
      RAISE EXCEPTION 'Restored original shadow publication, disclosure or artifact identity is inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='058_supplied_history.sql') THEN
    IF (SELECT count(*) FROM pg_trigger WHERE tgname IN (
        'historical_export_permanent','historical_export_guard','historical_artifact_permanent','historical_artifact_guard')
        AND tgenabled='O')<>4 THEN RAISE EXCEPTION 'Historical export guards missing/disabled'; END IF;
    IF EXISTS(SELECT FROM historical_export p WHERE
        p.report->>'scope' IS DISTINCT FROM 'supplied_exposed_development'
        OR p.report->'capture_seven_day_gate' IS DISTINCT FROM 'false'::jsonb
        OR p.report->'native_sol_seven_day_gate' IS DISTINCT FROM 'false'::jsonb
        OR p.report->'execution_ready' IS DISTINCT FROM 'false'::jsonb
        OR p.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
        OR p.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR p.report->'supplied_history'->>'export_sha256' IS DISTINCT FROM p.export_hash
        OR p.report->'supplied_history'->'provenance'->>'license_sha256' IS DISTINCT FROM p.license_hash
        OR p.report->'supplied_history'->'provenance'->>'chain_evidence_review_sha256' IS DISTINCT FROM p.chain_review_hash
        OR p.files->'export.tar.gz'->>'sha256' IS DISTINCT FROM p.export_hash
        OR p.files->'source.tar.gz'->>'sha256' IS DISTINCT FROM p.source_hash
        OR (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(p.files) key) IS DISTINCT FROM
          ARRAY['acceptance.json','export.tar.gz','manifest.json','request.json','rounds.jsonl.gz','source.tar.gz']::text[]
        OR NOT EXISTS(SELECT FROM research_disclosure d WHERE d.kind='development_catalog'
            AND d.begins_at=p.begins_at AND d.ends_at=p.ends_at))
      OR EXISTS(SELECT FROM historical_artifact a JOIN historical_export p ON p.export_hash=a.export_hash WHERE
        p.files->a.name IS NULL OR p.files->a.name->>'sha256' IS DISTINCT FROM a.sha256
        OR (p.files->a.name->>'byte_size')::bigint IS DISTINCT FROM a.byte_size
        OR a.relative_path<>'evaluation/history/'||a.export_hash||'/'||a.name
        OR a.stage_path<>'job-archive/objects/'||a.sha256
        OR (a.remote_key IS NULL)<>(a.verified_remote_at IS NULL)
        OR (a.remote_key IS NOT NULL AND a.remote_key<>'peritus/research/job-objects/'||a.sha256)) THEN
      RAISE EXCEPTION 'Historical export original provenance, packet, authority or delivery mismatch';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='063_graph_model_admission.sql') THEN
    IF (SELECT max(v) FROM checkpoint_migrations)<>9 OR
      (SELECT count(*) FROM checkpoint_migrations)<>10 OR
      (SELECT count(*) FROM pg_trigger WHERE tgname IN ('research_graph_task_guard','research_graph_task_permanent',
       'checkpoint_guard','checkpoint_blob_guard','checkpoint_write_guard','graph_tool_publication_guard',
       'research_web_guard','research_web_permanent','graph_model_admission','graph_paid_admission') AND tgenabled='O')<>10 THEN
      RAISE EXCEPTION 'Graph/checkpoint/web guards or pinned schema missing';
    END IF;
    IF (SELECT count(*) FROM research_graph_task WHERE state='active')>1
      OR EXISTS(SELECT FROM research_graph_task t WHERE
       t.manifest->>'source_hash' IS DISTINCT FROM t.source_hash
       OR t.manifest->>'idea_id' IS DISTINCT FROM t.idea_id::text
       OR t.manifest->>'version' IS DISTINCT FROM 'bounded_research_graph_v1'
       OR t.manifest->'maximum_decisions' IS DISTINCT FROM '8'::jsonb
       OR t.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
       OR t.manifest->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
       OR (t.state='active')<>(t.finished_at IS NULL)
       OR (t.state='active')<>(t.result IS NULL)
       OR (t.state<>'active' AND (t.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
         OR t.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
         OR t.result->>'scope' IS DISTINCT FROM 'untrusted_research_task'))
       OR (t.state='completed' AND NOT EXISTS(SELECT FROM research_note n
           WHERE n.id=(t.result->>'note_id')::uuid AND n.idea_id=t.idea_id)))
      OR EXISTS(SELECT FROM checkpoints WHERE checkpoint_ns<>'' OR octet_length(checkpoint::text)>65536)
      OR EXISTS(SELECT FROM checkpoint_blobs WHERE type NOT IN ('json','empty') OR octet_length(blob)>65536)
      OR EXISTS(SELECT FROM checkpoint_writes WHERE type<>'json' OR octet_length(blob)>65536)
      OR EXISTS(SELECT FROM research_web_operation w WHERE w.attempts>3 OR (w.state='completed' AND (
        encode(sha256(w.response),'hex') IS DISTINCT FROM w.response_hash
        OR w.result->>'response_sha256' IS DISTINCT FROM w.response_hash
        OR w.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR w.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
        OR w.result->>'scope' IS DISTINCT FROM 'untrusted_web_evidence')))
      OR EXISTS(SELECT FROM model_operation WHERE (graph_task_id IS NULL)<>(graph_decision IS NULL)) THEN
      RAISE EXCEPTION 'Graph task, checkpoint, source or model identity mismatch';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='065_strategy_releases.sql') THEN
    IF (SELECT count(*) FROM pg_trigger WHERE tgname IN ('strategy_qualification_guard','strategy_qualification_permanent',
       'shadow_execution_acceptance_guard','shadow_execution_acceptance_permanent','strategy_release_guard','strategy_release_permanent')
       AND tgenabled='O')<>6 THEN RAISE EXCEPTION 'Qualification/release guards missing or disabled'; END IF;
    IF EXISTS(SELECT FROM shadow_execution_acceptance a JOIN shadow_publication p ON p.book_id=a.book_id WHERE
      a.source_hash IS DISTINCT FROM p.report->>'source_hash' OR a.config_hash IS DISTINCT FROM p.report->>'config_hash'
      OR a.shadow_report_hash<>p.report_hash OR a.outcome NOT IN ('insufficient_evidence','rejected','accepted')
      OR a.evidence->>'outcome' IS DISTINCT FROM a.outcome
      OR a.evidence->'execution_accepted' IS DISTINCT FROM to_jsonb(a.outcome='accepted')
      OR jsonb_typeof(a.evidence->'operational_ok') IS DISTINCT FROM 'boolean'
      OR (a.outcome='accepted' AND (a.evidence->'operational_ok' IS DISTINCT FROM 'true'::jsonb
        OR p.report->'coverage_complete' IS DISTINCT FROM 'true'::jsonb))
      OR a.evidence->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR a.evidence->'trading_authorized' IS DISTINCT FROM 'false'::jsonb)
      OR EXISTS(SELECT FROM strategy_qualification q JOIN shadow_publication p ON p.book_id=q.book_id
       JOIN finalist_commitment f ON f.id=p.finalist_id JOIN research_batch b ON b.id=f.batch_id WHERE
       q.finalist_id<>f.id OR q.variant_id<>f.variant_id OR q.batch_id<>b.id OR q.source_hash<>f.source_hash
       OR q.config_hash<>f.config_hash OR q.policy_hash<>b.policy_hash OR q.shadow_report_hash<>p.report_hash
       OR q.evidence->'shadow' IS DISTINCT FROM p.report OR q.evidence->'policy' IS DISTINCT FROM b.policy
       OR q.report->>'evidence_hash' IS DISTINCT FROM q.evidence_hash
       OR q.report->'qualification_eligible' IS DISTINCT FROM to_jsonb(q.report->>'outcome'='qualified_for_proposal')
       OR q.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
       OR q.report->'activation_required' IS DISTINCT FROM 'true'::jsonb
       OR q.report->>'outcome' NOT IN ('insufficient_evidence','rejected','qualified_for_proposal')
       OR (q.report->'qualification_eligible'='true'::jsonb AND NOT EXISTS(SELECT FROM shadow_execution_acceptance a
         WHERE a.book_id=q.book_id AND a.outcome='accepted' AND a.evidence->'operational_ok'='true'::jsonb
           AND q.evidence->'execution'=a.evidence||jsonb_build_object('id',a.id::text,'original_evidence_verified',true))))
      OR EXISTS(SELECT FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id WHERE
       q.report->'qualification_eligible' IS DISTINCT FROM 'true'::jsonb
       OR r.qualification_hash<>q.report_hash OR r.manifest->'qualification' IS DISTINCT FROM q.report
       OR r.manifest->'original_evidence' IS DISTINCT FROM q.evidence
       OR r.manifest->'release_eligible' IS DISTINCT FROM 'true'::jsonb
       OR r.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
       OR r.manifest->'operator_activation_required' IS DISTINCT FROM 'true'::jsonb) THEN
      RAISE EXCEPTION 'Original qualification/execution/release identity or authority mismatch';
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
              OR j.begins_at<>(CASE WHEN j.period='revalidation' THEN j.ends_at-interval '7 days' ELSE b.starts_at END)
              OR j.ready_at<>j.ends_at+interval '2 minutes' OR j.source_path<>'research/requests/'||j.source_hash||'/source.tar.gz'
              OR v.legacy
              OR (v.config->>'cost_model' IS DISTINCT FROM 'native_sol_rank_budget_v2'
                AND ((EXISTS(SELECT FROM schema_migration WHERE name='134_edge_screen_jobs.sql')
                  AND v.config->>'kind'='factor_screen' AND j.period='development'
                  AND v.config->>'cost_model'='independent_native_round_trips_v1'
                  AND v.config->'edge_costs'->>'version'='independent_native_round_trips_v1'
                  AND v.config->'opportunity_policy'->>'version'='executable_opportunity_v1') IS NOT TRUE))
              OR (EXISTS(SELECT FROM schema_migration WHERE name='134_edge_screen_jobs.sql')
                AND v.config->>'kind'='factor_screen' AND (j.period<>'development'
                  OR v.config->>'cost_model' IS DISTINCT FROM 'independent_native_round_trips_v1'))
              OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=j.batch_id AND variant_id=j.variant_id)
              OR (j.state='completed' AND j.run_id IS NULL) OR ((j.state='technical_failure')<>(j.error_code IS NOT NULL))
              OR (j.run_id IS NOT NULL AND (r.variant_id IS DISTINCT FROM j.variant_id OR r.batch_id IS DISTINCT FROM j.batch_id
                OR r.config_hash<>j.config_hash OR r.source_hash<>j.source_hash OR (j.state='completed' AND r.state<>'completed')))) THEN
      RAISE EXCEPTION 'Restored research tool identity, source or authority is inconsistent';
    END IF;
    IF EXISTS(SELECT FROM research_note n JOIN research_tool_call c ON c.id=n.tool_call_id
      WHERE (n.kind<>'hypothesis_card' OR NOT EXISTS(SELECT FROM schema_migration WHERE name='080_shared_research_memory.sql')) AND (c.action<>'record_note'
        OR c.request->>'idea_id' IS DISTINCT FROM n.idea_id::text OR c.request->>'variant_id' IS DISTINCT FROM n.variant_id::text
        OR c.request->>'run_id' IS DISTINCT FROM n.run_id::text OR c.request->>'kind' IS DISTINCT FROM n.kind
        OR c.request->>'text' IS DISTINCT FROM n.text OR c.result->'data'->>'note_id' IS DISTINCT FROM n.id::text))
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
        coalesce(a.catalog->>'version','') NOT IN ('queued_development_catalog_v1','queued_development_catalog_v2','queued_revalidation_catalog_v1') OR a.catalog->>'job_id' IS DISTINCT FROM j.id::text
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
  -- restore_execution_defaults_v1_begin
  -- Earlier foundation snapshots have no funded authority. Later originals
  -- retain their permanent authority chain in this isolated, inaccessible DB;
  -- rewriting the restored root would destroy evidence, not isolate a signer.
  IF NOT EXISTS(SELECT FROM schema_migration WHERE name='079_execution_activation.sql')
    AND NOT EXISTS(SELECT FROM control WHERE singleton AND execution_mode='disabled' AND authorized_capital=0) THEN
    RAISE EXCEPTION 'Restore is not a signing-disabled foundation snapshot';
  END IF;
  -- restore_execution_defaults_v1_end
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
  IF EXISTS(SELECT FROM schema_migration WHERE name='136_native_round_identity_projection.sql') THEN
    -- The projection is disposable. A restored guard epoch is never assumed
    -- current; original identity calculation remains the authoritative fallback.
    IF public.native_round_identity_guard_epoch_v1() IS NULL
      OR (SELECT count(*) FROM native_round_identity_mutation WHERE singleton)<>1
      OR EXISTS(SELECT FROM (
        SELECT round_id FROM native_round_identity_projection ORDER BY round_id LIMIT 32
      ) r WHERE public.collection_round_identity(r.round_id)
        IS DISTINCT FROM public.collection_round_identity_exact_v1(r.round_id)) THEN
      RAISE EXCEPTION 'Native round projection guards or exact identity fallback are inconsistent';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='031_prospective_research_calendar.sql') THEN
    IF EXISTS(SELECT FROM research_run_job j JOIN research_batch b ON b.id=j.batch_id WHERE
        j.ends_at IS DISTINCT FROM (CASE WHEN j.period='revalidation' THEN j.ends_at
          ELSE (research_evidence_windows(b.id,j.period)->-1->>'ends_at')::timestamptz END))
      OR EXISTS(SELECT FROM research_job_assignment a JOIN research_run_job j ON j.id=a.job_id
        JOIN research_batch b ON b.id=j.batch_id WHERE a.catalog->>'version' IS DISTINCT FROM
          CASE WHEN j.period='revalidation' THEN 'queued_revalidation_catalog_v1' WHEN b.calendar_version='prospective_v2' THEN 'queued_development_catalog_v2' ELSE 'queued_development_catalog_v1' END
        OR (b.calendar_version='prospective_v2' AND j.period<>'revalidation' AND a.catalog->'evidence_windows' IS DISTINCT FROM
          (CASE WHEN j.period='revalidation' THEN NULL ELSE research_evidence_windows(b.id,j.period) END))) THEN
      RAISE EXCEPTION 'Restored actual job/calendar intervals are inconsistent';
    END IF;
    IF to_regprocedure('public.research_evidence_windows(uuid,text)') IS NULL OR NOT EXISTS(
        SELECT FROM pg_trigger WHERE tgrelid='public.evaluation_run'::regclass AND tgname='evaluation_actual_calendar'
          AND NOT tgisinternal AND tgenabled IN ('O','A')) THEN
      RAISE EXCEPTION 'Actual research calendar guards are missing';
    END IF;
    IF EXISTS(SELECT FROM validation_commitment c JOIN research_batch b ON b.id=c.batch_id
        WHERE b.calendar_version='prospective_v2' AND (c.begins_at<b.development_end OR (c.ends_at<>c.begins_at+interval '7 days' AND NOT EXISTS(SELECT FROM schema_migration WHERE name='128_eligible_day_historical_program.sql'))
          OR ((to_jsonb(b)->>'program_id') IS NULL AND c.committed_at>=c.begins_at) OR c.begins_at<>(date_trunc('day',c.begins_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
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
  -- execution_journal_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='066_execution_journal.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_intent','execution_intent_permanent'),
        ('execution_intent','execution_intent_guard'),('execution_journal','execution_journal_permanent'),
        ('execution_journal','execution_journal_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||required.table_name)
          AND t.tgname=required.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_one_active_wallet')
        AND indisunique AND indisvalid AND indpred IS NOT NULL) THEN
      RAISE EXCEPTION 'Disabled execution journal guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_intent r WHERE r.trading_authorized
        OR r.sequence<>(SELECT count(*) FROM execution_journal e WHERE e.intent_id=r.id)
        OR r.head_hash<>coalesce((SELECT event_hash FROM execution_journal e WHERE e.intent_id=r.id ORDER BY sequence DESC LIMIT 1),r.intent_hash)
        OR r.phase<>coalesce((SELECT payload->'projection'->>'phase' FROM execution_journal e WHERE e.intent_id=r.id ORDER BY sequence DESC LIMIT 1),'reserved'))
      OR EXISTS(SELECT FROM execution_journal e JOIN execution_intent r ON r.id=e.intent_id
        LEFT JOIN execution_journal prev ON prev.intent_id=e.intent_id AND prev.sequence=e.sequence-1
        WHERE e.previous_hash<>CASE WHEN e.sequence=1 THEN r.intent_hash ELSE coalesce(prev.event_hash,'') END
          OR e.canonical_payload::jsonb IS DISTINCT FROM e.payload
          OR e.event_hash<>encode(sha256(convert_to(e.previous_hash||E'\n'||e.canonical_payload,'UTF8')),'hex')
          OR e.payload->'projection'->'tradingAuthorized' IS DISTINCT FROM 'false'::jsonb) THEN
      RAISE EXCEPTION 'Disabled execution journal chain or authority is inconsistent';
    END IF;
  END IF;
  -- execution_journal_restore_v1_end
  -- original_chain_observation_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='095_original_chain_observations.sql') THEN
    IF (SELECT count(*) FROM pg_trigger WHERE tgrelid='execution_chain_observation'::regclass
        AND tgname IN ('execution_chain_observation_permanent','execution_chain_observation_guard')
        AND NOT tgisinternal AND tgenabled IN ('O','A'))<>2
      OR position('actual_wallet_receipt_v2' IN pg_get_functiondef('guard_execution_wallet_receipt()'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Original chain observation or receipt reader guard missing';END IF;
    IF EXISTS(SELECT FROM execution_chain_observation o WHERE execution_chain_observation_valid(o) IS NOT TRUE)
      OR EXISTS(SELECT FROM execution_wallet_receipt r WHERE r.receipt->>'version' IS NULL
        OR r.receipt->>'version' NOT IN ('actual_wallet_receipt_v1','actual_wallet_receipt_v2')) THEN
      RAISE EXCEPTION 'Original chain observation proof or receipt version mismatch';END IF;
  END IF;
  -- original_chain_observation_restore_v1_end
  -- original_unlanded_expiry_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='096_original_unlanded_expiry.sql') THEN
    IF position('original_chain_expiry_v1' IN pg_get_functiondef('execution_chain_observation_valid(execution_chain_observation)'::regprocedure))=0
      OR position('::int>0' IN pg_get_functiondef('guard_execution_risk_event()'::regprocedure))=0
      OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='execution_chain_observation'::regclass
        AND conname='execution_chain_observation_action_check' AND convalidated AND position('expired' IN pg_get_constraintdef(oid))>0)
      OR EXISTS(SELECT FROM execution_chain_observation o WHERE execution_chain_observation_valid(o) IS NOT TRUE) THEN
      RAISE EXCEPTION 'Original unlanded expiry source, wallet history or terminal proof mismatch';END IF;
  END IF;
  -- original_unlanded_expiry_restore_v1_end
  -- original_held_bank_marks_restore_v2_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='097_original_held_bank_marks.sql') THEN
    IF position('execution_risk_observation_v2' IN pg_get_functiondef('guard_execution_risk_wallet_source()'::regprocedure))=0
      OR position('stable protection deadline' IN pg_get_functiondef('guard_execution_risk_wallet_source()'::regprocedure))=0
      OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_risk_event'::regclass
        AND tgname='execution_risk_wallet_source_guard' AND NOT tgisinternal AND tgenabled IN ('O','A'))
      OR EXISTS(SELECT FROM execution_risk_event e WHERE e.command->>'kind'='observe'
        AND e.command->'observation'->>'wallet_event_id' IS NOT NULL
        AND coalesce(e.command->'observation'->>'version','') NOT IN ('execution_risk_observation_v1','execution_risk_observation_v2')) THEN
      RAISE EXCEPTION 'Original held-bank mark guards or recognized wallet observation contracts missing';END IF;
  END IF;
  -- original_held_bank_marks_restore_v2_end
  -- original_quote_attempt_binding_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='098_original_quote_attempt_binding.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_index WHERE indexrelid='execution_quote_attempt_once'::regclass
        AND indisvalid AND indisready AND indisunique)
      OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='jupiter_build_operation'::regclass
        AND tgname='jupiter_intent_binding_guard' AND NOT tgisinternal AND tgenabled IN ('O','A'))
      OR NOT EXISTS(SELECT FROM pg_proc WHERE oid='guard_jupiter_operation()'::regprocedure
        AND prosecdef AND proconfig @> ARRAY['search_path=pg_catalog, public'])
      OR position('original_chain_expiry_v2' IN pg_get_functiondef('execution_chain_observation_valid(execution_chain_observation)'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Original quote-attempt binding, private source or current expiry guard missing';END IF;
    IF EXISTS(SELECT FROM jupiter_build_operation q LEFT JOIN execution_intent i ON i.id=q.bound_intent_id
        LEFT JOIN strategy_release r ON r.id=(i.intent->>'release')::uuid WHERE q.bound_intent_id IS NOT NULL AND (
          i.id IS NULL OR q.bound_attempt IS NULL OR q.bound_attempt NOT BETWEEN 0 AND 2
          OR (q.bound_attempt=0 AND q.order_id IS DISTINCT FROM i.id) OR (q.bound_attempt>0 AND q.order_id=i.id)
          OR q.wallet IS DISTINCT FROM i.wallet OR q.side IS DISTINCT FROM i.intent->>'side'
          OR q.mint IS DISTINCT FROM i.intent->>'mint' OR q.amount IS DISTINCT FROM (i.intent->>'amount')::numeric
          OR q.minimum_output IS DISTINCT FROM (i.intent->>'minimumOutput')::numeric
          OR q.source_hash IS DISTINCT FROM r.source_hash OR q.config_hash IS DISTINCT FROM r.config_hash
          OR q.variant_id IS DISTINCT FROM r.variant_id
          OR q.source_run_id::text IS DISTINCT FROM r.manifest->'source_artifact'->>'run_id'))
      OR EXISTS(SELECT FROM execution_signing s WHERE execution_signing_valid(s) IS NOT TRUE)
      OR EXISTS(SELECT FROM execution_chain_observation o WHERE execution_chain_observation_valid(o) IS NOT TRUE) THEN
      RAISE EXCEPTION 'Original quote-attempt, signing or expiry lineage mismatch';END IF;
  END IF;
  -- original_quote_attempt_binding_restore_v1_end
  -- original_sender_attempt_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='094_original_sender_attempts.sql') THEN
    IF (SELECT count(*) FROM pg_trigger WHERE tgrelid='execution_sender_attempt'::regclass
        AND tgname IN ('execution_sender_attempt_permanent','execution_sender_attempt_guard')
        AND NOT tgisinternal AND tgenabled IN ('O','A'))<>2
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid='execution_sender_attempt_intent_id_attempt_send_key'::regclass
        AND indisvalid AND indisready AND indisunique)
      OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_journal'::regclass AND tgname='execution_sender_settlement_guard'
        AND NOT tgisinternal AND tgenabled IN ('O','A')) THEN
      RAISE EXCEPTION 'Original Sender attempt guards missing';END IF;
    IF EXISTS(SELECT FROM execution_sender_attempt a WHERE execution_sender_attempt_valid(a) IS NOT TRUE) THEN
      RAISE EXCEPTION 'Original Sender request or outcome proof mismatch';END IF;
  END IF;
  -- original_sender_attempt_restore_v1_end
  -- original_sender_tip_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='093_original_sender_tip.sql') THEN
    IF NOT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public'
        AND table_name='jupiter_build_operation' AND column_name='sender_tip_lamports' AND is_nullable='NO') THEN
      RAISE EXCEPTION 'Original Sender tip amount column or bounds are inconsistent';
    END IF;
    IF EXISTS(SELECT FROM jupiter_build_operation WHERE sender_tip_lamports<>trunc(sender_tip_lamports)
        OR (sender_tip_lamports<>0 AND sender_tip_lamports NOT BETWEEN 5000 AND 100000000)) THEN
      RAISE EXCEPTION 'Original Sender tip amount column or bounds are inconsistent';
    END IF;
  END IF;
  -- original_sender_tip_restore_v1_end
  -- execution_intent_contracts_restore_v2_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='092_execution_intent_buy_ceiling.sql') THEN
    IF position('execution_intent_v2' IN pg_get_functiondef('guard_execution_intent()'::regprocedure))=0
      OR EXISTS(SELECT FROM execution_intent WHERE intent->>'version' IS NULL
        OR intent->>'version' NOT IN ('execution_intent_v1','execution_intent_v2')) THEN
      RAISE EXCEPTION 'Versioned original execution intent contract or reader mismatch';END IF;
  END IF;
  -- execution_intent_contracts_restore_v2_end
  -- execution_wallet_risk_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='067_execution_wallet_risk.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_risk_book','execution_risk_book_permanent'),
        ('execution_risk_book','execution_risk_book_guard'),('execution_risk_event','execution_risk_event_permanent'),
        ('execution_risk_event','execution_risk_event_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||required.table_name)
          AND t.tgname=required.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_risk_original_attempt')
        AND indisunique AND indisvalid AND indpred IS NOT NULL) THEN
      RAISE EXCEPTION 'Wallet lifetime risk guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_risk_book b WHERE b.trading_authorized
        OR b.sequence<>(SELECT count(*) FROM execution_risk_event e WHERE e.wallet=b.wallet)
        OR b.head_hash<>coalesce((SELECT event_hash FROM execution_risk_event e WHERE e.wallet=b.wallet ORDER BY sequence DESC LIMIT 1),b.manifest_hash))
      OR EXISTS(SELECT FROM execution_risk_event e JOIN execution_risk_book b ON b.wallet=e.wallet
        LEFT JOIN execution_risk_event prev ON prev.wallet=e.wallet AND prev.sequence=e.sequence-1
        WHERE e.previous_hash<>CASE WHEN e.sequence=1 THEN b.manifest_hash ELSE coalesce(prev.event_hash,'') END
          OR e.event_hash<>encode(sha256(convert_to(e.canonical_event,'UTF8')),'hex')
          OR e.canonical_event::jsonb->'state' IS DISTINCT FROM e.state
          OR e.canonical_event::jsonb->'command' IS DISTINCT FROM e.command
          OR e.state->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
          OR e.state->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR e.operator_authorized IS DISTINCT FROM (e.command->>'kind'='clear_stop'))
      OR EXISTS(SELECT FROM execution_risk_event e LEFT JOIN execution_journal j ON j.id=e.source_event_id
        LEFT JOIN execution_intent i ON i.id=j.intent_id WHERE e.command->>'kind' IN ('submitted','outcome')
          AND (j.id IS NULL OR i.wallet IS DISTINCT FROM e.wallet OR e.command->>'evidence_hash' IS DISTINCT FROM j.event_hash)) THEN
      RAISE EXCEPTION 'Wallet lifetime risk chain, authority or original order identity is inconsistent';
    END IF;
  END IF;
  -- execution_wallet_risk_restore_v1_end
  -- actual_wallet_ledger_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='074_actual_wallet_ledger.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_wallet_book','execution_wallet_book_permanent'),
        ('execution_wallet_book','execution_wallet_book_guard'),('execution_wallet_receipt','execution_wallet_receipt_permanent'),
        ('execution_wallet_receipt','execution_wallet_receipt_guard'),('execution_wallet_event','execution_wallet_event_permanent'),
        ('execution_wallet_event','execution_wallet_event_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||required.table_name)
          AND t.tgname=required.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_wallet_receipt_applied_once')
        AND indisunique AND indisvalid AND indpred IS NOT NULL) THEN
      RAISE EXCEPTION 'Actual wallet ledger guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_wallet_book b WHERE b.trading_authorized
        OR b.sequence<>(SELECT count(*) FROM execution_wallet_event e WHERE e.wallet=b.wallet)
        OR b.head_hash<>coalesce((SELECT event_hash FROM execution_wallet_event e WHERE e.wallet=b.wallet ORDER BY sequence DESC LIMIT 1),b.manifest_hash))
      OR EXISTS(SELECT FROM execution_wallet_receipt r WHERE r.canonical_result::jsonb IS DISTINCT FROM r.raw_result
        OR r.result_hash<>encode(sha256(convert_to(r.canonical_result,'UTF8')),'hex')
        OR r.receipt->>'signature' IS DISTINCT FROM r.signature OR r.receipt->'slot' IS DISTINCT FROM to_jsonb(r.slot)
        OR r.receipt->>'raw_result_hash' IS DISTINCT FROM r.result_hash
        OR r.receipt->'effects_authorized' IS DISTINCT FROM 'false'::jsonb
        OR r.receipt->'history_complete' IS DISTINCT FROM 'false'::jsonb
        OR r.receipt->'metadata_signature_verified' IS DISTINCT FROM 'false'::jsonb
        OR r.receipt->'wire_signature_verified' IS DISTINCT FROM 'true'::jsonb
        OR r.receipt->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
        OR r.receipt->'trading_authorized' IS DISTINCT FROM 'false'::jsonb)
      OR EXISTS(SELECT FROM execution_wallet_event e JOIN execution_wallet_book b ON b.wallet=e.wallet
        LEFT JOIN execution_wallet_event prev ON prev.wallet=e.wallet AND prev.sequence=e.sequence-1
        WHERE e.previous_hash<>CASE WHEN e.sequence=1 THEN b.manifest_hash ELSE coalesce(prev.event_hash,'') END
          OR e.event_hash<>encode(sha256(convert_to(e.canonical_event,'UTF8')),'hex')
          OR e.canonical_event::jsonb->'state' IS DISTINCT FROM e.state
          OR e.canonical_event::jsonb->'command' IS DISTINCT FROM e.command
          OR e.canonical_event::jsonb->'result' IS DISTINCT FROM e.result
          OR e.canonical_event::jsonb->>'source_event_id' IS DISTINCT FROM e.source_event_id::text
          OR e.state->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
          OR e.state->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR e.state->'history_complete' NOT IN ('false'::jsonb,'true'::jsonb)
          OR e.state->'reconciliation_required' IS DISTINCT FROM to_jsonb(NOT (e.state->>'history_complete')::boolean)
          OR (e.state->'history_complete'='true'::jsonb AND (e.command->>'kind' IS DISTINCT FROM 'reconcile'
            OR NOT EXISTS(SELECT FROM schema_migration WHERE name='075_wallet_reconciliation.sql')
            OR e.result->'reconciliation'->'complete' IS DISTINCT FROM 'true'::jsonb
            OR e.state->'reconciled'->>'proof_hash' IS DISTINCT FROM encode(sha256(convert_to(e.command->>'canonical_proof','UTF8')),'hex'))))
      OR EXISTS(SELECT FROM execution_wallet_event e LEFT JOIN execution_wallet_receipt r
        ON r.id=(e.command->>'receipt_id')::uuid AND r.wallet=e.wallet
        WHERE e.command->>'kind' IN ('apply','finalize','rollback') AND r.id IS NULL)
      OR EXISTS(SELECT FROM execution_wallet_event e LEFT JOIN execution_journal j ON j.id=e.source_event_id
        LEFT JOIN execution_intent i ON i.id=j.intent_id
        LEFT JOIN execution_wallet_receipt r ON r.id=(e.command->>'receipt_id')::uuid
        WHERE e.source_event_id IS NOT NULL AND (i.wallet IS DISTINCT FROM e.wallet
          OR e.command->>'kind' IS DISTINCT FROM 'apply' OR j.payload->'command'->>'kind' IS DISTINCT FROM 'signed'
          OR j.payload->'command'->'wire'->>'wireHash' IS DISTINCT FROM r.receipt->>'wire_hash'
          OR j.payload->'command'->'wire'->>'signatureBase64' IS DISTINCT FROM r.receipt->>'signature_base64')) THEN
      RAISE EXCEPTION 'Actual wallet chain, authority or original identity is inconsistent';
    END IF;
  END IF;
  -- actual_wallet_ledger_restore_v1_end
  -- wallet_reconciliation_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='075_wallet_reconciliation.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_risk_event'::regclass
        AND tgname='execution_risk_wallet_source_guard' AND NOT tgisinternal AND tgenabled IN ('O','A'))
      OR position('canonical_proof' IN pg_get_functiondef('guard_execution_wallet_event()'::regprocedure))=0
      OR position('source_observation' IN pg_get_functiondef('guard_execution_wallet_event()'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Computed wallet reconciliation guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_risk_event r LEFT JOIN execution_wallet_event e
        ON e.id=(r.command->'observation'->>'wallet_event_id')::uuid AND e.wallet=r.wallet
        WHERE r.command->>'kind'='observe' AND r.command->'observation'->>'wallet_event_id' IS NOT NULL
          AND (e.id IS NULL OR e.command->>'kind' IS DISTINCT FROM 'reconcile'
            OR e.state->'history_complete' IS DISTINCT FROM 'true'::jsonb
            OR e.state->'reconciliation_required' IS DISTINCT FROM 'false'::jsonb
            OR r.command->'observation'->>'ledger_head_hash' IS DISTINCT FROM e.event_hash
            OR r.command->'observation'->>'snapshot_hash' IS DISTINCT FROM e.state->'reconciled'->>'proof_hash'
            OR r.command->'observation'->'slot' IS DISTINCT FROM e.result->'reconciliation'->'to_slot'
            OR r.command->'observation'->'complete' IS DISTINCT FROM 'true'::jsonb)) THEN
      RAISE EXCEPTION 'Wallet risk original source is inconsistent';
    END IF;
  END IF;
  -- wallet_reconciliation_restore_v1_end
  -- whole_execution_acceptance_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='076_whole_execution_acceptance.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_semantics_review','execution_semantics_review_permanent'),
        ('execution_semantics_review','execution_semantics_review_guard'),('execution_acceptance','execution_acceptance_permanent'),
        ('execution_acceptance','whole_execution_acceptance_guard'),('execution_final_simulation','final_execution_semantics_guard')) r(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.table_name)
          AND t.tgname=r.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR NOT EXISTS(SELECT FROM pg_attribute WHERE attrelid='execution_final_simulation'::regclass
          AND attname='semantics_review_hash' AND NOT attisdropped) THEN
      RAISE EXCEPTION 'Whole execution owner/original guards are missing';
    END IF;
    IF EXISTS(SELECT FROM execution_semantics_review r WHERE r.canonical_review::jsonb IS DISTINCT FROM r.review
        OR r.hash<>encode(sha256(convert_to(r.canonical_review,'UTF8')),'hex')
        OR r.review->>'source_hash' IS DISTINCT FROM r.source_hash OR r.review->>'verifier_hash' IS DISTINCT FROM r.verifier_hash
        OR r.review->'signing_authorized' IS DISTINCT FROM 'false'::jsonb OR r.review->'trading_authorized' IS DISTINCT FROM 'false'::jsonb)
      OR EXISTS(SELECT FROM execution_acceptance a JOIN execution_final_simulation f ON f.id=a.final_id
        JOIN execution_simulation_attempt m ON m.id=f.measurement_id JOIN execution_account_probe p ON p.id=m.probe_id
        JOIN jupiter_request q ON q.id=p.request_id JOIN jupiter_build_operation o ON o.id=q.operation_id
        JOIN execution_program_probe c ON c.id=a.program_probe_id JOIN execution_semantics_review r ON r.hash=a.review_hash
        WHERE a.canonical_report::jsonb IS DISTINCT FROM a.report
          OR a.report_hash<>encode(sha256(convert_to(a.canonical_report,'UTF8')),'hex')
          OR c.probe_id<>p.id OR c.state<>'completed' OR c.review IS DISTINCT FROM r.review->'program_deployments'
          OR f.semantics_review_hash IS DISTINCT FROM r.hash OR r.source_hash<>o.source_hash
          OR a.report->>'diagnostic_hash' IS DISTINCT FROM f.diagnostic_hash
          OR a.report->>'candidate_hash' IS DISTINCT FROM f.candidate_hash
          OR a.report->>'build_hash' IS DISTINCT FROM q.evidence_hash
          OR a.report->>'core_hash' IS DISTINCT FROM p.packet_hash
          OR a.report->>'owner_review_hash' IS DISTINCT FROM r.hash
          OR a.report->>'verifier_hash' IS DISTINCT FROM r.verifier_hash
          OR a.report->'technically_verified' IS DISTINCT FROM to_jsonb(a.report->>'outcome'='technically_verified')
          OR a.report->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
          OR a.report->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
          OR a.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR (a.report->'technically_verified'='true'::jsonb AND (r.created_at>q.started_at
            OR f.state<>'completed' OR a.report->'pending' IS DISTINCT FROM '[]'::jsonb
            OR a.report->'violations' IS DISTINCT FROM '[]'::jsonb
            OR a.created_at>(a.report->>'valid_until')::timestamptz
            OR EXISTS(SELECT FROM execution_semantics_review later WHERE later.source_hash=r.source_hash
              AND later.revision>r.revision AND later.created_at<a.created_at)))) THEN
      RAISE EXCEPTION 'Whole execution owner review or original effect receipt is inconsistent';
    END IF;
  END IF;
  -- whole_execution_acceptance_restore_v1_end
  -- accepted_shadow_execution_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='077_accepted_shadow_execution.sql') THEN
    IF to_regprocedure('public.shadow_original_quotes(uuid,bigint)') IS NULL
      OR to_regprocedure('public.shadow_technical_quotes_verified(uuid,bigint)') IS NULL THEN
      RAISE EXCEPTION 'Accepted shadow original-quote readers missing';
    END IF;
    IF EXISTS(SELECT FROM shadow_execution_acceptance a JOIN shadow_publication p ON p.book_id=a.book_id
      WHERE a.outcome='accepted' AND (a.evidence->>'version' IS DISTINCT FROM 'shadow_execution_assessment_v2'
        OR a.evidence->'operational_ok' IS DISTINCT FROM 'true'::jsonb
        OR shadow_technical_quotes_verified(a.book_id,p.sequence) IS NOT TRUE
        OR (SELECT count(*) FROM shadow_original_quotes(a.book_id,p.sequence))=0)) THEN
      RAISE EXCEPTION 'Accepted shadow original receipt, clock, source or cost mismatch';
    END IF;
  END IF;
  -- accepted_shadow_execution_restore_v1_end
  -- original_wallet_marks_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='078_original_wallet_marks.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_risk_event'::regclass
      AND tgname='execution_risk_wallet_source_guard' AND NOT tgisinternal AND tgenabled IN ('O','A')) THEN
      RAISE EXCEPTION 'Original wallet mark guards missing'; END IF;
    IF EXISTS(SELECT FROM execution_risk_event r
      CROSS JOIN LATERAL jsonb_each_text(coalesce(r.command->'observation'->'mark_final_ids','{}'::jsonb)) ref
      LEFT JOIN execution_acceptance a ON a.final_id=ref.value::uuid
      LEFT JOIN execution_wallet_event e ON e.id=(r.command->'observation'->>'wallet_event_id')::uuid
      WHERE r.command->>'kind'='observe' AND (a.final_id IS NULL OR e.id IS NULL OR e.wallet<>r.wallet
        OR a.report->'technically_verified' IS DISTINCT FROM 'true'::jsonb
        OR a.created_at>r.at OR r.at>=(a.report->>'valid_until')::timestamptz
        OR NOT EXISTS(SELECT FROM jsonb_array_elements(r.command->'observation'->'holdings') h
          WHERE h->>'mint'=ref.key AND h->>'units'=e.state->'positions'->ref.key->>'units'
            AND (h->>'mark_available_at')::timestamptz=a.created_at
            AND (h->>'mark_valid_until')::timestamptz=(a.report->>'valid_until')::timestamptz))) THEN
      RAISE EXCEPTION 'Original wallet mark receipt, custody or clock mismatch'; END IF;
  END IF;
  -- original_wallet_marks_restore_v1_end
  -- execution_activation_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='079_execution_activation.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('control','execution_control_root_guard'),('control','execution_control_root_permanent'),
      ('execution_control_event','execution_control_event_guard'),('execution_control_event','execution_control_event_permanent')) r(relation,name)
      WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation)
        AND t.tgname=r.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Execution activation guards missing'; END IF;
    IF EXISTS(SELECT FROM execution_control_event e WHERE e.canonical_event::jsonb IS DISTINCT FROM
        jsonb_build_object('id',e.id::text,'wallet',e.wallet,'revision',e.revision,'previous_hash',e.previous_hash,
          'command',e.command,'evidence',e.evidence,'state',e.state)
      OR e.event_hash<>encode(sha256(convert_to(e.canonical_event,'UTF8')),'hex')
      OR e.previous_hash IS DISTINCT FROM coalesce((SELECT p.event_hash FROM execution_control_event p WHERE p.revision=e.revision-1),repeat('0',64))
      OR (e.revision>1 AND NOT EXISTS(SELECT FROM execution_control_event p WHERE p.revision=e.revision-1))
      OR e.state->>'wallet' IS DISTINCT FROM e.wallet
      OR e.state->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
      OR e.state->'submission_authorized' IS DISTINCT FROM 'false'::jsonb)
      OR EXISTS(SELECT FROM control c WHERE c.execution_revision<>coalesce((SELECT max(revision) FROM execution_control_event),0)
        OR (c.execution_revision>0 AND NOT EXISTS(SELECT FROM execution_control_event e WHERE e.revision=c.execution_revision
          AND e.event_hash=c.execution_head_hash AND e.wallet=c.execution_wallet
          AND e.state->>'mode'=c.execution_mode AND (e.state->>'capital_lamports')::numeric=c.authorized_capital
          AND e.state->>'release_id' IS NOT DISTINCT FROM c.execution_release_id::text
          AND e.state->'envelope'=c.execution_envelope AND e.state->>'engineering_hash'=c.execution_engineering_hash))) THEN
      RAISE EXCEPTION 'Original execution activation authority or hash chain mismatch'; END IF;
  END IF;
  -- execution_activation_restore_v1_end

  -- owner_execution_clearance_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='079_execution_activation.sql') THEN
    IF EXISTS(SELECT FROM execution_risk_event e
      LEFT JOIN execution_wallet_event w ON w.wallet=e.wallet AND w.event_hash=e.command->'owner_request'->>'wallet_head_hash'
      LEFT JOIN execution_control_event c ON c.revision=(e.command->'owner_request'->>'expected_revision')::bigint
      LEFT JOIN execution_risk_event prev ON prev.wallet=e.wallet AND prev.sequence=e.sequence-1
      WHERE e.command ? 'owner_request' AND (
        e.command->>'kind' IS DISTINCT FROM 'clear_stop' OR NOT e.operator_authorized
        OR e.command->'owner_request'->>'version' IS DISTINCT FROM 'owner_execution_command_v1'
        OR e.command->'owner_request'->>'action' IS DISTINCT FROM 'clear_stop'
        OR e.command->'owner_request'->>'id' IS DISTINCT FROM e.id::text
        OR e.command->'owner_request'->>'wallet' IS DISTINCT FROM e.wallet
        OR e.command->'owner_request'->>'risk_head_hash' IS DISTINCT FROM e.previous_hash
        OR c.id IS NULL OR c.wallet<>e.wallet OR c.created_at>e.at
        OR c.state->>'mode' NOT IN ('disabled','shadow','reduce_only','halted')
        OR w.id IS NULL OR w.at>e.at
        OR w.state->'history_complete' IS DISTINCT FROM 'true'::jsonb
        OR w.state->'reconciliation_required' IS DISTINCT FROM 'false'::jsonb
        OR w.state->'pending' IS DISTINCT FROM '{}'::jsonb
        OR EXISTS(SELECT FROM jsonb_each(w.state->'positions') p WHERE (p.value->>'units')::numeric<>0)
        OR prev.state->'observation'->>'ledger_head_hash' IS DISTINCT FROM w.event_hash
        OR NOT ((w.state->'reconciled'->>'observed_at')::timestamptz<=e.at
          AND e.at<=(w.state->'reconciled'->>'observed_at')::timestamptz+interval '5 seconds')))
    THEN RAISE EXCEPTION 'Original owner risk clearance, authority or wallet heads mismatch'; END IF;
  END IF;
  -- owner_execution_clearance_restore_v1_end

  -- shared_research_memory_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='080_shared_research_memory.sql') THEN
    IF to_regprocedure('public.original_hypothesis_card(uuid)') IS NULL
      OR EXISTS(SELECT FROM (VALUES('research_note_permanent'),('research_note_receipt'),('research_note_guard')) r(name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid='research_note'::regclass AND t.tgname=r.name
          AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR EXISTS(SELECT FROM research_note WHERE kind='hypothesis_card' AND NOT original_hypothesis_card(id)) THEN
      RAISE EXCEPTION 'Original shared-memory hypothesis or receipt guards mismatch'; END IF;
  END IF;
  -- shared_research_memory_restore_v1_end

  -- unifuncs_research_search_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='081_unifuncs_research_search.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('llm_request','research_search_attempt_guard'),('llm_request','model_attempt_guard'),
      ('llm_request','model_spend_permanent'),('research_web_operation','research_web_guard'),
      ('research_web_operation','research_web_permanent')) r(relation,name) WHERE NOT EXISTS(
      SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation) AND t.tgname=r.name
        AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR to_regprocedure('public.research_search_quota()') IS NULL
      OR to_regprocedure('public.research_prepared_search(uuid,text)') IS NULL THEN
      RAISE EXCEPTION 'S3-pro quota, original spend or web guards missing'; END IF;
    IF EXISTS(SELECT FROM llm_request r WHERE r.provider='unifuncs' AND
        (r.model<>'s3-pro' OR r.profile<>'deep_search' OR r.route_slot IS NOT NULL
         OR NOT EXISTS(SELECT FROM research_web_operation w WHERE w.id=r.task_id AND w.request->>'action'='deep_search')))
      OR EXISTS(SELECT FROM llm_request r WHERE r.provider='unifuncs' AND r.usage<>'{}'::jsonb AND (
        r.usage->>'version' IS DISTINCT FROM 'unifuncs_response_evidence_v1'
        OR r.usage->>'response_sha256' IS DISTINCT FROM r.response_sha256
        OR encode(sha256(decode(r.usage->>'response_base64','base64')),'hex') IS DISTINCT FROM r.response_sha256))
      OR EXISTS(SELECT FROM llm_request r WHERE (r.provider='unifuncs' OR r.profile IN ('search','fetch','deep_search'))
        GROUP BY research_search_day(r.created_at) HAVING count(*)>2 AND bool_or(
          r.created_at>=(SELECT applied_at FROM schema_migration WHERE name='081_unifuncs_research_search.sql')))
      OR EXISTS(SELECT FROM research_web_operation w LEFT JOIN research_tool_call c
          ON c.id=(w.request->>'prepared_call_id')::uuid AND c.action='prepare_deep_search'
        WHERE w.request->>'action'='deep_search' AND (
          c.id IS NULL OR c.graph_task_id<>w.graph_task_id OR c.result->'data'->>'topic_hash' IS DISTINCT FROM w.request->>'topic_hash'
          OR c.result->'data'->>'question' IS DISTINCT FROM w.request->>'question'
          OR w.request->>'model' IS DISTINCT FROM 's3-pro'
          OR (w.state='completed' AND (w.result->>'provider' IS DISTINCT FROM 'unifuncs'
            OR w.result->>'model' IS DISTINCT FROM 's3-pro'
            OR w.result->>'topic_hash' IS DISTINCT FROM w.request->>'topic_hash'
            OR w.result->>'response_sha256' IS DISTINCT FROM w.response_hash)))) THEN
      RAISE EXCEPTION 'Original S3-pro attempts, quota or prepared report references mismatch';END IF;
  END IF;
  -- unifuncs_research_search_restore_v1_end

  -- operator_search_depth_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='109_operator_search_depth.sql') THEN
    IF position('operator_request_quota' IN pg_get_functiondef('guard_research_search_attempt()'::regprocedure))=0
      OR position('max_depth' IN pg_get_functiondef('guard_research_search_attempt()'::regprocedure))=0
      OR EXISTS(SELECT FROM llm_request r JOIN research_web_operation w ON w.id=r.task_id
        WHERE w.request->'contract'->>'version'='unifuncs_s3_pro_request_quota_v2' AND (
          r.provider<>'unifuncs' OR r.model<>'s3-pro' OR r.profile<>'deep_search'
          OR r.reserved_usd<>0 OR r.cost_usd IS NOT NULL
          OR w.request->'contract'->>'authorization' IS DISTINCT FROM 'operator_request_quota'
          OR w.request->'contract'->'daily_submission_limit' IS DISTINCT FROM '2'::jsonb
          OR w.request->'contract'->>'timezone' IS DISTINCT FROM 'Asia/Shanghai'
          OR w.request->'contract'->'max_depth' IS NULL
          OR w.request->'contract'->'max_depth' NOT IN ('1'::jsonb,'2'::jsonb,'3'::jsonb))) THEN
      RAISE EXCEPTION 'Operator search quota, depth or original currency accounting mismatch';END IF;
  END IF;
  -- operator_search_depth_restore_v1_end


  -- shared_research_rounds_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='082_shared_research_rounds.sql') THEN
    IF NOT research_round_guards_intact() THEN RAISE EXCEPTION 'Shared research round guards missing';END IF;
    IF EXISTS(SELECT FROM research_round r JOIN research_batch b ON b.id=r.anchor_batch_id
      WHERE r.starts_at<>b.starts_at OR r.development_end<>b.development_end OR r.policy_hash<>b.policy_hash
        OR r.manifest_hash<>encode(sha256(convert_to(r.manifest::text,'UTF8')),'hex')
        OR r.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR ((to_jsonb(r)->>'program_id') IS NULL AND (SELECT count(*) FROM research_round_trial t WHERE t.round_id=r.id)>r.maximum_trials))
      OR EXISTS(SELECT FROM research_round_trial t JOIN research_round r ON r.id=t.round_id
        JOIN research_batch b ON b.id=t.batch_id JOIN strategy_variant v ON v.id=t.variant_id
        WHERE t.calculation_hash<>research_calculation_hash_v1(v.config)
          OR research_reviewed_signal_lineage(v.config->>'feature') IS NULL
          OR t.family_key IS DISTINCT FROM research_reviewed_signal_lineage(v.config->>'feature')
          OR b.starts_at<>r.starts_at OR b.development_end<>r.development_end OR b.policy_hash<>r.policy_hash
          OR t.reserved_at<r.created_at
          OR NOT EXISTS(SELECT FROM strategy_trial old WHERE old.batch_id=t.batch_id AND old.variant_id=t.variant_id))
      OR EXISTS(SELECT FROM research_round_trial t JOIN research_round r ON r.id=t.round_id WHERE to_jsonb(r)->>'program_id' IS NULL GROUP BY t.round_id,t.family_key HAVING count(*)>min(t.family_allowance))
      OR EXISTS(SELECT FROM research_round_trial GROUP BY round_id,calculation_hash HAVING count(*)>1) THEN
      RAISE EXCEPTION 'Original shared round scope, calculation or allowance mismatch';END IF;
  END IF;
  -- shared_research_rounds_restore_v1_end

  -- frozen_experiment_plans_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='087_frozen_experiment_plans.sql') THEN
    IF NOT research_round_guards_intact() OR EXISTS(SELECT FROM research_tool_call c
        WHERE action='freeze_experiment_plan' AND (research_experiment_plan_valid(result->'data') IS NOT TRUE
          OR request->>'run_id' IS DISTINCT FROM result->'data'->>'run_id')) THEN
      RAISE EXCEPTION 'Original frozen experiment plan or guards mismatch';END IF;
  END IF;
  -- frozen_experiment_plans_restore_v1_end

  -- grounded_experiment_admission_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='088_grounded_experiment_admission.sql') THEN
    IF NOT research_round_guards_intact() OR EXISTS(SELECT FROM research_tool_call
        WHERE action='admit_experiment' AND research_experiment_admission_valid(result->'data') IS NOT TRUE)
      OR EXISTS(SELECT FROM research_tool_call link LEFT JOIN research_tool_call a
        ON a.id::text=link.result->'data'->>'admission_id' AND a.action='admit_experiment'
        LEFT JOIN research_tool_call plan ON plan.id::text=link.result->'data'->>'plan_id' AND plan.action='freeze_experiment_plan'
        LEFT JOIN research_run_job job ON job.id::text=link.request->>'job_id'
        WHERE link.action='bind_experiment_plan' AND (a.id IS NULL OR plan.id IS NULL OR job.id IS NULL
          OR a.result_hash IS DISTINCT FROM link.result->'data'->>'admission_result_hash'
          OR plan.result_hash IS DISTINCT FROM link.result->'data'->>'plan_result_hash'
          OR a.result->'data'->>'job_id' IS DISTINCT FROM job.id::text
          OR plan.request->>'run_id' IS DISTINCT FROM job.run_id::text
          OR link.result->'data'->>'run_id' IS DISTINCT FROM job.run_id::text))
      OR EXISTS(SELECT FROM research_tool_call reused LEFT JOIN research_run_job job
        ON job.id::text=reused.request->>'job_id' LEFT JOIN research_run r ON r.id=job.run_id
        LEFT JOIN research_artifact art ON art.run_id=r.id AND art.name='report.json'
        WHERE reused.action='reuse_experiment_evidence' AND (job.id IS NULL OR r.state IS DISTINCT FROM 'completed'
          OR r.id::text IS DISTINCT FROM reused.result->'data'->>'run_id'
          OR r.source_hash IS DISTINCT FROM reused.result->'data'->>'source_hash'
          OR r.dataset_hash IS DISTINCT FROM reused.result->'data'->>'dataset_hash'
          OR art.sha256 IS DISTINCT FROM reused.result->'data'->>'original_report_sha256'
          OR reused.result->'data'->'new_compute' IS DISTINCT FROM 'false'::jsonb)) THEN
      RAISE EXCEPTION 'Original grounded admission, actual-plan binding or evidence reuse mismatch';END IF;
  END IF;
  -- grounded_experiment_admission_restore_v1_end

  -- research_discovery_status_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='089_research_discovery_status.sql') THEN
    IF NOT research_round_guards_intact() OR research_discovery_order()->>'preferred_purpose' IS DISTINCT FROM
        (CASE WHEN (research_discovery_order()->>'new_candidate_opportunities')::bigint%3=2 THEN 'improvement' ELSE 'exploration' END) THEN
      RAISE EXCEPTION 'Research discovery status/order guards mismatch';END IF;
  END IF;
  -- research_discovery_status_restore_v1_end

  -- matched_depth_research_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='111_matched_physical_sol_depth.sql') THEN
    IF research_reviewed_signal_lineage('depth_deficit_avoidance') IS DISTINCT FROM 'reviewed_price_momentum_v1'
      OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='research_run_reference'::regclass
        AND conname='research_run_reference_role_check' AND convalidated
        AND position('matched_depth_deficit' IN pg_get_constraintdef(oid))>0)
      OR position('matched_depth_replay_v1' IN pg_get_functiondef('study_reference_matches(jsonb,jsonb,text)'::regprocedure))=0
      OR position('matched_depth_replay_v1' IN pg_get_functiondef('guard_study_completion()'::regprocedure))=0
      OR position('matched_depth_replay_v1' IN pg_get_functiondef('research_experiment_plan_valid(jsonb)'::regprocedure))=0
      OR EXISTS(SELECT FROM research_run r WHERE r.kind='replay_study' AND r.state='completed'
        AND r.config->>'study_version'='matched_depth_replay_v1' AND (
          (SELECT array_agg(role ORDER BY role) FROM research_run_reference WHERE run_id=r.id)
            IS DISTINCT FROM ARRAY['matched_depth_deficit','simple_momentum','uniform_top_n']
          OR EXISTS(SELECT FROM research_run_reference ref JOIN strategy_variant v ON v.id=ref.variant_id
            WHERE ref.run_id=r.id AND NOT study_reference_matches(r.config,v.config,ref.role)))) THEN
      RAISE EXCEPTION 'Matched depth protocol or counted references missing';END IF;
  END IF;
  -- matched_depth_research_restore_v1_end

  -- research_hypothesis_backlog_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='110_research_hypothesis_backlog.sql') THEN
    IF to_regprocedure('public.research_hypothesis_pending(uuid)') IS NULL
      OR EXISTS(SELECT FROM research_note n JOIN research_tool_call c ON c.id=n.tool_call_id
        JOIN research_graph_task t ON t.id=c.graph_task_id
        WHERE n.kind='hypothesis_card' AND t.state IN ('completed','failed')
          AND research_hypothesis_pending(n.id)) THEN
      RAISE EXCEPTION 'Terminal graph cards incorrectly reopen the research backlog';END IF;
  END IF;
  -- research_hypothesis_backlog_restore_v1_end

  -- released_execution_targets_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='090_released_execution_targets.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_target_guard'),('execution_target_permanent')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_target'::regclass AND tgname=required.name
          AND NOT tgisinternal AND tgenabled IN ('O','A')))
      OR EXISTS(SELECT FROM execution_target t WHERE execution_target_valid(t) IS NOT TRUE)
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_target_target_hash_key')
        AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Original released-engine target hashes, causal refs or guards mismatch';END IF;
  END IF;
  -- released_execution_targets_restore_v1_end

  -- original_execution_signing_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='091_original_execution_signing.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_signing_guard'),('execution_signing_permanent')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_signing'::regclass AND tgname=required.name
          AND NOT tgisinternal AND tgenabled IN ('O','A')))
      OR EXISTS(SELECT FROM execution_signing s WHERE execution_signing_valid(s) IS NOT TRUE)
      OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_journal'::regclass AND tgname='execution_signing_atomic'
        AND NOT tgisinternal AND tgenabled IN ('O','A') AND tgdeferrable AND tginitdeferred)
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_signing_intent_id_attempt_key')
        AND indisunique AND indisvalid) THEN
      RAISE EXCEPTION 'Original signing journal, technical, owner, target or wallet/risk receipt mismatch';END IF;
  END IF;
  -- original_execution_signing_restore_v1_end



  -- execution_signature_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='068_execution_signature_identity.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.execution_physical_signature_once')
        AND indisunique AND indisvalid AND indpred IS NOT NULL)
      OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_journal'::regclass
        AND tgname='execution_signed_envelope_guard' AND NOT tgisinternal AND tgenabled IN ('O','A'))
      OR EXISTS(SELECT FROM execution_journal WHERE payload->'command'->>'kind'='signed'
        AND execution_signed_wire_valid(payload->'command'->'wire') IS NOT TRUE)
      OR EXISTS(SELECT FROM execution_journal WHERE payload->'command'->>'kind'='signed'
        GROUP BY payload->'command'->'wire'->>'signatureBase64' HAVING count(*)>1) THEN
      RAISE EXCEPTION 'Original signature uniqueness, raw binding or guards are inconsistent';
    END IF;
  END IF;
  -- execution_signature_restore_v1_end
  -- simulation_postconditions_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='069_simulation_account_postconditions.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_simulation_attempt','zz_simulation_account_postconditions_guard'),
        ('execution_final_simulation','zz_final_account_postconditions_guard')) required(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||required.table_name)
          AND t.tgname=required.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Simulation account postcondition admission guards are missing';
    END IF;
    -- Older original terminal diagnostics legitimately predate this extension.
    -- Inspect present sections without backfilling or recomputing old results.
    IF EXISTS(SELECT FROM (SELECT candidate_hash,state,diagnostic FROM execution_simulation_attempt
        UNION ALL SELECT candidate_hash,state,diagnostic FROM execution_final_simulation) original
        WHERE diagnostic ? 'account_postconditions' AND (
          diagnostic->'account_postconditions'->>'candidate_hash' IS DISTINCT FROM candidate_hash
          OR diagnostic->'account_postconditions'->'effects_verified' IS DISTINCT FROM 'false'::jsonb
          OR diagnostic->'account_postconditions'->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
          OR diagnostic->'account_postconditions'->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
          OR diagnostic->'account_postconditions'->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
          OR (state='completed' AND diagnostic->'account_postconditions'->'violations' IS DISTINCT FROM '[]'::jsonb))) THEN
      RAISE EXCEPTION 'Original account postconditions changed identity or authority';
    END IF;
  END IF;
  -- simulation_postconditions_restore_v1_end
  -- research_operator_control_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='070_operator_research_control.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='research_control_event'::regclass
        AND tgname='research_control_event_permanent' AND NOT tgisinternal AND tgenabled IN ('O','A'))
      OR to_regprocedure('research_set_enabled(uuid,text,text,text,bigint,text,text)') IS NULL
      OR to_regprocedure('research_operator_state(text,text)') IS NULL
      OR to_regprocedure('research_approve_source(uuid,text,text,bigint)') IS NULL THEN
      RAISE EXCEPTION 'Operator research control guards or procedures are missing';
    END IF;
    IF EXISTS(SELECT FROM research_control_event e WHERE e.revision<>e.expected_revision+1
        OR e.evidence->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR e.evidence->>'source_hash' IS DISTINCT FROM e.source_hash
        OR e.evidence->>'auditor_hash' IS DISTINCT FROM e.auditor_hash
        OR e.evidence->>'action' IS DISTINCT FROM e.action
        OR e.evidence->'revision' IS DISTINCT FROM to_jsonb(e.revision)
        OR e.evidence->'enabled' IS DISTINCT FROM to_jsonb(e.enabled))
      OR EXISTS(SELECT FROM control c WHERE c.singleton AND c.research_revision>0
        AND NOT EXISTS(SELECT FROM research_control_event e WHERE e.revision=c.research_revision
          AND e.enabled=c.research_running)) THEN
      RAISE EXCEPTION 'Original research control receipts or revision are inconsistent';
    END IF;
  END IF;
  -- research_operator_control_restore_v1_end
  -- research_operational_monitor_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='106_research_operational_monitor.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_proc WHERE oid='public.research_graph_health()'::regprocedure
        AND prosecdef AND proconfig @> ARRAY['search_path=pg_catalog, public'])
      OR position('monitor_overall_state' IN pg_get_functiondef('public.research_graph_health()'::regprocedure))=0
      OR position('monitor_unrecovered_gaps' IN pg_get_functiondef('public.research_graph_health()'::regprocedure))=0
      OR position('monitor_overdue_verifications' IN pg_get_functiondef('public.research_graph_health()'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Research operational monitor projection is missing';
    END IF;
  END IF;
  -- research_operational_monitor_restore_v1_end
  -- published_research_summary_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='071_published_research_summary.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_class WHERE oid='research_publication_summary'::regclass AND relpersistence='p')
      OR EXISTS(SELECT FROM (VALUES ('research_publication_summary','research_publication_summary_permanent'),
        ('research_publication_summary','research_publication_summary_guard'),('research_run','zz_development_display'),
        ('evaluation_release','zz_evaluation_display'),('shadow_publication','zz_shadow_display'),
        ('strategy_qualification','zz_qualification_display'),('strategy_release','zz_release_display')) required(relation,name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=('public.'||required.relation)::regclass
          AND t.tgname=required.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR to_regprocedure('research_published_status()') IS NULL
      OR to_regprocedure('research_published_document(text,uuid)') IS NULL THEN
      RAISE EXCEPTION 'Published research summary guards or procedures are missing';
    END IF;
    IF EXISTS(SELECT FROM research_publication_summary p WHERE
      p.value IS DISTINCT FROM research_publication_value(p.kind,p.id)
      OR p.recorded_at IS DISTINCT FROM (p.value->>'recorded_at')::timestamptz
      OR p.value->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR p.value->'financial_acceptance' IS DISTINCT FROM 'false'::jsonb)
      OR EXISTS(SELECT FROM (
        SELECT 'development' AS kind,id FROM research_run WHERE state='completed'
        UNION ALL SELECT 'evaluation',run_id FROM evaluation_release
        UNION ALL SELECT 'shadow',book_id FROM shadow_publication
        UNION ALL SELECT 'qualification',book_id FROM strategy_qualification
        UNION ALL SELECT 'release',id FROM strategy_release) original
        WHERE NOT EXISTS(SELECT FROM research_publication_summary p WHERE p.kind=original.kind AND p.id=original.id)) THEN
      RAISE EXCEPTION 'Original published research summaries are inconsistent or missing';
    END IF;
  END IF;
  -- published_research_summary_restore_v1_end
  -- research_learning_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='112_research_learning.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('research_learning_digest','research_learning_permanent'),
        ('research_learning_digest','research_learning_guard'),('research_run','zz_research_learning')) required(relation,name)
      WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=('public.'||required.relation)::regclass
        AND t.tgname=required.name AND t.tgenabled IN ('O','A')))
      OR EXISTS(SELECT FROM research_learning_digest d WHERE d.value IS DISTINCT FROM research_learning_value(d.run_id)
        OR d.recorded_at IS DISTINCT FROM (d.value->>'recorded_at')::timestamptz)
      OR EXISTS(SELECT FROM research_run r WHERE r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
        AND research_learning_value(r.id) IS NOT NULL AND NOT EXISTS(SELECT FROM research_learning_digest d WHERE d.run_id=r.id)) THEN
      RAISE EXCEPTION 'Original research learning facts or guards are inconsistent';
    END IF;
  END IF;
  -- research_learning_restore_v1_end
  -- cross_sectional_path_primitives_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='113_cross_sectional_path_primitives.sql') THEN
    IF EXISTS(SELECT FROM unnest(ARRAY['low_volatility','downside_resilience','trend_acceleration',
      'price_path_efficiency','range_position','physical_depth_growth']) feature
      WHERE research_reviewed_signal_lineage(feature) IS DISTINCT FROM 'reviewed_price_momentum_v1')
      OR research_reviewed_signal_lineage('model_generated_formula') IS NOT NULL
      OR NOT research_round_guards_intact() THEN
      RAISE EXCEPTION 'Reviewed cross-sectional path calculations or shared guards missing';
    END IF;
  END IF;
  -- cross_sectional_path_primitives_restore_v1_end
  -- bounded_cross_sectional_blends_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='114_bounded_cross_sectional_blends.sql') THEN
    IF research_reviewed_signal_lineage('rank_blend') IS DISTINCT FROM 'reviewed_price_momentum_v1'
      OR research_reviewed_signal_lineage('generated_formula') IS NOT NULL
      OR NOT research_round_guards_intact() THEN
      RAISE EXCEPTION 'Reviewed bounded rank composition or shared guards missing';
    END IF;
  END IF;
  -- bounded_cross_sectional_blends_restore_v1_end
  -- frozen_scope_discovery_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='115_frozen_scope_discovery_availability.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_proc WHERE oid='public.research_frozen_discovery_available_v1()'::regprocedure
        AND prosecdef AND provolatile='s' AND proconfig @> ARRAY['search_path=pg_catalog, public','TimeZone=UTC'])
      OR position('889f2aa230526c05837fdd618c0850a97bd9672c9efe39064916770940c0212d' IN pg_get_functiondef('public.research_frozen_discovery_available_v1()'::regprocedure))=0
      OR NOT research_round_guards_intact() THEN
      RAISE EXCEPTION 'Frozen-scope discovery availability guards missing';
    END IF;
  END IF;
  -- frozen_scope_discovery_restore_v1_end
  -- confirmed_discovery_recovery_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='116_confirmed_discovery_recovery.sql') THEN
    -- Both the reviewed recovery rule and its exact stricter rollback are valid.
    IF md5(pg_get_functiondef('public.research_frozen_discovery_available_v1()'::regprocedure)) NOT IN
      ('8a7eda8a9913cbe6320af8af4ad9d997','7928289c57a72d4fc5adb34a7a3ac998')
      AND NOT (EXISTS(SELECT FROM schema_migration WHERE name='117_discovery_recovery_commit_order.sql')
        AND md5(pg_get_functiondef('public.research_frozen_discovery_available_v1()'::regprocedure))='92012478c7b85a1466884dc35a463fb3')
      AND NOT (EXISTS(SELECT FROM schema_migration WHERE name='120_audited_good_day_development.sql')
        AND md5(pg_get_functiondef('public.research_frozen_discovery_available_v1()'::regprocedure))='b7c590a58865e2ae5acd71508710c065')
      AND NOT (EXISTS(SELECT FROM schema_migration WHERE name='123_research_program_status.sql')
        AND md5(pg_get_functiondef('public.research_frozen_discovery_available_v1()'::regprocedure))='11d8bc965262dec10374a12a0b48d868') THEN
      RAISE EXCEPTION 'Confirmed discovery recovery or strict compatibility reader missing';
    END IF;
  END IF;
  -- confirmed_discovery_recovery_restore_v1_end
  -- bounded_daily_projection_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='118_bounded_daily_projection.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('artifact_created_daily'),('activity_issue_daily')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.'||required.name) AND indisvalid AND indisready))
      OR position('archive_counts AS MATERIALIZED' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0
      OR position('ORDER BY s.due_at DESC LIMIT 1' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Bounded daily projection or indexes missing';
    END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='119_collection_daily_inline_identity.sql') THEN
    IF position('identities AS MATERIALIZED' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0
      OR position('a.input_hash=s.input_hash' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0
      OR (NOT EXISTS(SELECT FROM schema_migration WHERE name='137_daily_monitor_identity_projection.sql')
        AND position('a.id<>s.id' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0)
      OR (EXISTS(SELECT FROM schema_migration WHERE name='137_daily_monitor_identity_projection.sql')
        AND NOT EXISTS(SELECT FROM schema_migration WHERE name='136_native_round_identity_projection.sql'))
      OR (EXISTS(SELECT FROM schema_migration WHERE name='137_daily_monitor_identity_projection.sql')
        AND NOT EXISTS(SELECT FROM schema_migration WHERE name='148_daily_guard_once.sql')
        AND position('public.collection_round_identity(s.id)' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0)
      OR (EXISTS(SELECT FROM schema_migration WHERE name='148_daily_guard_once.sql')
        AND (NOT EXISTS(SELECT FROM schema_migration WHERE name='137_daily_monitor_identity_projection.sql')
          OR position('SELECT public.native_round_identity_guard_epoch_v1() AS value' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0
          OR position('p.round_id=s.id AND p.guard_epoch=epoch.value' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0
          OR position('coalesce(p.input_hash,public.collection_round_identity_exact_v1(s.id))' IN pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure))=0)) THEN
      RAISE EXCEPTION 'Daily collection identity proof projection is missing';
    END IF;
  END IF;
  -- bounded_daily_projection_restore_v1_end


  -- fixed_library_revalidation_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='072_fixed_library_revalidation.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('research_run_job','fixed_revalidation_job_guard'),
        ('research_job_assignment','fixed_revalidation_catalog_guard'),('strategy_revalidation','strategy_revalidation_guard'),
        ('strategy_revalidation','strategy_revalidation_permanent'),('validation_commitment','revalidation_not_development'),
        ('finalist_commitment','revalidation_not_calibration')) required(relation,name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=('public.'||required.relation)::regclass
          AND t.tgname=required.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
      OR EXISTS(SELECT FROM (VALUES('original_development_job_once'),('original_revalidation_job_once')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.'||required.name) AND indisunique AND indisvalid))
      OR to_regprocedure('fixed_strategy_entry_status(uuid)') IS NULL THEN
      RAISE EXCEPTION 'Fixed-library revalidation guards or original identities are missing';
    END IF;
    IF EXISTS(SELECT FROM research_run_job j JOIN strategy_release r ON r.id=j.release_id
        JOIN strategy_qualification q ON q.book_id=r.book_id WHERE j.period='revalidation' AND (
          j.variant_id<>r.variant_id OR j.config_hash<>r.config_hash OR j.source_hash<>r.source_hash OR j.batch_id<>q.batch_id
          OR j.begins_at<>j.ends_at-interval '7 days'
          OR j.revalidation_spec->>'release_hash' IS DISTINCT FROM r.manifest_hash
          OR j.revalidation_spec->>'strategy_config_hash' IS DISTINCT FROM r.config_hash
          OR (j.revalidation_spec->>'period_end')::timestamptz IS DISTINCT FROM j.ends_at))
      OR EXISTS(SELECT FROM strategy_revalidation a JOIN research_run_job j ON j.id=a.job_id
        JOIN research_job_result result ON result.job_id=j.id JOIN strategy_release r ON r.id=j.release_id
        WHERE j.period<>'revalidation' OR j.state<>'completed' OR a.report_hash<>result.report_hash
          OR a.release_id<>j.release_id OR a.ends_at<>j.ends_at
          OR a.assessment->>'job_id' IS DISTINCT FROM j.id::text
          OR a.assessment->>'release_hash' IS DISTINCT FROM r.manifest_hash
          OR a.assessment->>'report_hash' IS DISTINCT FROM result.report_hash
          OR a.assessment->>'dataset_hash' IS DISTINCT FROM result.report->>'dataset_hash'
          OR a.assessment->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
          OR a.assessment->'activation' IS DISTINCT FROM 'false'::jsonb)
      OR EXISTS(SELECT FROM research_run_job j WHERE j.period='revalidation' AND j.state='completed'
        AND NOT EXISTS(SELECT FROM strategy_revalidation a WHERE a.job_id=j.id)) THEN
      RAISE EXCEPTION 'Original fixed-library revalidation identities or assessments are inconsistent';
    END IF;
  END IF;
  -- fixed_library_revalidation_restore_v1_end
  -- counted_batch_selection_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='073_counted_batch_selection.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('research_batch_selection','research_batch_selection_guard'),
        ('research_batch_selection','research_batch_selection_permanent'),('strategy_trial','selected_trial_population'),
        ('research_run_job','selected_job_population'),('research_run','selected_run_outcome'),('validation_commitment','aa_selected_validation_winner'),
        ('finalist_commitment','aa_selected_finalist_winner'),('strategy_qualification','qualification_batch_selection')) required(relation,name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=('public.'||required.relation)::regclass
          AND t.tgname=required.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) THEN
      RAISE EXCEPTION 'Counted batch selection guards are missing';
    END IF;
    IF EXISTS(SELECT FROM research_batch_selection s JOIN research_batch b ON b.id=s.batch_id WHERE
        s.policy_hash<>b.policy_hash OR s.decision->>'policy_hash' IS DISTINCT FROM s.policy_hash
        OR s.decision->>'batch_id' IS DISTINCT FROM s.batch_id::text OR s.decision->>'period' IS DISTINCT FROM s.period
        OR s.decision->'trials' IS DISTINCT FROM s.trials
        OR s.decision->>'winner_variant_id' IS DISTINCT FROM s.winner_variant_id::text
        OR s.decision->>'winner_run_id' IS DISTINCT FROM s.winner_run_id::text
        OR s.decision->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
        OR s.decision->'activation' IS DISTINCT FROM 'false'::jsonb
        OR s.decision->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR EXISTS(SELECT FROM jsonb_array_elements(s.trials) trial WHERE NOT EXISTS(
          SELECT FROM strategy_trial t JOIN strategy_variant v ON v.id=t.variant_id WHERE t.batch_id=s.batch_id
            AND v.id::text=trial->>'variant_id' AND v.config_hash=trial->>'config_hash')))
      OR EXISTS(SELECT FROM research_batch_selection s CROSS JOIN LATERAL jsonb_array_elements(s.decision->'considered') item
        LEFT JOIN research_run r ON r.id=(item->>'run_id')::uuid
        LEFT JOIN research_run_job j ON j.id=(item->>'job_id')::uuid
        WHERE CASE WHEN item->>'run_id' IS NOT NULL THEN
          r.id IS NULL OR r.batch_id<>s.batch_id OR r.variant_id::text IS DISTINCT FROM item->>'variant_id'
          OR (item->>'state'='completed' AND (r.state<>'completed' OR r.source_hash IS DISTINCT FROM item->>'source_hash'
            OR r.dataset_hash IS DISTINCT FROM item->>'dataset_hash' OR r.outcome IS DISTINCT FROM item->>'outcome'
            OR NOT EXISTS(SELECT FROM research_artifact a WHERE a.run_id=r.id AND a.name='report.json' AND a.sha256=item->>'report_hash')))
          OR (item->>'state'='technical_failure' AND r.state<>'technical_failure')
        ELSE j.id IS NULL OR j.batch_id<>s.batch_id OR j.variant_id::text IS DISTINCT FROM item->>'variant_id'
          OR j.period<>s.period OR j.state IS DISTINCT FROM item->>'state' END)
      OR EXISTS(SELECT FROM research_batch_selection s JOIN (
        SELECT batch_id,variant_id,source_run_id,committed_at,'development' AS period FROM validation_commitment
        UNION ALL SELECT batch_id,variant_id,source_run_id,committed_at,'calibration' FROM finalist_commitment) c
        ON c.batch_id=s.batch_id AND c.period=s.period
        WHERE s.created_at>c.committed_at OR s.winner_variant_id IS DISTINCT FROM c.variant_id OR s.winner_run_id IS DISTINCT FROM c.source_run_id) THEN
      RAISE EXCEPTION 'Original batch selection identity, population or pre-freeze winner is inconsistent';
    END IF;
  END IF;
  -- counted_batch_selection_restore_v1_end
  -- execution_supervision_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='099_execution_supervision.sql') AND (
    NOT EXISTS(SELECT FROM pg_proc WHERE oid='public.record_execution_supervision(text,boolean,boolean)'::regprocedure
      AND prosecdef AND proconfig @> ARRAY['search_path=pg_catalog, public'])
    OR position('execution_protection_required' IN pg_get_functiondef('public.collection_health()'::regprocedure))=0
    OR position('execution_wallet_event' IN pg_get_functiondef('public.collection_health()'::regprocedure))=0
    OR position('execution_runtime' IN pg_get_functiondef('public.record_execution_supervision(text,boolean,boolean)'::regprocedure))=0) THEN
    RAISE EXCEPTION 'Execution supervision writer or independent aggregate health is missing';
  END IF;
  -- execution_supervision_restore_v1_end
  -- execution_source_review_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='100_execution_source_review.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_source_review_guard'),('execution_source_review_permanent')) r(name)
      WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_source_review'::regclass
        AND tgname=r.name AND NOT tgisinternal AND tgenabled IN ('O','A')))
      OR position('review_source' IN pg_get_functiondef('guard_execution_control_event()'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Source review immutable owner guards are missing'; END IF;
    IF EXISTS(SELECT FROM execution_source_review x LEFT JOIN execution_control_event c ON c.id=x.id
      LEFT JOIN execution_source_review p ON p.wallet=x.wallet AND p.sequence=x.sequence-1
      WHERE x.canonical_packet::jsonb IS DISTINCT FROM x.packet
        OR x.packet_hash<>encode(sha256(convert_to(x.canonical_packet,'UTF8')),'hex')
        OR x.previous_hash<>coalesce(p.packet_hash,repeat('0',64)) OR (x.sequence>1 AND p.id IS NULL)
        OR c.id IS NULL OR c.command IS DISTINCT FROM x.packet->'request'
        OR c.evidence IS DISTINCT FROM jsonb_build_object('source_review_hash',x.packet_hash)
        OR NOT EXISTS(SELECT FROM execution_wallet_book w WHERE w.wallet=x.wallet AND w.manifest_hash=x.packet->>'wallet_manifest_hash')
        OR NOT EXISTS(SELECT FROM execution_risk_book b WHERE b.wallet=x.wallet AND b.manifest_hash=x.packet->>'risk_manifest_hash')) THEN
      RAISE EXCEPTION 'Source review original chain, authority or manifests changed'; END IF;
  END IF;
  -- execution_source_review_restore_v1_end
  -- weekly_policy_adoption_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='101_weekly_policy_adoption.sql') THEN
    IF EXISTS(SELECT FROM (VALUES('execution_policy_adoption_guard'),('execution_policy_owner_atomic')) r(name)
      WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_risk_event'::regclass
        AND tgname=r.name AND NOT tgisinternal AND tgenabled IN ('O','A')))
      OR NOT EXISTS(SELECT FROM pg_index WHERE indexrelid='execution_one_adoption_per_week'::regclass
        AND indisunique AND indisvalid AND indisready)
      OR position('adopt_release' IN pg_get_functiondef('guard_execution_control_event()'::regprocedure))=0 THEN
      RAISE EXCEPTION 'Weekly policy adoption guards or allowance are missing'; END IF;
    IF EXISTS(SELECT FROM execution_risk_event e LEFT JOIN execution_control_event c
      ON c.id=(e.command->'owner_request'->>'id')::uuid WHERE e.command->>'kind'='adopt_policy'
      AND (c.id IS NULL OR c.command IS DISTINCT FROM e.command->'owner_request'
        OR c.evidence->>'risk_event_id' IS DISTINCT FROM e.id::text
        OR c.evidence->>'risk_head_hash' IS DISTINCT FROM e.event_hash
        OR e.state->'adopted_policy' IS DISTINCT FROM e.command->'policy')) THEN
      RAISE EXCEPTION 'Weekly policy adoption lost its original owner or risk policy event'; END IF;
  END IF;
  -- weekly_policy_adoption_restore_v1_end
  -- execution_dashboard_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='103_execution_dashboard_status.sql') THEN
    IF (execution_dashboard_status()->>'version' IS DISTINCT FROM 'execution_dashboard_status_v1'
      OR execution_dashboard_status()->'projection_only' IS DISTINCT FROM 'true'::jsonb
      OR execution_dashboard_status()->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
      OR execution_dashboard_status()->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
      OR execution_dashboard_status()->'authority'->>'mode' IS DISTINCT FROM (SELECT execution_mode FROM control WHERE singleton)) THEN
      RAISE EXCEPTION 'Original execution dashboard projection or authority mismatch'; END IF;
  END IF;
  IF EXISTS(SELECT FROM schema_migration WHERE name='104_execution_dashboard_session_proof.sql') THEN
    IF NOT EXISTS(SELECT FROM pg_index WHERE indexrelid='dashboard_execution_token'::regclass
        AND indisunique AND indisvalid AND indisready)
      OR EXISTS(SELECT FROM dashboard_session WHERE execution_token_hash IS NOT NULL AND execution_token_hash!~'^[0-9a-f]{64}$')
      OR EXISTS(SELECT FROM pg_attribute WHERE attrelid='dashboard_session'::regclass AND attname='session_token' AND NOT attisdropped) THEN
      RAISE EXCEPTION 'Dashboard owner-session proof or uniqueness missing'; END IF;
  END IF;
  -- execution_dashboard_restore_v1_end
  -- dashboard_history_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='107_dashboard_account_history.sql') THEN
    IF (execution_dashboard_history()->>'version' IS DISTINCT FROM 'execution_dashboard_history_v1'
      OR execution_dashboard_history()->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
      OR execution_dashboard_history()->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
      OR execution_dashboard_history()->>'wallet' IS DISTINCT FROM (SELECT execution_wallet FROM control WHERE singleton)
      OR jsonb_array_length(execution_dashboard_history()->'equity')>240
      OR jsonb_array_length(execution_dashboard_history()->'trades')>25
      OR EXISTS(SELECT FROM unnest(ARRAY['execution_dashboard_recent_intents','execution_dashboard_risk_points',
        'execution_dashboard_wallet_source','execution_dashboard_receipt_events']) AS name
        WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass(name) AND indisvalid AND indisready))) THEN
      RAISE EXCEPTION 'Dashboard observation reader, bounds or indexes missing'; END IF;
  END IF;
  -- audited_good_day_development_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='120_audited_good_day_development.sql') THEN
    IF NOT research_good_day_guards_intact() OR NOT research_round_guards_intact()
      OR EXISTS(SELECT FROM research_batch b WHERE
        research_development_windows_valid(b.development_windows,b.starts_at,b.development_end) IS NOT TRUE)
      OR EXISTS(SELECT FROM research_round r JOIN research_batch b ON b.id=r.anchor_batch_id WHERE
        b.development_windows IS DISTINCT FROM r.manifest#>'{native_development,evidence_windows}')
      OR EXISTS(SELECT FROM research_round_trial t JOIN research_round r ON r.id=t.round_id
        JOIN research_batch b ON b.id=t.batch_id WHERE
        b.development_windows IS DISTINCT FROM r.manifest#>'{native_development,evidence_windows}')
      OR EXISTS(SELECT FROM validation_commitment c JOIN research_batch b ON b.id=c.batch_id
        WHERE b.development_windows IS NOT NULL AND NOT (EXISTS(SELECT FROM schema_migration WHERE name='128_eligible_day_historical_program.sql') AND to_jsonb(b)->>'program_id' IS NOT NULL))
      OR EXISTS(SELECT FROM finalist_commitment c JOIN research_batch b ON b.id=c.batch_id
        WHERE b.development_windows IS NOT NULL AND NOT (EXISTS(SELECT FROM schema_migration WHERE name='128_eligible_day_historical_program.sql') AND to_jsonb(b)->>'program_id' IS NOT NULL)) THEN
      RAISE EXCEPTION 'Selected development intervals, shared scope or strict qualification changed';END IF;
  END IF;
  -- audited_good_day_development_restore_v1_end
  -- dashboard_history_restore_v1_end
  -- historical_oos_program_restore_v1_begin
  IF EXISTS(SELECT FROM schema_migration WHERE name='128_eligible_day_historical_program.sql') THEN
    IF NOT research_program_guards_intact()
      OR EXISTS(SELECT FROM validation_commitment c JOIN research_batch b ON b.id=c.batch_id WHERE b.program_id IS NULL AND c.ends_at<>c.begins_at+interval '7 days')
      OR EXISTS(SELECT FROM research_program x CROSS JOIN LATERAL research_effective_program(x.id) p WHERE
        p.policy_hash IS DISTINCT FROM encode(sha256(convert_to(p.policy::text,'UTF8')),'hex')
        OR p.policy->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR CASE WHEN p.policy->>'version'='historical_oos_program_v2' THEN
          NOT research_program_v2_policy_valid(p.policy)
          OR NOT research_eligible_windows_valid(p.policy->'development_windows',p.development_begins_at,p.development_ends_at,14)
        ELSE p.development_ends_at<>p.development_begins_at+interval '14 days'
          OR p.validation_ends_at<>p.validation_begins_at+interval '7 days' END)
      OR (SELECT count(*) FROM research_program p WHERE NOT EXISTS(SELECT FROM research_program_end x WHERE x.program_id=p.id))>1
      OR EXISTS(SELECT FROM research_program_eligible_plan a JOIN research_program p ON p.id=a.program_id WHERE
        p.policy->>'version' IS DISTINCT FROM 'historical_oos_program_v1' OR a.created_at<p.created_at
        OR a.policy->'development_windows' IS DISTINCT FROM jsonb_build_array(jsonb_build_object('begins_at',p.development_begins_at,'ends_at',p.development_ends_at))
        OR NOT EXISTS(SELECT FROM research_control_event c WHERE c.action='approve_source' AND c.source_hash=a.source_hash AND c.auditor_hash=a.auditor_hash AND c.created_at<=a.created_at))
      OR EXISTS(SELECT FROM research_program_oos_selection x CROSS JOIN LATERAL research_effective_program(x.program_id) p WHERE
        p.policy->>'version' IS DISTINCT FROM 'historical_oos_program_v2' OR x.created_at<p.created_at
        OR x.dates IS DISTINCT FROM research_windows_dates(research_dates_windows(x.dates))
        OR NOT research_eligible_windows_valid(research_dates_windows(x.dates),p.validation_begins_at,p.validation_ends_at,7)
        OR NOT EXISTS(SELECT FROM research_control_event c WHERE c.action='approve_source' AND c.source_hash=x.source_hash AND c.auditor_hash=x.auditor_hash AND c.created_at<=x.created_at))
      OR EXISTS(SELECT FROM research_batch b CROSS JOIN LATERAL research_effective_program(b.program_id) p WHERE
        (p.policy->>'version'<>'historical_oos_program_v2' AND b.development_windows IS NOT NULL)
        OR (p.policy->>'version'='historical_oos_program_v2' AND b.development_windows IS DISTINCT FROM p.policy->'development_windows'
          AND NOT (b.development_windows IS NULL AND jsonb_array_length(p.policy->'development_windows')=1)))
      OR EXISTS(SELECT FROM research_batch b JOIN research_program p ON p.id=b.program_id WHERE
        b.starts_at<>p.development_begins_at OR b.development_end<>p.development_ends_at OR b.created_at<p.created_at)
      OR EXISTS(SELECT FROM validation_commitment v JOIN research_batch b ON b.id=v.batch_id
        CROSS JOIN LATERAL research_effective_program(b.program_id) p WHERE v.begins_at<>p.validation_begins_at
          OR v.ends_at<>p.validation_ends_at OR v.committed_at<p.created_at
          OR (p.policy->>'version'='historical_oos_program_v2' AND research_program_validation_windows(p.id) IS NULL))
      OR EXISTS(SELECT FROM finalist_commitment f JOIN research_batch b ON b.id=f.batch_id
        JOIN validation_commitment v ON v.batch_id=b.id WHERE b.program_id IS NOT NULL
          AND (f.variant_id<>v.variant_id OR f.source_run_id<>v.source_run_id OR f.config_hash<>v.config_hash)) THEN
      RAISE EXCEPTION 'Eligible-day program, permanent plan, seven selected days or unchanged candidate is inconsistent';END IF;
  ELSE
  IF EXISTS(SELECT FROM schema_migration WHERE name='124_research_program_lifecycle.sql') THEN
    IF NOT research_program_guards_intact() OR EXISTS(SELECT FROM research_program p WHERE
      p.policy_hash<>encode(sha256(convert_to(p.policy::text,'UTF8')),'hex')
      OR p.development_ends_at<>p.development_begins_at+interval '14 days'
      OR p.validation_ends_at<>p.validation_begins_at+interval '7 days'
      OR p.policy->'trading_authorized' IS DISTINCT FROM 'false'::jsonb)
      OR (SELECT count(*) FROM research_program p WHERE NOT EXISTS(SELECT FROM research_program_end x WHERE x.program_id=p.id))>1
      OR EXISTS(SELECT FROM research_batch b JOIN research_program p ON p.id=b.program_id WHERE
        b.starts_at<>p.development_begins_at OR b.development_end<>p.development_ends_at OR b.created_at<p.created_at)
      OR EXISTS(SELECT FROM validation_commitment v JOIN research_batch b ON b.id=v.batch_id
        JOIN research_program p ON p.id=b.program_id WHERE v.begins_at<>p.validation_begins_at
          OR v.ends_at<>p.validation_ends_at OR v.committed_at<p.created_at)
      OR EXISTS(SELECT FROM finalist_commitment f JOIN research_batch b ON b.id=f.batch_id
        JOIN validation_commitment v ON v.batch_id=b.id WHERE b.program_id IS NOT NULL
          AND (f.variant_id<>v.variant_id OR f.source_run_id<>v.source_run_id OR f.config_hash<>v.config_hash)) THEN
      RAISE EXCEPTION 'Historical OOS program, original seal or unchanged candidate is inconsistent';END IF;
  END IF;
  END IF;
  -- historical_oos_program_restore_v1_end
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
