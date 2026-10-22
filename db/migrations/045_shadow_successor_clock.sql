-- Successor creation cannot be backdated across its permanent flat predecessor.
CREATE OR REPLACE FUNCTION guard_shadow_book_lifecycle() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE predecessor record;
BEGIN
  IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Shadow lifecycle requires read committed isolation'; END IF;
  PERFORM pg_advisory_xact_lock(71933517,hashtext(NEW.wallet));
  IF EXISTS(SELECT FROM shadow_book b WHERE b.wallet=NEW.wallet AND NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=b.id)) THEN
    RAISE EXCEPTION 'Shadow wallet already has an active book';
  END IF;
  SELECT b.id,c.closed_at INTO predecessor FROM shadow_book b JOIN shadow_book_close c ON c.book_id=b.id
    WHERE b.wallet=NEW.wallet ORDER BY c.closed_at DESC,b.id DESC LIMIT 1;
  IF (NEW.manifest->>'previous_book_id')::uuid IS DISTINCT FROM predecessor.id
      OR (predecessor.id IS NOT NULL AND (NEW.manifest->>'created_at')::timestamptz<predecessor.closed_at) THEN
    RAISE EXCEPTION 'Shadow successor requires its last closed predecessor and causal creation clock';
  END IF;
  RETURN NEW;
END $$;
