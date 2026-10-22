-- Private replay of native capture. This does not disclose research periods,
-- qualify a strategy, or modify original observations/delivery metadata.
CREATE FUNCTION collection_round_identity(identity uuid) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT encode(sha256(convert_to(jsonb_build_object(
    'round',jsonb_build_object('id',s.id,'due_at',s.due_at,'decided_at',s.decided_at,
      'policy_version',s.policy_version,'selected_pools',s.selected_pools),
    'artifacts',(SELECT jsonb_agg(jsonb_build_object('id',a.id,'kind',a.kind,
      'relative_path',a.relative_path,'sha256',a.sha256,'byte_size',a.byte_size,
      'row_count',a.row_count) ORDER BY a.kind,a.id) FROM artifact a
      WHERE a.id=s.id OR (a.first_received=r.first_received AND a.kind IN
        ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')))
    )::text,'UTF8')),'hex')
  FROM snapshot_round s JOIN artifact r ON r.id=s.id WHERE s.id=identity
$$;
REVOKE ALL ON FUNCTION collection_round_identity(uuid) FROM PUBLIC;

CREATE TABLE collection_audit (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  round_id uuid NOT NULL REFERENCES snapshot_round(id),
  auditor_hash text NOT NULL CHECK(auditor_hash~'^[0-9a-f]{64}$'),
  input_hash text NOT NULL CHECK(input_hash~'^[0-9a-f]{64}$'),
  checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  outcome text NOT NULL CHECK(outcome IN ('passed','unusable','integrity_failure')),
  error_code text CHECK(error_code IN ('missing_or_corrupt_evidence','unsupported_evidence')),
  observations integer CHECK(observations>=0),
  selected_observations integer CHECK(selected_observations BETWEEN 0 AND observations),
  invalid_selected integer CHECK(invalid_selected BETWEEN 0 AND selected_observations),
  unreviewed_selected integer CHECK(unreviewed_selected BETWEEN 0 AND selected_observations),
  missing_mark boolean,
  CHECK((outcome='integrity_failure')=(error_code IS NOT NULL)),
  CHECK((outcome='integrity_failure')=(observations IS NULL)),
  CHECK((outcome='integrity_failure')=(selected_observations IS NULL)),
  CHECK((outcome='integrity_failure')=(invalid_selected IS NULL)),
  CHECK((outcome='integrity_failure')=(unreviewed_selected IS NULL)),
  CHECK((outcome='integrity_failure')=(missing_mark IS NULL)),
  CHECK(outcome<>'passed' OR (invalid_selected=0 AND unreviewed_selected=0)),
  CHECK(outcome<>'unusable' OR invalid_selected>0 OR unreviewed_selected>0)
);
CREATE INDEX collection_audit_round ON collection_audit(round_id,auditor_hash,id DESC);
CREATE TRIGGER collection_audit_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON collection_audit
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_collection_audit() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE original snapshot_round;
BEGIN
  SELECT * INTO STRICT original FROM snapshot_round WHERE id=NEW.round_id;
  IF NEW.input_hash IS DISTINCT FROM collection_round_identity(NEW.round_id)
      OR original.due_at>clock_timestamp()-interval '2 minutes'
      OR (NEW.outcome<>'integrity_failure' AND (original.decided_at>=original.due_at+interval '1 minute'
        OR original.decided_at<original.due_at))
      OR (NEW.outcome<>'integrity_failure' AND NEW.selected_observations<>cardinality(original.selected_pools)) THEN
    RAISE EXCEPTION 'Collection audit requires exact closed native evidence';
  END IF;
  NEW.checked_at=clock_timestamp();
  RETURN NEW;
END $$;
CREATE TRIGGER collection_audit_guard BEFORE INSERT ON collection_audit
  FOR EACH ROW EXECUTE FUNCTION guard_collection_audit();
REVOKE ALL ON FUNCTION guard_collection_audit() FROM PUBLIC;
