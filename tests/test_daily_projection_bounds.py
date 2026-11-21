"""Exact daily-evidence equivalence; labelled test DB data, no provider I/O."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import uuid
import psycopg
import pytest


@pytest.mark.parametrize('days_ago',[0,1])
def test_indexed_daily_projection_preserves_every_original_fact(database,days_ago):
    with psycopg.connect(database) as c:
        now=c.execute('SELECT now()').fetchone()[0];due=now.replace(second=0,microsecond=0)-timedelta(minutes=2)
        for n,valid in enumerate((True,False)):
            identity=uuid.uuid4();at=due-timedelta(minutes=n)
            c.execute("""INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received,last_received,verified_remote_at)
                VALUES(%s,'helius_snapshot',%s,%s,%s,1,%s,%s,%s)""",
                (identity,'labeled-daily-fixture/'+str(identity),'a'*64,123+n,at,at,now if valid else None))
            c.execute('''INSERT INTO snapshot_round(id,due_at,decided_at,policy_version,selected_pools,candidate_count,refreshed_count)
                VALUES(%s,%s,%s,%s,'{}',0,0)''',(identity,at,at+timedelta(seconds=5) if valid else at-timedelta(seconds=1),'b'*64))
        day=c.execute("SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date-%s",(days_ago,)).fetchone()[0]
        reviewed=c.execute("SELECT pg_get_functiondef('collection_daily_evidence(date)'::regprocedure)").fetchone()[0]
        legacy=Path('db/migrations/102_collection_daily_evidence.sql').read_text()
        legacy=legacy[legacy.index('CREATE FUNCTION'):legacy.index('REVOKE ALL')].replace('CREATE FUNCTION','CREATE OR REPLACE FUNCTION',1)
        c.execute(legacy);before=c.execute('SELECT collection_daily_evidence(%s)',(day,)).fetchone()[0]
        c.execute(reviewed);after=c.execute('SELECT collection_daily_evidence(%s)',(day,)).fetchone()[0]
        # Index/catalog storage is operational size, not an altered capture fact.
        before.pop('database_bytes');after.pop('database_bytes')
        assert before==after
        assert c.execute("SELECT count(*) FROM pg_index WHERE indexrelid IN ('artifact_created_daily'::regclass,'activity_issue_daily'::regclass) AND indisvalid AND indisready").fetchone()==(2,)
