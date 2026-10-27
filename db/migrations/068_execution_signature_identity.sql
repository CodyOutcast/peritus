-- Bind canonical metadata to actual wire bytes before enforcing one physical
-- signature per original signed attempt, including disabled diagnostics.
CREATE FUNCTION execution_signed_wire_valid(w jsonb) RETURNS boolean LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE wire bytea; sig bytea;
BEGIN
 IF jsonb_typeof(w)<>'object' OR octet_length(w::text)>4096 OR (SELECT count(*) FROM jsonb_object_keys(w))<>3
   OR NOT (w ?& ARRAY['transactionBase64','signatureBase64','wireHash'])
   OR jsonb_typeof(w->'transactionBase64') IS DISTINCT FROM 'string'
   OR jsonb_typeof(w->'signatureBase64') IS DISTINCT FROM 'string'
   OR jsonb_typeof(w->'wireHash') IS DISTINCT FROM 'string' THEN RETURN false;END IF;
 wire=decode(w->>'transactionBase64','base64');sig=decode(w->>'signatureBase64','base64');
 RETURN (octet_length(wire) BETWEEN 136 AND 1232 AND octet_length(sig)=64
   AND sig<>decode(repeat('00',64),'hex')
   AND replace(encode(wire,'base64'),E'\n','')=w->>'transactionBase64'
   AND replace(encode(sig,'base64'),E'\n','')=w->>'signatureBase64'
   AND get_byte(wire,0)=1 AND get_byte(wire,65)=128 AND get_byte(wire,66)=1 AND get_byte(wire,67)=0
   AND substring(wire FROM 2 FOR 64)=sig AND encode(sha256(wire),'hex')=w->>'wireHash') IS TRUE;
EXCEPTION WHEN OTHERS THEN RETURN false;
END $$;
-- Refuse incompatible upgrades; never delete immutable historical evidence or
-- silently choose an intent when old disabled fixtures claimed the same bytes.
DO $$ BEGIN
 IF EXISTS(SELECT FROM execution_journal WHERE payload->'command'->>'kind'='signed'
   AND execution_signed_wire_valid(payload->'command'->'wire') IS NOT TRUE) THEN
  RAISE EXCEPTION 'Invalid historical signed envelope requires review; journal evidence is preserved';
 END IF;
 IF EXISTS(SELECT FROM execution_journal WHERE payload->'command'->>'kind'='signed'
   GROUP BY payload->'command'->'wire'->>'signatureBase64' HAVING count(*)>1) THEN
  RAISE EXCEPTION 'Duplicate historical signature claims require explicit review; journal evidence is preserved';
 END IF;
END $$;
CREATE UNIQUE INDEX execution_physical_signature_once ON execution_journal
 ((payload->'command'->'wire'->>'signatureBase64')) WHERE payload->'command'->>'kind'='signed';
CREATE FUNCTION guard_execution_signed_envelope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE before_state jsonb; w jsonb; wire bytea;
BEGIN
 IF NEW.payload->'command'->>'kind'='signed' THEN
  w=NEW.payload->'command'->'wire';
  SELECT payload->'projection' INTO STRICT before_state FROM execution_journal
    WHERE intent_id=NEW.intent_id AND sequence=NEW.sequence-1;
  IF execution_signed_wire_valid(w) IS NOT TRUE OR before_state->>'phase' IS DISTINCT FROM 'simulated'
    OR NEW.payload->'projection'->'wire' IS DISTINCT FROM w
    OR NEW.payload->'projection'->'candidate' IS DISTINCT FROM before_state->'candidate' THEN
   RAISE EXCEPTION 'Signed metadata must bind the original simulated wire and one physical signature';
  END IF;
  wire=decode(w->>'transactionBase64','base64');
  IF encode(sha256(substring(wire FROM 66)),'hex') IS DISTINCT FROM before_state->'candidate'->>'messageHash'
    OR encode(sha256(substring(wire FROM 1 FOR 1)||decode(repeat('00',64),'hex')||substring(wire FROM 66)),'hex')
      IS DISTINCT FROM before_state->'candidate'->>'unsignedWireHash' THEN
   RAISE EXCEPTION 'Signed bytes differ from the original simulated candidate';
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_signed_envelope_guard BEFORE INSERT ON execution_journal
 FOR EACH ROW EXECUTE FUNCTION guard_execution_signed_envelope();
REVOKE ALL ON FUNCTION execution_signed_wire_valid(jsonb),guard_execution_signed_envelope() FROM PUBLIC;
-- This index/guard does not verify Ed25519, effects, live validity or activation.
