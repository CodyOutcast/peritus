-- Explicit prospective buy-ceiling contract. Version-one immutable intents and
-- saved projections keep their original exact-input reader. No authority grant.
CREATE OR REPLACE FUNCTION guard_execution_intent() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF pg_trigger_depth()<>2 OR NEW.id<>OLD.id OR NEW.identity_hash<>OLD.identity_hash OR NEW.wallet<>OLD.wallet
   OR NEW.intent<>OLD.intent OR NEW.intent_hash<>OLD.intent_hash OR NEW.created_at<>OLD.created_at
   OR NEW.trading_authorized<>OLD.trading_authorized OR NEW.sequence<>OLD.sequence+1 THEN
   RAISE EXCEPTION 'Execution root changes require an appended journal event';
  END IF;
 ELSE
  IF NEW.phase<>'reserved' OR NEW.sequence<>0 OR NEW.head_hash<>NEW.intent_hash
   OR NOT coalesce(NEW.intent->>'version' IN ('execution_intent_v1','execution_intent_v2'),false)
   OR NEW.intent->>'wallet' IS DISTINCT FROM NEW.wallet THEN
   RAISE EXCEPTION 'Execution root must start reserved without authority';
  END IF;
 END IF;
 RETURN NEW;
END $$;
