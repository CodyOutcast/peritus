-- One active modeled book per wallet, with permanent flat predecessor receipts.
-- A new candidate never overlaps or silently resets an existing book.
CREATE TABLE shadow_book_close (
  book_id uuid PRIMARY KEY REFERENCES shadow_book(id),
  sequence integer NOT NULL CHECK(sequence BETWEEN 0 AND 100000),
  head_hash text NOT NULL CHECK(head_hash~'^[0-9a-f]{64}$'),
  projection_hash text NOT NULL CHECK(projection_hash~'^[0-9a-f]{64}$'),
  reason text NOT NULL CHECK(reason IN ('completed','abandoned','capacity','source_upgrade')),
  closed_at timestamptz NOT NULL,
  projection jsonb NOT NULL CHECK(octet_length(projection::text)<=65536)
);
CREATE TRIGGER shadow_book_close_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_book_close
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_shadow_book_close() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE book shadow_book; prior shadow_event; expected jsonb; cash text;
BEGIN
  IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Shadow lifecycle requires read committed isolation'; END IF;
  SELECT * INTO STRICT book FROM shadow_book WHERE id=NEW.book_id FOR UPDATE;
  PERFORM pg_advisory_xact_lock(71933517,hashtext(book.wallet));
  SELECT * INTO prior FROM shadow_event WHERE book_id=book.id ORDER BY sequence DESC LIMIT 1;
  IF prior.id IS NOT NULL THEN expected=prior.projection;
  ELSIF book.manifest->>'version'='shadow_book_native_sol_v2' THEN expected=shadow_v2_initial(book.manifest);
  ELSE
    cash=book.manifest->'spec'->>'initial_cash_units';
    expected=jsonb_build_object('version','shadow_reservation_projection_v1','account_currency','SOL',
      'cash_lamports',cash,'reserved_lamports','0','available_lamports',cash,'target',NULL,'entries','[]'::jsonb,
      'positions','[]'::jsonb,'quote_shadow_accepted',false,'fill_authorized',false,'trading_authorized',false);
  END IF;
  IF NEW.sequence<>coalesce(prior.sequence,0) OR NEW.head_hash<>coalesce(prior.event_hash,book.book_hash)
      OR NEW.projection IS DISTINCT FROM expected
      OR (prior.id IS NOT NULL AND NEW.projection_hash<>prior.projection_hash)
      OR NEW.closed_at<coalesce(prior.at,(book.manifest->>'created_at')::timestamptz) OR NEW.closed_at>clock_timestamp()
      OR expected->'entries' IS DISTINCT FROM '[]'::jsonb OR expected->'positions' IS DISTINCT FROM '[]'::jsonb THEN
    RAISE EXCEPTION 'Shadow close requires the exact flat terminal book with no pending entries';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_book_close_guard BEFORE INSERT ON shadow_book_close
  FOR EACH ROW EXECUTE FUNCTION guard_shadow_book_close();

CREATE FUNCTION guard_closed_shadow_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM id FROM shadow_book WHERE id=NEW.book_id FOR UPDATE;
  IF EXISTS(SELECT FROM shadow_book_close WHERE book_id=NEW.book_id) THEN RAISE EXCEPTION 'Shadow book is closed'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_event_closed BEFORE INSERT ON shadow_event
  FOR EACH ROW EXECUTE FUNCTION guard_closed_shadow_event();

CREATE FUNCTION guard_shadow_book_lifecycle() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE predecessor uuid;
BEGIN
  IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Shadow lifecycle requires read committed isolation'; END IF;
  PERFORM pg_advisory_xact_lock(71933517,hashtext(NEW.wallet));
  IF EXISTS(SELECT FROM shadow_book b WHERE b.wallet=NEW.wallet AND NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=b.id)) THEN
    RAISE EXCEPTION 'Shadow wallet already has an active book';
  END IF;
  SELECT b.id INTO predecessor FROM shadow_book b JOIN shadow_book_close c ON c.book_id=b.id
    WHERE b.wallet=NEW.wallet ORDER BY c.closed_at DESC,b.id DESC LIMIT 1;
  IF (NEW.manifest->>'previous_book_id')::uuid IS DISTINCT FROM predecessor THEN
    RAISE EXCEPTION 'Shadow successor requires its last closed predecessor';
  END IF;
  RETURN NEW;
END $$;
ALTER TABLE shadow_book DROP CONSTRAINT shadow_book_wallet_key;
CREATE INDEX shadow_book_wallet_history ON shadow_book(wallet);
CREATE UNIQUE INDEX shadow_book_successor_once ON shadow_book((manifest->>'previous_book_id')) WHERE manifest->>'previous_book_id' IS NOT NULL;
CREATE TRIGGER shadow_book_single_active BEFORE INSERT ON shadow_book
  FOR EACH ROW EXECUTE FUNCTION guard_shadow_book_lifecycle();
REVOKE ALL ON FUNCTION guard_shadow_book_close(),guard_closed_shadow_event(),guard_shadow_book_lifecycle() FROM PUBLIC;
