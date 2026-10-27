-- Armed prospective books cannot mix labeled fixture accounting or unbound
-- targets into their forward evidence. Deferred target checking allows one
-- atomic insert of its event and native decision receipt.
CREATE FUNCTION guard_shadow_prospective_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE session record; proof jsonb; kind text=NEW.command->>'kind'; spec jsonb;
BEGIN
  SELECT s.*,c.begins_at,c.ends_at INTO session FROM shadow_session s JOIN finalist_commitment c ON c.id=s.finalist_id
    WHERE s.book_id=NEW.book_id;
  IF NOT FOUND THEN RETURN NEW; END IF;
  SELECT manifest->'spec' INTO spec FROM shadow_book WHERE id=NEW.book_id;
  IF kind IN ('cash_flow','modeled_failure') THEN RAISE EXCEPTION 'Prospective shadow refuses fixture flows and failure charges'; END IF;
  IF kind IN ('shadow_buy','shadow_sell') AND NEW.command->'quote'->>'origin' IS DISTINCT FROM 'jupiter_build' THEN
    RAISE EXCEPTION 'Prospective shadow requires original retained provider quotes';
  END IF;
  IF kind='mark' AND EXISTS(SELECT FROM jsonb_array_elements(NEW.command->'quotes') q
      WHERE q->'quote'<>'null'::jsonb AND q->'quote'->>'origin' IS DISTINCT FROM 'jupiter_build') THEN
    RAISE EXCEPTION 'Prospective shadow marks require original retained provider quotes';
  END IF;
  IF kind IN ('reserve','shadow_buy') THEN
    IF NOT EXISTS(SELECT FROM control WHERE singleton AND research_running)
        OR NEW.at<session.begins_at OR NEW.at>=session.ends_at
        OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=session.finalist_id) THEN
      RAISE EXCEPTION 'Prospective shadow entry requires enabled untouched active dates';
    END IF;
    IF kind='reserve' AND NOT EXISTS(SELECT FROM shadow_decision d WHERE d.book_id=NEW.book_id
        AND d.id=(NEW.command->'reservation'->>'target_id')::uuid AND d.target_event_id IS NOT NULL) THEN
      RAISE EXCEPTION 'Prospective shadow reservation requires its trusted native decision';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_event_prospective BEFORE INSERT ON shadow_event
  FOR EACH ROW EXECUTE FUNCTION guard_shadow_prospective_event();
CREATE FUNCTION guard_shadow_target_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.command->>'kind'='target' AND EXISTS(SELECT FROM shadow_session WHERE book_id=NEW.book_id)
      AND NOT EXISTS(SELECT FROM shadow_decision WHERE book_id=NEW.book_id AND target_event_id=NEW.id) THEN
    RAISE EXCEPTION 'Prospective shadow target requires its atomic trusted decision receipt';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER shadow_target_receipt AFTER INSERT ON shadow_event DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION guard_shadow_target_receipt();
REVOKE ALL ON FUNCTION guard_shadow_prospective_event(),guard_shadow_target_receipt() FROM PUBLIC;
