-- Private prospective decisions are separate from financial acceptance. Source,
-- calendar and native input identity survive retries without exposing holdouts.
CREATE TABLE shadow_session (
  book_id uuid PRIMARY KEY REFERENCES shadow_book(id),
  finalist_id uuid NOT NULL UNIQUE REFERENCES finalist_commitment(id),
  armed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER shadow_session_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_session
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_shadow_session() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE book shadow_book; finalist finalist_commitment;
BEGIN
  SELECT * INTO STRICT book FROM shadow_book WHERE id=NEW.book_id FOR UPDATE;
  SELECT * INTO STRICT finalist FROM finalist_commitment WHERE id=NEW.finalist_id;
  PERFORM singleton FROM control WHERE singleton AND research_running;
  IF NOT FOUND THEN RAISE EXCEPTION 'Prospective shadow requires deliberate research enablement'; END IF;
  NEW.armed_at=clock_timestamp();
  IF book.manifest->>'version'<>'shadow_book_native_sol_v2' OR book.source_run_id<>finalist.source_run_id
      OR book.variant_id<>finalist.variant_id OR book.manifest->>'source_hash'<>finalist.source_hash
      OR book.manifest->>'config_hash'<>finalist.config_hash OR NEW.armed_at>=finalist.begins_at
      OR (book.manifest->>'created_at')::timestamptz<finalist.committed_at
      OR finalist.ends_at<>finalist.begins_at+interval '3 days'
      OR finalist.begins_at<>(date_trunc('day',finalist.begins_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
      OR NOT EXISTS(SELECT FROM research_batch WHERE id=finalist.batch_id AND calendar_version='prospective_v2')
      OR finalist.numeric_gate->>'outcome' IS DISTINCT FROM 'passed'
      OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=finalist.id)
      OR EXISTS(SELECT FROM shadow_event WHERE book_id=book.id)
      OR EXISTS(SELECT FROM shadow_book_close WHERE book_id=book.id) THEN
    RAISE EXCEPTION 'Prospective shadow requires an empty exact finalist book armed before its future window';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_session_guard BEFORE INSERT ON shadow_session FOR EACH ROW EXECUTE FUNCTION guard_shadow_session();

CREATE TABLE shadow_decision (
  id uuid PRIMARY KEY,
  book_id uuid NOT NULL REFERENCES shadow_session(book_id),
  decision_at timestamptz NOT NULL,
  recorded_at timestamptz NOT NULL,
  evidence_hash text NOT NULL CHECK(evidence_hash~'^[0-9a-f]{64}$'),
  evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=524288),
  target_event_id uuid UNIQUE REFERENCES shadow_event(id),
  UNIQUE(book_id,decision_at)
);
CREATE TRIGGER shadow_decision_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_decision
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_shadow_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE book shadow_book; finalist finalist_commitment; target shadow_event; ref jsonb; original snapshot_round;
  proof jsonb=NEW.evidence; spec jsonb; previous_due timestamptz; previous_available timestamptz; n integer;
BEGIN
  SELECT * INTO STRICT book FROM shadow_book WHERE id=NEW.book_id FOR UPDATE;
  SELECT c.* INTO STRICT finalist FROM shadow_session s JOIN finalist_commitment c ON c.id=s.finalist_id WHERE s.book_id=book.id;
  PERFORM singleton FROM control WHERE singleton AND research_running;
  IF NOT FOUND THEN RAISE EXCEPTION 'Prospective shadow requires deliberate research enablement'; END IF;
  spec=book.manifest->'spec';
  IF (EXISTS(SELECT FROM shadow_book_close WHERE book_id=book.id)
      OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=finalist.id)
      OR NEW.decision_at<finalist.begins_at OR NEW.decision_at>=finalist.ends_at
      OR NEW.recorded_at<NEW.decision_at OR NEW.recorded_at>clock_timestamp()
      OR NEW.recorded_at-NEW.decision_at>make_interval(secs=>(spec->>'observation_max_age_seconds')::integer)
      OR mod(extract(epoch FROM NEW.decision_at),60*(spec->>'decision_minutes')::integer)<>0
      OR proof->>'version' IS DISTINCT FROM 'native_shadow_decision_v1'
      OR proof->>'book_hash' IS DISTINCT FROM book.book_hash OR proof->>'source_hash' IS DISTINCT FROM book.manifest->>'source_hash'
      OR proof->>'config_hash' IS DISTINCT FROM book.manifest->>'config_hash' OR proof->>'review_hash' IS DISTINCT FROM book.manifest->>'review_hash'
      OR (proof->>'decision_at')::timestamptz IS DISTINCT FROM NEW.decision_at
      OR proof->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR proof->'fill_authorized' IS DISTINCT FROM 'false'::jsonb OR proof->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR proof->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
      OR jsonb_typeof(proof->'input_refs') IS DISTINCT FROM 'array'
      OR jsonb_array_length(proof->'input_refs')>(spec->>'warmup_minutes')::integer+7
      OR proof->'decision'->>'status' NOT IN ('formed','skipped')
      OR jsonb_typeof(proof->'engine_features_computed') IS DISTINCT FROM 'boolean') IS NOT FALSE THEN
    RAISE EXCEPTION 'Shadow decision requires causal exact prospective source and false authority';
  END IF;
  FOR ref IN SELECT * FROM jsonb_array_elements(proof->'input_refs') LOOP
    SELECT * INTO STRICT original FROM snapshot_round WHERE id=(ref->>'id')::uuid;
    IF ((ref->>'due_at')::timestamptz IS DISTINCT FROM original.due_at
        OR (ref->>'available_at')::timestamptz IS DISTINCT FROM original.decided_at
        OR ref->>'input_hash' IS DISTINCT FROM collection_round_identity(original.id)
        OR original.decided_at>NEW.decision_at OR original.decided_at<original.due_at
        OR original.due_at<NEW.decision_at-make_interval(mins=>(spec->>'warmup_minutes')::integer+6)
        OR original.due_at>NEW.decision_at
        OR original.due_at<=previous_due OR original.decided_at<=previous_available) IS TRUE THEN
      RAISE EXCEPTION 'Shadow decision input is future, reordered or changed native evidence';
    END IF;
    previous_due=original.due_at;previous_available=original.decided_at;
  END LOOP;
  IF proof->'decision'->>'status'='formed' THEN
    SELECT * INTO STRICT target FROM shadow_event WHERE id=NEW.target_event_id;
    n=jsonb_array_length(target.command->'target'->'ranked');
    IF (proof->'engine_features_computed' IS DISTINCT FROM 'true'::jsonb
        OR jsonb_array_length(proof->'input_refs')<(spec->>'warmup_minutes')::integer+1
        OR target.book_id<>book.id OR target.command->>'kind'<>'target'
        OR target.command->'target'->>'id'<>NEW.id::text
        OR target.command->'target'->>'feature_evidence_hash'<>NEW.evidence_hash
        OR (target.command->'target'->>'decision_at')::timestamptz<>NEW.decision_at
        OR (target.command->'target'->>'available_at')::timestamptz IS DISTINCT FROM (proof->'decision'->>'feature_available_at')::timestamptz
        OR n<>(spec->>'top_n')::integer OR jsonb_array_length(proof->'decision'->'cohort')<(spec->>'minimum_names')::integer
        OR (SELECT count(*) FROM jsonb_array_elements(proof->'decision'->'cohort') p WHERE p->>'selected'='true')<>n
        OR EXISTS(SELECT FROM jsonb_array_elements(target.command->'target'->'ranked') r WHERE NOT EXISTS(
          SELECT FROM jsonb_array_elements(proof->'decision'->'cohort') p WHERE p->>'selected'='true'
            AND p->>'mint'=r->>'mint' AND p->>'pool'=r->>'pool' AND (p->>'score')::numeric=(r->>'score')::numeric))) IS NOT FALSE THEN
      RAISE EXCEPTION 'Shadow target must match the trusted computed cohort and native feature evidence';
    END IF;
  ELSIF NEW.target_event_id IS NOT NULL THEN RAISE EXCEPTION 'Skipped shadow decision cannot create an entry target'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_decision_guard BEFORE INSERT ON shadow_decision FOR EACH ROW EXECUTE FUNCTION guard_shadow_decision();
REVOKE ALL ON FUNCTION guard_shadow_session(),guard_shadow_decision() FROM PUBLIC;
