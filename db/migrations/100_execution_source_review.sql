-- Explicit owner compatibility review; permanent books and events never change.
CREATE TABLE execution_source_review (
 id uuid PRIMARY KEY REFERENCES execution_control_event(id) DEFERRABLE INITIALLY DEFERRED,
 wallet text NOT NULL REFERENCES execution_wallet_book(wallet),
 sequence bigint NOT NULL CHECK(sequence>0),
 previous_hash text NOT NULL CHECK(previous_hash~'^[0-9a-f]{64}$'),
 packet jsonb NOT NULL CHECK(octet_length(packet::text)<=65536),
 canonical_packet text NOT NULL CHECK(octet_length(canonical_packet)<=65536),
 packet_hash text NOT NULL CHECK(packet_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(wallet,sequence)
);
CREATE TRIGGER execution_source_review_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_source_review
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_source_review() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous execution_source_review; c control; w execution_wallet_book; r execution_risk_book;
BEGIN
 IF NOT (current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='execution_source_review'::regclass))
   AND (session_user=current_user OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user))) THEN
   RAISE EXCEPTION 'Source compatibility review requires the database owner'; END IF;
 PERFORM pg_advisory_xact_lock(71933540,hashtext(NEW.wallet));
 SELECT * INTO STRICT c FROM control WHERE singleton FOR UPDATE;
 SELECT * INTO STRICT w FROM execution_wallet_book WHERE wallet=NEW.wallet FOR UPDATE;
 SELECT * INTO STRICT r FROM execution_risk_book WHERE wallet=NEW.wallet FOR UPDATE;
 SELECT * INTO previous FROM execution_source_review WHERE wallet=NEW.wallet ORDER BY sequence DESC LIMIT 1;
 IF (c.execution_mode NOT IN ('disabled','shadow','halted') OR c.execution_wallet IS DISTINCT FROM NEW.wallet
   OR NEW.sequence<>coalesce(previous.sequence,0)+1 OR NEW.previous_hash<>coalesce(previous.packet_hash,repeat('0',64))
   OR NEW.canonical_packet::jsonb IS DISTINCT FROM NEW.packet
   OR NEW.packet_hash<>encode(sha256(convert_to(NEW.canonical_packet,'UTF8')),'hex')
   OR NEW.packet->>'version' IS DISTINCT FROM 'execution_source_review_v1'
   OR NEW.packet->'request'->>'id' IS DISTINCT FROM NEW.id::text
   OR NEW.packet->'request'->>'wallet' IS DISTINCT FROM NEW.wallet
   OR NEW.packet->'request'->>'action' IS DISTINCT FROM 'review_source'
   OR (NEW.packet->'request'->>'expected_revision')::bigint IS DISTINCT FROM c.execution_revision
   OR (NEW.packet->'request'->>'expected_review_sequence')::bigint IS DISTINCT FROM coalesce(previous.sequence,0)
   OR NEW.packet->'request'->>'previous_review_hash' IS DISTINCT FROM NEW.previous_hash
   OR NEW.packet->>'wallet_manifest_hash' IS DISTINCT FROM w.manifest_hash
   OR NEW.packet->>'risk_manifest_hash' IS DISTINCT FROM r.manifest_hash
   OR NEW.packet->'request'->>'wallet_head_hash' IS DISTINCT FROM w.head_hash
   OR NEW.packet->'request'->>'risk_head_hash' IS DISTINCT FROM r.head_hash
   OR (NEW.packet->>'wallet_sequence')::bigint IS DISTINCT FROM w.sequence
   OR (NEW.packet->>'risk_sequence')::bigint IS DISTINCT FROM r.sequence
   OR NEW.packet->>'from_wallet_review' IS DISTINCT FROM coalesce(previous.packet->>'to_wallet_review',w.manifest->>'review_hash')
   OR NEW.packet->>'from_risk_review' IS DISTINCT FROM coalesce(previous.packet->>'to_risk_review',r.manifest->>'review_hash')
   OR NEW.packet->>'to_wallet_review'!~'^[0-9a-f]{64}$' OR NEW.packet->>'to_risk_review'!~'^[0-9a-f]{64}$'
   OR NEW.packet->>'wallet_state_hash'!~'^[0-9a-f]{64}$' OR NEW.packet->>'risk_state_hash'!~'^[0-9a-f]{64}$') IS NOT FALSE THEN
   RAISE EXCEPTION 'Source review requires original restricted authority, book heads and predecessor'; END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_source_review_guard BEFORE INSERT ON execution_source_review
 FOR EACH ROW EXECUTE FUNCTION guard_execution_source_review();
REVOKE ALL ON execution_source_review FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_source_review() FROM PUBLIC;

-- Extend the original owner chain, retaining the exact old branches. A source
-- review changes only engineering identity in its existing envelope; it grants
-- no capital, release, mode change, stop clearance or financial history reset.
DO $$
DECLARE definition text; original text;
BEGIN
 definition=pg_get_functiondef('guard_execution_control_event()'::regprocedure);
 original=$old$action NOT IN ('approve_envelope','activate','restrict')$old$;
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'source_review_control_actions'; END IF;
 definition=replace(definition,original,$new$action NOT IN ('approve_envelope','activate','restrict','review_source')$new$);
 original=$old$ ELSE
   IF s->'envelope' IS DISTINCT FROM c.execution_envelope OR s->>'engineering_hash' IS DISTINCT FROM c.execution_engineering_hash THEN$old$;
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'source_review_control_original'; END IF;
 definition=replace(definition,original,$new$ ELSIF action='review_source' THEN
   IF c.execution_mode NOT IN ('disabled','shadow','halted')
     OR (s-ARRAY['envelope','engineering_hash']) IS DISTINCT FROM
       (jsonb_build_object('version','execution_authority_v1','wallet',c.execution_wallet,'mode',c.execution_mode,
         'capital_lamports',c.authorized_capital::text,'release_id',c.execution_release_id::text,
         'signing_authorized',false,'submission_authorized',false)-ARRAY['envelope','engineering_hash'])
     OR ((s->'envelope')-'engineering_hash') IS DISTINCT FROM (c.execution_envelope-'engineering_hash')
     OR s->'envelope'->>'engineering_hash' IS DISTINCT FROM s->>'engineering_hash'
     OR NOT EXISTS(SELECT FROM execution_source_review x WHERE x.id=NEW.id AND x.wallet=NEW.wallet
       AND x.packet->'request'=NEW.command AND x.packet->'request'->>'engineering_hash'=s->>'engineering_hash'
       AND NEW.evidence=jsonb_build_object('source_review_hash',x.packet_hash)) THEN
     RAISE EXCEPTION 'Source review cannot change authority, envelope bounds or original books'; END IF;
 ELSE
   IF s->'envelope' IS DISTINCT FROM c.execution_envelope OR s->>'engineering_hash' IS DISTINCT FROM c.execution_engineering_hash THEN$new$);
 EXECUTE definition;
END $$;
