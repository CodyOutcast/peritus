"""Daily monitoring retains every original inline-evidence field."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import psycopg
from psycopg.types.json import Jsonb
from test_native_round_identity_projection import native,exact,cache,refresh


def test_daily_projection_matches_original_with_cached_dirty_and_repaired_guard(database):
    with psycopg.connect(database) as c:
        assert c.info.dbname=='peritus_test'
        old=Path('db/migrations/119_collection_daily_inline_identity.sql').read_text()
        old=old.replace('collection_daily_evidence(requested_day date)','collection_daily_evidence_inline_fixture(requested_day date)',1)
        c.execute(old)
        raw,derived,due,_=native(c)
        day=due.astimezone(ZoneInfo('Asia/Shanghai')).date()
        version='a'*64
        c.execute("""INSERT INTO service_status(name,state,summary,details)
                     VALUES('collection_integrity','ready','fixture',%s)""",(Jsonb({'auditor_hash':version}),))
        c.execute("""INSERT INTO collection_audit(round_id,auditor_hash,input_hash,outcome,
            observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark)
            VALUES(%s,%s,%s,'passed',2,2,0,0,false)""",(raw,version,exact(c,raw)))
        assert cache(c,raw)[0] is not None
        def compare(day):
            row=c.execute('SELECT collection_daily_evidence_inline_fixture(%s),collection_daily_evidence(%s)',(day,day)).fetchone()
            assert row[0]==row[1]
            return row[1]
        assert compare(day)['audit']['passed']==1
        c.execute("UPDATE artifact SET sha256=%s WHERE id=%s",('b'*64,derived))
        assert cache(c,raw)==(None,None)
        assert compare(day)['audit']['passed']==0
        refresh(c,raw)
        c.commit()
        c.execute('ALTER TABLE artifact DISABLE TRIGGER native_round_identity_artifact')
        c.execute("UPDATE artifact SET sha256=%s WHERE id=%s",('c'*64,derived))
        c.execute('ALTER TABLE artifact ENABLE ALWAYS TRIGGER native_round_identity_artifact')
        assert compare(day)['audit']['passed']==0
        compare(datetime.now(ZoneInfo('Asia/Shanghai')).date())
