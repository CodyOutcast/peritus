"""Exact archive predicate remains independent of the native identity cache."""
from datetime import timedelta
from pathlib import Path
import psycopg
from test_native_round_identity_projection import native,exact,refresh,cache


ARCHIVED="""SELECT NOT EXISTS (SELECT FROM artifact p JOIN artifact raw ON raw.id=s.id
WHERE (p.id=s.id OR (p.first_received=raw.first_received AND p.kind IN
('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')))
AND (p.verified_remote_at IS NULL OR p.remote_key IS DISTINCT FROM 'peritus/'||p.relative_path))
FROM snapshot_round s WHERE s.id=%s"""


def test_archive_indexes_preserve_exact_proof_mutations_and_prior_native_hash(database):
    with psycopg.connect(database) as c:
        assert c.info.dbname=='peritus_test'
        raw,derived,due,receipt=native(c);refresh(c,raw)
        identity=exact(c,raw)
        def observed():return c.execute(ARCHIVED,(raw,)).fetchone()[0]
        assert observed() is False
        c.execute("UPDATE artifact SET remote_key='peritus/'||relative_path,verified_remote_at=now()")
        assert observed() is True
        c.execute("UPDATE artifact SET remote_key='peritus/wrong-original' WHERE id=%s",(derived,))
        assert observed() is False
        assert cache(c,raw)[0]==identity
        c.execute("UPDATE artifact SET remote_key='peritus/'||relative_path WHERE id=%s",(derived,))
        c.execute('UPDATE artifact SET verified_remote_at=NULL WHERE id=%s',(raw,))
        assert observed() is False
        c.execute('UPDATE artifact SET verified_remote_at=now() WHERE id=%s',(raw,))
        assert observed() is True
        # A derived artifact for a different receipt cannot invalidate this
        # round. Move it back to its actual original receipt to test the OR.
        c.execute('UPDATE artifact SET first_received=%s,verified_remote_at=NULL WHERE id=%s',
                  (receipt+timedelta(minutes=1),derived))
        assert observed() is True
        c.execute('UPDATE artifact SET first_received=%s WHERE id=%s',(receipt,derived))
        assert observed() is False
        assert c.execute("""SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
            WHERE c.relname IN ('artifact_native_invalid_archive_id','artifact_native_invalid_archive_receipt')
            AND i.indisvalid AND i.indisready""").fetchone()==(2,)
        # Independently compare the unchanged query without either access
        # path on this disposable test schema, then apply exact migration.
        c.execute('DROP INDEX artifact_native_invalid_archive_id,artifact_native_invalid_archive_receipt')
        assert observed() is False
        c.execute(Path('db/migrations/138_native_archive_proof_indexes.sql').read_text())
        assert observed() is False
