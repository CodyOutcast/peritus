-- Accept only original fresh whole technical receipts in the exact published
-- prospective shadow. Historical064 diagnostics remain permanently readable.
ALTER TABLE shadow_execution_acceptance DROP CONSTRAINT shadow_execution_acceptance_outcome_check;
ALTER TABLE shadow_execution_acceptance ADD CONSTRAINT shadow_execution_acceptance_outcome_check
 CHECK(outcome IN ('insufficient_evidence','rejected','accepted'));

CREATE FUNCTION shadow_original_quotes(identity uuid,head bigint)
 RETURNS TABLE(sequence bigint,at timestamptz,q jsonb) LANGUAGE sql STABLE AS $$
 SELECT e.sequence,e.at,e.command->'quote' FROM shadow_event e
   WHERE e.book_id=identity AND e.sequence<=head AND e.command->>'kind' IN ('shadow_buy','shadow_sell')
 UNION ALL
 SELECT e.sequence,e.at,item->'quote' FROM shadow_event e CROSS JOIN LATERAL jsonb_array_elements(
   CASE WHEN e.command->>'kind'='mark' THEN e.command->'quotes' ELSE '[]'::jsonb END) item
   WHERE e.book_id=identity AND e.sequence<=head AND item->'quote'<>'null'::jsonb
$$;
REVOKE ALL ON FUNCTION shadow_original_quotes(uuid,bigint) FROM PUBLIC;

CREATE FUNCTION shadow_technical_quotes_verified(identity uuid,head bigint) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT NOT (EXISTS(SELECT FROM shadow_original_quotes(identity,head) used WHERE
    used.q->>'origin' IS DISTINCT FROM 'jupiter_build' OR NOT EXISTS(
      SELECT FROM jupiter_request j JOIN jupiter_build_operation o ON o.id=j.operation_id
      JOIN execution_account_probe core ON core.request_id=j.id
      JOIN execution_simulation_attempt m ON m.probe_id=core.id
      JOIN execution_final_simulation f ON f.measurement_id=m.id
      JOIN execution_acceptance a ON a.final_id=f.id
      JOIN execution_semantics_review r ON r.hash=a.review_hash
      WHERE j.id=(used.q->>'id')::uuid AND j.state='succeeded' AND f.state='completed'
       AND o.source_run_id=b.source_run_id AND o.variant_id=b.variant_id
       AND o.source_hash=b.manifest->>'source_hash' AND o.config_hash=b.manifest->>'config_hash' AND o.wallet=b.wallet
       AND j.evidence_hash=used.q->>'build_hash' AND a.report->>'build_hash'=j.evidence_hash
       AND (used.q->>'minimum_output')::numeric=(j.evidence->'build'->>'otherAmountThreshold')::numeric
       AND (used.q->>'available_at')::timestamptz=(j.evidence->>'received_at')::timestamptz
       AND a.report->>'order_hash'=f.prepared->>'order_hash'
       AND a.report->'technically_verified'='true'::jsonb AND a.report->'same_execution_financial_equations_verified'='true'::jsonb
       AND a.created_at<=used.at AND (a.report->>'observed_at')::timestamptz<=a.created_at
       AND used.at<(a.report->>'valid_until')::timestamptz
       AND (used.q->>'available_at')::timestamptz<=used.at AND used.at<(used.q->>'valid_until')::timestamptz
       AND r.created_at<=j.started_at AND r.review->>'admission'='enabled'
       AND NOT EXISTS(SELECT FROM execution_semantics_review later WHERE later.source_hash=r.source_hash
         AND later.revision>r.revision AND later.created_at<=used.at)
       AND (a.report->'wallet_operating_costs'->>'network_fee_lamports')::numeric<=(b.manifest->'spec'->>'network_fee_lamports')::numeric
       AND (a.report->'wallet_operating_costs'->>'unrecovered_setup_lamports')::numeric<=CASE WHEN o.side='buy'
         THEN (b.manifest->'spec'->>'account_rent_lamports')::numeric ELSE 0 END))) FROM shadow_book b WHERE b.id=identity
$$;
REVOKE ALL ON FUNCTION shadow_technical_quotes_verified(uuid,bigint) FROM PUBLIC;

CREATE OR REPLACE FUNCTION guard_shadow_execution_acceptance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p shadow_publication; b shadow_book; count_quotes bigint; count_unique bigint;
BEGIN
 SELECT * INTO STRICT p FROM shadow_publication WHERE book_id=NEW.book_id;
 SELECT * INTO STRICT b FROM shadow_book WHERE id=NEW.book_id;
 IF (NEW.shadow_report_hash<>p.report_hash OR NEW.source_hash<>p.report->>'source_hash'
   OR NEW.config_hash<>p.report->>'config_hash'
   OR NEW.evidence->>'version' IS DISTINCT FROM 'shadow_execution_assessment_v2'
   OR NEW.evidence->>'book_id' IS DISTINCT FROM NEW.book_id::text
   OR NEW.evidence->>'shadow_report_hash' IS DISTINCT FROM NEW.shadow_report_hash
   OR NEW.evidence->>'source_hash' IS DISTINCT FROM NEW.source_hash
   OR NEW.evidence->>'config_hash' IS DISTINCT FROM NEW.config_hash
   OR NEW.evidence->>'outcome' IS DISTINCT FROM NEW.outcome
   OR NEW.evidence->>'scope' IS DISTINCT FROM 'quote_backed_shadow_only'
   OR NEW.evidence->>'operational_contract' IS DISTINCT FROM 'prospective_shadow_operation_v1'
   OR NEW.evidence->>'head_hash' IS DISTINCT FROM p.head_hash
   OR (NEW.evidence->>'sequence')::bigint IS DISTINCT FROM p.sequence
   OR NEW.evidence->'execution_accepted' IS DISTINCT FROM to_jsonb(NEW.outcome='accepted')
   OR NEW.evidence->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR NEW.evidence->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Shadow execution assessment requires original published source, scope and false funded authority';
 END IF;
 IF NEW.outcome='accepted' THEN
  SELECT count(*),count(DISTINCT q->>'id') INTO count_quotes,count_unique FROM shadow_original_quotes(b.id,p.sequence);
  IF (p.report->'coverage_complete' IS DISTINCT FROM 'true'::jsonb
    OR p.report->'period_closed' IS DISTINCT FROM 'true'::jsonb OR p.report->'arming_valid' IS DISTINCT FROM 'true'::jsonb
    OR p.report->'fixture_events' IS DISTINCT FROM '0'::jsonb OR p.report->'outside_period_financial_events' IS DISTINCT FROM '0'::jsonb
    OR p.report->'summary'->'positions' IS DISTINCT FROM '[]'::jsonb
    OR p.report->'summary'->'state'->'entries' IS DISTINCT FROM '[]'::jsonb
    OR NEW.evidence->'operational_ok' IS DISTINCT FROM 'true'::jsonb OR count_quotes=0
    OR NEW.evidence->'reasons' IS DISTINCT FROM '{}'::jsonb
    OR (NEW.evidence->'counts'->>'quote_events')::bigint IS DISTINCT FROM count_quotes
    OR (NEW.evidence->'counts'->>'unique_quotes')::bigint IS DISTINCT FROM count_unique
    OR (NEW.evidence->'counts'->>'verified_quote_execution')::bigint IS DISTINCT FROM count_quotes) IS NOT FALSE THEN
    RAISE EXCEPTION 'Accepted shadow requires complete prospective operation and every original quote';
  END IF;
  IF shadow_technical_quotes_verified(b.id,p.sequence) IS NOT TRUE THEN
    RAISE EXCEPTION 'Accepted shadow quote lacks a fresh prospective original whole technical receipt or conservative cost';
  END IF;
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_strategy_qualification() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p shadow_publication; f finalist_commitment; b research_batch; v validation_commitment;
  record jsonb; source research_run; stage text; actual_trials jsonb; receipt shadow_execution_acceptance;
BEGIN
 SELECT * INTO STRICT p FROM shadow_publication WHERE book_id=NEW.book_id;
 SELECT * INTO STRICT f FROM finalist_commitment WHERE id=p.finalist_id;
 SELECT * INTO STRICT b FROM research_batch WHERE id=f.batch_id;
 SELECT * INTO STRICT v FROM validation_commitment WHERE batch_id=b.id;
 SELECT coalesce(jsonb_agg(variant_id::text ORDER BY variant_id),'[]') INTO actual_trials FROM strategy_trial WHERE batch_id=b.id;
 IF (NEW.finalist_id<>f.id OR NEW.variant_id<>f.variant_id OR NEW.batch_id<>b.id
   OR NEW.source_hash<>f.source_hash OR NEW.config_hash<>f.config_hash OR NEW.policy_hash<>b.policy_hash
   OR NEW.shadow_report_hash<>p.report_hash OR b.calendar_version<>'prospective_v2'
   OR NEW.evidence->>'version' IS DISTINCT FROM 'original_qualification_evidence_v1'
   OR NEW.evidence->'policy' IS DISTINCT FROM b.policy OR NEW.evidence->'shadow' IS DISTINCT FROM p.report
   OR NEW.evidence->'trials' IS DISTINCT FROM actual_trials
   OR jsonb_array_length(actual_trials) NOT BETWEEN 1 AND 10
   OR NEW.evidence->>'book_id' IS DISTINCT FROM NEW.book_id::text
   OR NEW.evidence->>'finalist_id' IS DISTINCT FROM f.id::text OR NEW.evidence->>'variant_id' IS DISTINCT FROM f.variant_id::text
   OR NEW.evidence->>'batch_id' IS DISTINCT FROM b.id::text
   OR NEW.evidence->>'source_hash' IS DISTINCT FROM f.source_hash OR NEW.evidence->>'config_hash' IS DISTINCT FROM f.config_hash
   OR NEW.evidence->>'shadow_report_hash' IS DISTINCT FROM p.report_hash
   OR NEW.report->>'version' IS DISTINCT FROM 'strategy_qualification_v1'
   OR coalesce(NEW.report->>'verifier_hash','')!~'^[0-9a-f]{64}$'
   OR NEW.report->>'book_id' IS DISTINCT FROM NEW.book_id::text OR NEW.report->>'finalist_id' IS DISTINCT FROM f.id::text
   OR NEW.report->>'variant_id' IS DISTINCT FROM f.variant_id::text OR NEW.report->>'batch_id' IS DISTINCT FROM b.id::text
   OR NEW.report->>'source_hash' IS DISTINCT FROM f.source_hash OR NEW.report->>'config_hash' IS DISTINCT FROM f.config_hash
   OR NEW.report->>'policy_hash' IS DISTINCT FROM b.policy_hash OR NEW.report->>'shadow_report_hash' IS DISTINCT FROM p.report_hash
   OR NEW.report->>'evidence_hash' IS DISTINCT FROM NEW.evidence_hash
   OR NEW.report->>'scope' IS DISTINCT FROM 'trusted_qualification_assessment'
   OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'activation_required' IS DISTINCT FROM 'true'::jsonb
   OR NEW.report->>'outcome' NOT IN ('insufficient_evidence','rejected','qualified_for_proposal')
   OR NEW.report->'qualification_eligible' IS DISTINCT FROM to_jsonb(NEW.report->>'outcome'='qualified_for_proposal')
   OR NEW.report->'shadow_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'shadow_gate'->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Qualification requires original prospective evidence and its exact accepted execution receipt';
 END IF;
 FOREACH stage IN ARRAY ARRAY['development','calibration'] LOOP
   record=NEW.evidence->stage;
   SELECT * INTO STRICT source FROM research_run WHERE id=CASE WHEN stage='development' THEN v.source_run_id ELSE f.source_run_id END;
   IF (record->>'run_id' IS DISTINCT FROM source.id::text OR record->>'source_hash' IS DISTINCT FROM source.source_hash
     OR record->>'dataset_hash' IS DISTINCT FROM source.dataset_hash OR record->>'outcome' IS DISTINCT FROM source.outcome
     OR NOT EXISTS(SELECT FROM research_artifact a WHERE a.run_id=source.id AND a.name='report.json' AND a.sha256=record->>'report_hash')
     OR (SELECT count(*) FROM research_artifact a WHERE a.run_id=source.id AND a.verified_remote_at IS NOT NULL
        AND a.remote_key='peritus/research/objects/'||a.sha256)<>7) IS NOT FALSE THEN
     RAISE EXCEPTION 'Qualification source stage differs from its original archived run';
   END IF;
 END LOOP;
 record=NEW.evidence->'validation';
 IF record IS DISTINCT FROM 'null'::jsonb AND (NOT EXISTS(SELECT FROM evaluation_release r JOIN evaluation_run a ON a.id=r.run_id
     JOIN evaluation_artifact x ON x.run_id=r.run_id AND x.name='report.json'
     WHERE a.validation_id=v.id AND record->>'run_id'=r.run_id::text AND record->>'report_hash'=x.sha256
       AND record->>'outcome'=r.outcome AND record->'numeric_gate' IS NOT DISTINCT FROM r.summary->'numeric_gate'
       AND record->'coverage'=r.summary->'coverage' AND record->'insufficient_reasons'=r.summary->'insufficient_reasons')) THEN
   RAISE EXCEPTION 'Qualification validation differs from original release';
 END IF;
 SELECT * INTO receipt FROM shadow_execution_acceptance WHERE book_id=NEW.book_id;
 IF FOUND THEN
   IF NEW.evidence->'execution' IS DISTINCT FROM receipt.evidence||jsonb_build_object('id',receipt.id::text,'original_evidence_verified',true) THEN
     RAISE EXCEPTION 'Qualification execution assessment differs from original receipt'; END IF;
 ELSIF NEW.evidence->'execution' IS DISTINCT FROM 'null'::jsonb THEN RAISE EXCEPTION 'Invented execution acceptance rejected'; END IF;
 IF NEW.report->'qualification_eligible'='true'::jsonb THEN
   IF (receipt.outcome IS DISTINCT FROM 'accepted' OR receipt.evidence->>'version' IS DISTINCT FROM 'shadow_execution_assessment_v2'
     OR receipt.evidence->'execution_accepted' IS DISTINCT FROM 'true'::jsonb
     OR receipt.evidence->'operational_ok' IS DISTINCT FROM 'true'::jsonb
     OR NEW.report->'missing_reasons' IS DISTINCT FROM '[]'::jsonb
     OR NEW.report->'failed_reasons' IS DISTINCT FROM '[]'::jsonb
     OR NEW.report->'shadow_gate'->'execution_accepted' IS DISTINCT FROM 'true'::jsonb
     OR NEW.report->'shadow_gate'->'operational_ok' IS DISTINCT FROM 'true'::jsonb
     OR NEW.report->'shadow_gate'->>'outcome' IS DISTINCT FROM 'passed'
     OR NEW.report->'shadow_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
      RAISE EXCEPTION 'Positive qualification needs its original complete accepted shadow and numerical gates';
   END IF;
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
