-- Cache only the exact original native-round hash, never audit outcomes or
-- archive acceptance. Relevant metadata mutations transactionally mark the
-- projection dirty; every dirty/missing/unavailable projection uses the
-- original calculation. Nothing changes the native auditor or audit identity.
CREATE TABLE native_round_identity_projection (
    round_id uuid PRIMARY KEY REFERENCES snapshot_round(id) ON UPDATE CASCADE ON DELETE CASCADE,
    input_hash text CHECK(input_hash ~ '^[0-9a-f]{64}$'),
    guard_epoch text CHECK(guard_epoch ~ '^[0-9a-f]{64}$'),
    CHECK((input_hash IS NULL)=(guard_epoch IS NULL))
);
REVOKE ALL ON native_round_identity_projection FROM PUBLIC;

-- Serialize only native identity mutations, not archive status updates or
-- bulk readers. This one-row write also forces a conflicting repeatable-read
-- writer to fail, rather than miss a newly committed snapshot/receipt group.
CREATE TABLE native_round_identity_mutation (
    singleton boolean PRIMARY KEY CHECK(singleton),
    generation bigint NOT NULL CHECK(generation>=0)
);
INSERT INTO native_round_identity_mutation VALUES(true,0);
REVOKE ALL ON native_round_identity_mutation FROM PUBLIC;
CREATE FUNCTION native_round_identity_mutation_v1() RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
    UPDATE public.native_round_identity_mutation SET generation=generation+1 WHERE singleton;
    IF NOT FOUND THEN RAISE EXCEPTION 'Native identity mutation fence unavailable'; END IF;
END
$$;
REVOKE ALL ON FUNCTION native_round_identity_mutation_v1() FROM PUBLIC;

-- Identical to 029 and 030, including JSONB canonical text and UTC.
CREATE FUNCTION collection_round_identity_exact_v1(identity uuid) RETURNS text
LANGUAGE sql STABLE SET TimeZone='UTC' SET search_path=pg_catalog,public AS $$
  SELECT encode(sha256(convert_to(jsonb_build_object(
    'round',jsonb_build_object('id',s.id,'due_at',s.due_at,'decided_at',s.decided_at,
      'policy_version',s.policy_version,'selected_pools',s.selected_pools),
    'artifacts',(SELECT jsonb_agg(jsonb_build_object('id',a.id,'kind',a.kind,
      'relative_path',a.relative_path,'sha256',a.sha256,'byte_size',a.byte_size,
      'row_count',a.row_count) ORDER BY a.kind,a.id) FROM public.artifact a
      WHERE a.id=s.id OR (a.first_received=r.first_received AND a.kind IN
        ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')))
    )::text,'UTF8')),'hex')
  FROM public.snapshot_round s JOIN public.artifact r ON r.id=s.id WHERE s.id=identity
$$;
REVOKE ALL ON FUNCTION collection_round_identity_exact_v1(uuid) FROM PUBLIC;

CREATE FUNCTION native_round_invalidate_snapshot_v1() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
  IF TG_OP='UPDATE' THEN
    IF (OLD.id,OLD.due_at,OLD.decided_at,OLD.policy_version,OLD.selected_pools)
       IS NOT DISTINCT FROM (NEW.id,NEW.due_at,NEW.decided_at,NEW.policy_version,NEW.selected_pools)
    THEN RETURN NEW; END IF;
  END IF;
  PERFORM public.native_round_identity_mutation_v1();
  INSERT INTO public.native_round_identity_projection(round_id,input_hash)
    VALUES(NEW.id,NULL) ON CONFLICT(round_id) DO UPDATE SET input_hash=NULL,guard_epoch=NULL;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION native_round_invalidate_snapshot_v1() FROM PUBLIC;
CREATE TRIGGER native_round_identity_snapshot
AFTER INSERT OR UPDATE OF id,due_at,decided_at,policy_version,selected_pools ON snapshot_round
FOR EACH ROW EXECUTE FUNCTION native_round_invalidate_snapshot_v1();
ALTER TABLE snapshot_round ENABLE ALWAYS TRIGGER native_round_identity_snapshot;

CREATE FUNCTION native_round_invalidate_artifact_key_v1(identity uuid,receipt timestamptz,kind text)
RETURNS void LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
  INSERT INTO public.native_round_identity_projection(round_id,input_hash)
    SELECT s.id,NULL::text FROM public.snapshot_round s WHERE s.id=$1
    UNION
    SELECT s.id,NULL::text FROM public.artifact r JOIN public.snapshot_round s ON s.id=r.id
    WHERE r.first_received=$2 AND $3 IN
      ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')
    ON CONFLICT(round_id) DO UPDATE SET input_hash=NULL,guard_epoch=NULL
$$;
REVOKE ALL ON FUNCTION native_round_invalidate_artifact_key_v1(uuid,timestamptz,text) FROM PUBLIC;

CREATE FUNCTION native_round_invalidate_artifact_v1() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
  IF TG_OP='UPDATE' THEN
    IF (OLD.id,OLD.kind,OLD.relative_path,OLD.sha256,OLD.byte_size,OLD.row_count,OLD.first_received)
       IS NOT DISTINCT FROM (NEW.id,NEW.kind,NEW.relative_path,NEW.sha256,NEW.byte_size,NEW.row_count,NEW.first_received)
    THEN RETURN NEW; END IF;
  END IF;
  PERFORM public.native_round_identity_mutation_v1();
  IF TG_OP <> 'INSERT' THEN
    PERFORM public.native_round_invalidate_artifact_key_v1(OLD.id,OLD.first_received,OLD.kind);
  END IF;
  IF TG_OP <> 'DELETE' THEN
    PERFORM public.native_round_invalidate_artifact_key_v1(NEW.id,NEW.first_received,NEW.kind);
  END IF;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION native_round_invalidate_artifact_v1() FROM PUBLIC;
CREATE TRIGGER native_round_identity_artifact
AFTER INSERT OR UPDATE OF id,kind,relative_path,sha256,byte_size,row_count,first_received OR DELETE ON artifact
FOR EACH ROW EXECUTE FUNCTION native_round_invalidate_artifact_v1();
ALTER TABLE artifact ENABLE ALWAYS TRIGGER native_round_identity_artifact;

-- The row lock is taken BEFORE the exact calculation in a separate VOLATILE
-- statement. At READ COMMITTED this gives the calculation a fresh snapshot;
-- at stricter isolation a conflicting row mutation cannot silently commit.
-- A concurrent metadata writer must invalidate this same row before commit.
CREATE FUNCTION native_round_refresh_identity_v1(identity uuid) RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE observed text; epoch text;
BEGIN
  INSERT INTO public.native_round_identity_projection(round_id)
    SELECT id FROM public.snapshot_round WHERE id=identity
    ON CONFLICT(round_id) DO NOTHING;
  PERFORM 1 FROM public.native_round_identity_projection WHERE round_id=identity FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  epoch=public.native_round_identity_guard_epoch_v1();
  observed=public.collection_round_identity_exact_v1(identity);
  UPDATE public.native_round_identity_projection
    SET input_hash=CASE WHEN epoch IS NOT NULL THEN observed END,
        guard_epoch=CASE WHEN observed IS NOT NULL THEN epoch END WHERE round_id=identity;
  RETURN observed;
END $$;
REVOKE ALL ON FUNCTION native_round_refresh_identity_v1(uuid) FROM PUBLIC;

-- New audit records must independently agree with the original exact hash,
-- even if the existing guard used a cache hit. This also fills future rows.
CREATE FUNCTION native_round_retain_audit_identity_v1() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
  IF NEW.input_hash IS DISTINCT FROM public.native_round_refresh_identity_v1(NEW.round_id) THEN
    RAISE EXCEPTION 'Collection audit requires exact closed native evidence';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION native_round_retain_audit_identity_v1() FROM PUBLIC;
CREATE TRIGGER native_round_identity_audit
AFTER INSERT ON collection_audit FOR EACH ROW EXECUTE FUNCTION native_round_retain_audit_identity_v1();
ALTER TABLE collection_audit ENABLE ALWAYS TRIGGER native_round_identity_audit;

-- The cache is not a new source of truth if an invalidation guard is missing.
-- Original roles/permissions of collection_round_identity remain unchanged;
-- the table and maintenance helpers are not granted to service roles.
CREATE FUNCTION native_round_identity_guard_epoch_v1() RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
  -- Trigger DDL (including disable/re-enable) changes its system tuple xmin
  -- or OID. A prior cache can never become valid again after guard repair.
  SELECT CASE WHEN count(*)=3 THEN encode(sha256(convert_to(
    string_agg(t.oid::text||':'||t.xmin::text||':'||p.xmin::text,',' ORDER BY t.oid), 'UTF8')),'hex') END
  FROM (VALUES
    ('public.snapshot_round'::regclass,'native_round_identity_snapshot','public.native_round_invalidate_snapshot_v1()'::regprocedure),
    ('public.artifact'::regclass,'native_round_identity_artifact','public.native_round_invalidate_artifact_v1()'::regprocedure),
    ('public.collection_audit'::regclass,'native_round_identity_audit','public.native_round_retain_audit_identity_v1()'::regprocedure)
  ) AS required(relation,name,procedure)
  JOIN pg_trigger t ON t.tgrelid=required.relation AND t.tgname=required.name
    AND t.tgfoid=required.procedure AND t.tgenabled='A' AND NOT t.tgisinternal
  JOIN pg_proc p ON p.oid=t.tgfoid
$$;
REVOKE ALL ON FUNCTION native_round_identity_guard_epoch_v1() FROM PUBLIC;

CREATE OR REPLACE FUNCTION collection_round_identity(identity uuid) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET TimeZone='UTC' SET search_path=pg_catalog,public AS $$
  SELECT coalesce((SELECT input_hash FROM public.native_round_identity_projection
    WHERE round_id=identity AND guard_epoch=public.native_round_identity_guard_epoch_v1()),
    public.collection_round_identity_exact_v1(identity))
$$;

-- The audit candidate selector can obtain the identical current hashes as
-- one bounded set, checking the trigger epoch once for the statement.
CREATE FUNCTION native_round_identity_window_v1(begins timestamptz,ends timestamptz)
RETURNS TABLE(round_id uuid,due_at timestamptz,input_hash text)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET TimeZone='UTC' SET search_path=pg_catalog,public AS $$
BEGIN
  IF begins IS NULL OR ends IS NULL OR begins>=ends OR ends-begins>interval '29 days'
     OR ends>statement_timestamp() THEN
    RAISE EXCEPTION 'Bounded original native identity window required';
  END IF;
  RETURN QUERY WITH epoch AS MATERIALIZED (SELECT public.native_round_identity_guard_epoch_v1() AS value)
    SELECT s.id,s.due_at,coalesce(p.input_hash,public.collection_round_identity_exact_v1(s.id))
    FROM public.snapshot_round s CROSS JOIN epoch
    LEFT JOIN public.native_round_identity_projection p ON p.round_id=s.id AND p.guard_epoch=epoch.value
    WHERE s.due_at>=begins AND s.due_at<ends;
END $$;
REVOKE ALL ON FUNCTION native_round_identity_window_v1(timestamptz,timestamptz) FROM PUBLIC;
DO $$ BEGIN
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_evaluator') THEN
   GRANT EXECUTE ON FUNCTION native_round_identity_window_v1(timestamptz,timestamptz) TO peritus_evaluator;
 END IF;
END $$;

-- Owner-only bounded backfill. Compute every original hash; never copy an
-- audit receipt as though it were current evidence. No resampling or new audit.
CREATE FUNCTION native_round_backfill_identity_v1(begins timestamptz,ends timestamptz,maximum integer)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE identity uuid; n integer=0; epoch text;
BEGIN
  IF maximum<1 OR maximum>512 OR begins>=ends OR ends>clock_timestamp() THEN
    RAISE EXCEPTION 'Bounded original native projection range required';
  END IF;
  epoch=public.native_round_identity_guard_epoch_v1();
  IF epoch IS NULL THEN
    RAISE EXCEPTION 'Native projection invalidation guards unavailable';
  END IF;
  FOR identity IN SELECT s.id FROM public.snapshot_round s
      LEFT JOIN public.native_round_identity_projection p ON p.round_id=s.id
      WHERE s.due_at>=begins AND s.due_at<ends
        AND (p.input_hash IS NULL OR p.guard_epoch IS DISTINCT FROM epoch)
      ORDER BY s.due_at LIMIT maximum LOOP
    IF public.native_round_refresh_identity_v1(identity) IS NOT NULL THEN n=n+1; END IF;
  END LOOP;
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION native_round_backfill_identity_v1(timestamptz,timestamptz,integer) FROM PUBLIC;
