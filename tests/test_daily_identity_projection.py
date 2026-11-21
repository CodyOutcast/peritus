"""Same current-input proof semantics for the bounded daily monitor projection."""
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest


@pytest.mark.parametrize('mutation',['none','root_hash','derived_hash','derived_receipt','pool_set','policy','clock'])
def test_inline_daily_identity_matches_original_with_mutated_native_inputs(settings,mutation):
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        assert c.info.dbname=='peritus_test'
        today=c.execute("SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS day").fetchone()['day']
        due=c.execute("SELECT (%s::date-1)::timestamp AT TIME ZONE 'Asia/Shanghai' AS at",(today,)).fetchone()['at']
        root,derived=uuid.uuid4(),uuid.uuid4()
        for ident,kind in [(root,'pool_snapshots'),(derived,'quote_marks')]:
            c.execute("INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received) VALUES(%s,%s,%s,%s,10,0,%s)",(ident,kind,str(ident),'0'*64,due))
        c.execute("INSERT INTO snapshot_round(id,due_at,decided_at,policy_version,selected_pools,candidate_count,refreshed_count) VALUES(%s,%s,%s,'fixture','{}',0,0)",(root,due,due))
        c.execute("INSERT INTO service_status(name,state,summary,details) VALUES('collection_integrity','healthy','Labelled proof fixture','{\"auditor_hash\":\"ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff\"}')")
        c.execute("INSERT INTO collection_audit(round_id,auditor_hash,input_hash,outcome,observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark) VALUES(%s,'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',collection_round_identity(%s),'passed',0,0,0,0,false)",(root,root))
        if mutation=='root_hash':c.execute("UPDATE artifact SET sha256=repeat('1',64) WHERE id=%s",(root,))
        if mutation=='derived_hash':c.execute("UPDATE artifact SET sha256=repeat('2',64) WHERE id=%s",(derived,))
        if mutation=='derived_receipt':c.execute("UPDATE artifact SET first_received=first_received+interval '1 second' WHERE id=%s",(derived,))
        if mutation=='pool_set':c.execute("UPDATE snapshot_round SET selected_pools=ARRAY['labelled-pool'] WHERE id=%s",(root,))
        if mutation=='policy':c.execute("UPDATE snapshot_round SET policy_version='other-fixture' WHERE id=%s",(root,))
        if mutation=='clock':c.execute("UPDATE snapshot_round SET decided_at=decided_at+interval '1 second' WHERE id=%s",(root,))
        current=c.execute("SELECT pg_get_functiondef('collection_daily_evidence(date)'::regprocedure) AS value").fetchone()['value']
        old=Path('db/migrations/118_bounded_daily_projection.sql').read_text()
        c.execute(old[old.index('CREATE OR REPLACE FUNCTION'):])
        before=c.execute('SELECT collection_daily_evidence(%s::date-1) AS value',(today,)).fetchone()['value']
        c.execute(current)
        after=c.execute('SELECT collection_daily_evidence(%s::date-1) AS value',(today,)).fetchone()['value']
        for value in (before,after):value.pop('database_bytes')
        assert before==after
        assert after['audit']['passed']==(1 if mutation=='none' else 0)
