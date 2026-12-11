"""Exact native metadata projection: original hash, mutation and concurrency.

These are engineering fixtures, never alpha evidence.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import time
import uuid

import psycopg
import pytest


def native(conn,*,snapshot=True):
    due=datetime.now(timezone.utc).replace(second=0,microsecond=0)-timedelta(days=1)
    raw,derived=uuid.uuid4(),uuid.uuid4()
    receipt=due+timedelta(seconds=10)
    def artifact(identity,kind,at,sha='a'):
        conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received,last_received)
                     VALUES(%s,%s,%s,%s,1,1,%s,%s)''',
                     (identity,kind,'fixture/'+str(identity),sha*64,at,at))
    artifact(raw,'raw_snapshot',receipt)
    ident=(raw,due,receipt)
    if snapshot:
        insert_snapshot(conn,ident)
        artifact(derived,'pool_snapshots',receipt)
    return raw,derived,due,receipt


def insert_snapshot(conn,identity):
    raw,due,receipt=identity
    conn.execute('''INSERT INTO snapshot_round(id,decided_at,due_at,policy_version,selected_pools,
        candidate_count,refreshed_count) VALUES(%s,%s,%s,'fixture',ARRAY['a','b'],2,2)''',(raw,receipt,due))


def exact(conn,raw):
    return conn.execute('SELECT collection_round_identity_exact_v1(%s)',(raw,)).fetchone()[0]


def observed(conn,raw):
    return conn.execute('SELECT collection_round_identity(%s)',(raw,)).fetchone()[0]


def cache(conn,raw):
    return conn.execute('SELECT input_hash,guard_epoch FROM native_round_identity_projection WHERE round_id=%s',(raw,)).fetchone()


def refresh(conn,raw):
    assert conn.execute('SELECT native_round_refresh_identity_v1(%s)',(raw,)).fetchone()[0]==exact(conn,raw)
    assert cache(conn,raw)[0]==observed(conn,raw)==exact(conn,raw)


def test_exact_utc_hash_and_all_identity_mutations_invalidate(database):
    with psycopg.connect(database) as c:
        assert c.info.dbname=='peritus_test'
        raw,derived,due,receipt=native(c)
        assert cache(c,raw)==(None,None)
        first=exact(c,raw);assert observed(c,raw)==first
        assert c.execute('SELECT native_round_backfill_identity_v1(%s,%s,1)',(due,due+timedelta(minutes=1))).fetchone()==(1,)
        assert cache(c,raw)[0]==first
        c.execute("SET LOCAL TIME ZONE 'Asia/Shanghai'")
        assert observed(c,raw)==exact(c,raw)==first
        # Archive status is checked independently by the unchanged readiness
        # query. It isn't an input identity field and need not invalidate SHA.
        c.execute("UPDATE artifact SET verified_remote_at=now(),remote_key='fixture' WHERE id=%s",(derived,))
        assert cache(c,raw)[0]==first
        for sql,args in [
            ('UPDATE artifact SET sha256=%s WHERE id=%s',('b'*64,derived)),
            ('UPDATE artifact SET row_count=2 WHERE id=%s',(raw,)),
            ('UPDATE snapshot_round SET selected_pools=ARRAY[\'x\',\'y\'] WHERE id=%s',(raw,)),
            ('UPDATE artifact SET first_received=%s WHERE id=%s',(receipt+timedelta(seconds=1),derived)),
            ('UPDATE artifact SET first_received=%s WHERE id=%s',(receipt,derived)),
            ('UPDATE artifact SET kind=\'pool_activity\' WHERE id=%s',(derived,)),
            ('DELETE FROM artifact WHERE id=%s',(derived,)),
        ]:
            old=observed(c,raw)
            c.execute(sql,args)
            assert cache(c,raw)==(None,None)
            assert observed(c,raw)==exact(c,raw)!=old
            refresh(c,raw)
        new=uuid.uuid4()
        c.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received)
            VALUES(%s,'pool_scout',%s,%s,10,2,%s)''',(new,'fixture/'+str(new),'c'*64,receipt))
        assert cache(c,raw)==(None,None)
        assert observed(c,raw)==exact(c,raw)
        refresh(c,raw)
        unknown=uuid.uuid4()
        assert observed(c,unknown) is None
        for table in ('native_round_identity_projection','native_round_identity_mutation'):
            assert not c.execute("SELECT has_table_privilege('peritus_evaluator',%s,'UPDATE')",(table,)).fetchone()[0]
        assert not c.execute("SELECT has_function_privilege('peritus_evaluator','native_round_refresh_identity_v1(uuid)','EXECUTE')").fetchone()[0]


def test_disabled_and_reenabled_trigger_never_revives_old_epoch(database):
    with psycopg.connect(database) as c:
        raw,derived,_,_=native(c);refresh(c,raw);old,epoch=cache(c,raw)
        c.commit()  # Distinct DDL transaction must not reuse the prior epoch.
        c.execute('ALTER TABLE artifact DISABLE TRIGGER native_round_identity_artifact')
        c.execute('UPDATE artifact SET sha256=%s WHERE id=%s',('d'*64,derived))
        assert cache(c,raw)==(old,epoch)
        assert observed(c,raw)==exact(c,raw)!=old
        c.execute('ALTER TABLE artifact ENABLE ALWAYS TRIGGER native_round_identity_artifact')
        assert cache(c,raw)==(old,epoch)
        assert c.execute('SELECT native_round_identity_guard_epoch_v1()').fetchone()[0]!=epoch
        assert observed(c,raw)==exact(c,raw)!=old
        refresh(c,raw)


def test_concurrent_mutation_cannot_commit_stale_cached_hash(database):
    with psycopg.connect(database) as c:
        raw,derived,_,_=native(c);refresh(c,raw)
    with psycopg.connect(database) as fill,ThreadPoolExecutor(max_workers=1) as thread:
        fill.execute('SELECT 1 FROM native_round_identity_projection WHERE round_id=%s FOR UPDATE',(raw,))
        def mutate():
            with psycopg.connect(database) as c:
                c.execute("SET LOCAL statement_timeout='5s'")
                c.execute('UPDATE artifact SET sha256=%s WHERE id=%s',('e'*64,derived))
        task=thread.submit(mutate)
        time.sleep(.08)
        # The mutation is not committed while the refresh owns the row. Its
        # invalidation occurs after we commit, before the mutation commits.
        refresh(fill,raw)
        fill.commit();task.result(timeout=6)
    with psycopg.connect(database) as c:
        assert cache(c,raw)==(None,None)
        refresh(c,raw)
    with psycopg.connect(database) as writer,ThreadPoolExecutor(max_workers=1) as thread:
        writer.execute('UPDATE artifact SET sha256=%s WHERE id=%s',('7'*64,derived))
        def refill():
            with psycopg.connect(database) as c:
                c.execute("SET LOCAL statement_timeout='5s'")
                return c.execute('SELECT native_round_refresh_identity_v1(%s)',(raw,)).fetchone()[0]
        task=thread.submit(refill)
        time.sleep(.08)
        writer.commit()
        new=task.result(timeout=6)
    with psycopg.connect(database) as c:
        assert new==cache(c,raw)[0]==exact(c,raw)==observed(c,raw)


def test_concurrent_snapshot_creation_and_receipt_insert_invalidate(database):
    with psycopg.connect(database) as c:
        raw,derived,due,receipt=native(c,snapshot=False)
    with psycopg.connect(database) as creator,ThreadPoolExecutor(max_workers=1) as thread:
        insert_snapshot(creator,(raw,due,receipt))
        def insert():
            with psycopg.connect(database) as c:
                c.execute("SET LOCAL statement_timeout='5s'")
                c.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received)
                            VALUES(%s,'pool_snapshots',%s,%s,1,1,%s)''',
                            (derived,'fixture/'+str(derived),'f'*64,receipt))
        task=thread.submit(insert)
        time.sleep(.08)
        creator.commit();task.result(timeout=6)
    with psycopg.connect(database) as c:
        refresh(c,raw)
        assert observed(c,raw)==exact(c,raw)


@pytest.mark.asyncio
async def test_bounded_set_selector_matches_original_before_and_after_prune(database):
    from psycopg.rows import dict_row
    from peritus.operations.integrity_task import records,records_legacy
    version='1'*64
    with psycopg.connect(database) as c:
        raw,derived,due,_=native(c);refresh(c,raw)
    async with await psycopg.AsyncConnection.connect(database,row_factory=dict_row) as c:
        old=await records_legacy(c,version);new=await records(c,version)
        assert old==new and len(new)==1 and new[0]['id']==raw
        await c.execute('UPDATE artifact SET local_pruned_at=now() WHERE id=%s',(derived,))
        assert await records_legacy(c,version)==await records(c,version)==[]
        with pytest.raises(psycopg.errors.RaiseException):
            await c.execute("SELECT * FROM native_round_identity_window_v1(now()-interval '30 days',now())")
