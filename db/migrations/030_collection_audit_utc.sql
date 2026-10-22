-- Timestamptz JSON uses the session timezone. Bind native evidence identity to
-- UTC so restart/restore under a differently configured role cannot change it.
ALTER FUNCTION collection_round_identity(uuid) SET timezone TO 'UTC';
