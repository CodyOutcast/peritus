"""Private immutable publication mechanics; synthetic fixtures are unqualified."""
from datetime import datetime,timedelta,timezone
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import shadow,shadow_forward,shadow_operations as ops,shadow_publication as publication
from peritus.operations import shadow_archive,job_archive,hydrate
from peritus.research.files import checksum
from test_capture_boundary import ROLE,install_grants
from test_private_evaluation import local_settings
from test_shadow_forward import elapsed_session
from test_job_archive import store


def publication_restore_sql():
    # The elapsed calendar/validation fixture is synthetic rather than a full
    # accepted financial packet. Exercise this actual restore-recipe block;
    # unrelated full-host acceptance is not inferred from the fixture.
    source=Path('deploy/restore-check.sh').read_text()
    start=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='055_shadow_publication.sql')")
    end=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='022_model_operations.sql')",start)
    return 'DO $$ BEGIN\n'+source[start:end]+'END $$;'


async def finished_fixture(settings,monkeypatch):
    """Owner-only elapsed-period fixture; never accepted prospective history."""
    settings=local_settings(settings)
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    monkeypatch.setattr(publication,'check_boundary',lambda _: {'state':'passed'})
    # The real arming/complete-period gates have no runtime clock override.
    # Shift only the test commitment to an elapsed empty period for sealing.
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE finalist_commitment DISABLE TRIGGER finalist_commitment_permanent')
        conn.execute("UPDATE finalist_commitment SET begins_at=begins_at-interval '4 days',ends_at=ends_at-interval '4 days',committed_at=committed_at-interval '4 days'")
        conn.execute('ALTER TABLE finalist_commitment ENABLE TRIGGER finalist_commitment_permanent')
    return settings,identity


@pytest.mark.asyncio
async def test_future_period_cannot_publish_or_disclose_and_schema_has_no_qualification_bypass(settings,monkeypatch):
    settings,_,identity,_=await elapsed_session(local_settings(settings),monkeypatch)
    monkeypatch.setattr(publication,'check_boundary',lambda _: {'state':'passed'})
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(ValueError,match='complete_period'):await publication.publish(pool,settings,identity)
        with psycopg.connect(settings.database_dsn) as conn:
            conn.execute(publication_restore_sql())
            assert conn.execute('SELECT count(*) FROM shadow_publication').fetchone()==(0,)
            assert conn.execute("SELECT count(*) FROM research_disclosure WHERE kind='released_shadow'").fetchone()==(0,)


@pytest.mark.asyncio
async def test_original_packet_discloses_once_retains_all_evidence_and_duplicate_does_not_recompute(settings,monkeypatch):
    settings,identity=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        first=await publication.publish(pool,settings,identity)
        assert first['state']=='published_unqualified' and not first['qualification_eligible']
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM shadow_publication')).fetchone()
            publication.verify_publication(row)
            assert row['report']['period_closed'] and not row['report']['coverage_complete']
            assert row['report']['numeric_gate']['outcome']=='insufficient_evidence'
            disclosure=await (await conn.execute("SELECT * FROM research_disclosure WHERE kind='released_shadow'")).fetchone()
            assert disclosure['commitment_id']==row['finalist_id']
            assert (await (await conn.execute('SELECT count(*) AS n FROM shadow_artifact')).fetchone())['n']==8
        root=publication.directory(settings,identity)
        assert set(p.name for p in root.iterdir())==set(publication.FILES)
        for name,metadata in row['files'].items():assert publication.identity(root/name)==metadata
        assert json.loads((root/'report.json').read_text())==row['report']
        assert json.loads((root/'binding.json').read_text())['report_hash']==row['report_hash']
        assert not gzip.decompress((root/'events.jsonl.gz').read_bytes())
        with psycopg.connect(settings.database_dsn) as conn:
            for statement in ('DELETE FROM shadow_publication','TRUNCATE shadow_publication CASCADE',
                "UPDATE shadow_publication SET report='{}'",'DELETE FROM shadow_artifact','TRUNCATE shadow_artifact'):
                with pytest.raises(psycopg.errors.RaiseException):
                    with conn.transaction():conn.execute(statement)
            with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
                with conn.transaction():
                    conn.execute('ALTER TABLE shadow_publication DISABLE TRIGGER shadow_publication_consumed')
                    conn.execute(publication_restore_sql())
            with pytest.raises(psycopg.errors.RaiseException,match='unqualified evidence'):
                with conn.transaction():
                    conn.execute('''INSERT INTO shadow_publication(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,row['finalist_id'],row['sequence'],row['head_hash'],row['as_of'],
                            Jsonb(row['report']|{'qualification_eligible':True}),row['report_hash'],Jsonb(row['files'])))
        def forbidden(*_,**__):raise AssertionError('Original publication must not recompute/replay source or data')
        monkeypatch.setattr(ops,'recover',forbidden);monkeypatch.setattr(shadow_forward,'coverage',forbidden)
        assert await publication.publish(pool,settings,identity)==first|{'deduplicated':True}
        (root/'report.json').write_text('{}')
        with pytest.raises(ValueError,match='integrity'):await publication.publish(pool,settings,identity)


@pytest.mark.asyncio
async def test_transport_failure_after_publication_retries_delivery_without_changing_original_report(settings,monkeypatch):
    settings,identity=await finished_fixture(settings,monkeypatch)
    original=job_archive.stage
    def failed(*_,**__):raise OSError('labeled local transport failure')
    monkeypatch.setattr(job_archive,'stage',failed)
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(OSError):await publication.publish(pool,settings,identity)
        async with pool.connection() as conn:
            before=await (await conn.execute('SELECT * FROM shadow_publication')).fetchone()
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='released_shadow'")).fetchone())['n']==1
        monkeypatch.setattr(job_archive,'stage',original)
        async def forbidden(*_,**__):raise AssertionError('Sealed shadow result must be delivered without new calculation')
        monkeypatch.setattr(shadow_forward,'coverage',forbidden)
        result=await publication.publish(pool,settings,identity);assert result['deduplicated']
        async with pool.connection() as conn:assert await (await conn.execute('SELECT * FROM shadow_publication')).fetchone()==before


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_private_packet_reports_are_not_exposed_by_stale_column_grants(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT(report),UPDATE(report) ON shadow_publication TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT report FROM shadow_publication',"UPDATE shadow_publication SET report='{}'",'INSERT INTO shadow_publication DEFAULT VALUES'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_database_and_private_file_loss_restore_original_packet_without_recalculation(settings,monkeypatch,tmp_path,store):
    settings,identity=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        original=await publication.publish(pool,settings,identity)
        assert await shadow_archive.archive_pending(pool,settings,20)==8
        assert await shadow_archive.archive_pending(pool,settings,20)==0
        async with pool.connection() as conn:metadata=await (await conn.execute('SELECT * FROM shadow_publication')).fetchone()
    dump=tmp_path/'shadow-publication.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    shutil.rmtree(publication.directory(settings,identity));shutil.rmtree(settings.data_dir/'job-archive/objects')
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    fresh=settings.model_copy(update={'data_dir':tmp_path/'fresh'});fresh.data_dir.mkdir();(fresh.data_dir/'evaluation').mkdir(mode=0o700)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(publication_restore_sql())
        for name,expected in metadata['files'].items():
            plan=shadow_archive.restore_plan(conn,identity,name)
            assert hydrate.restore_file(fresh,plan,('evaluation/shadow',),private=True,private_root='evaluation/shadow')
            path=fresh.data_dir/plan['relative_path'];assert checksum(path)==expected['sha256'] and path.stat().st_mode&0o077==0
    async def forbidden(*_,**__):raise AssertionError('Original publication cannot recatalog, reread source or recompute')
    monkeypatch.setattr(ops,'recover',forbidden);monkeypatch.setattr(shadow_forward,'coverage',forbidden)
    monkeypatch.setattr(ops,'review_identity',lambda *_:'f'*64)
    async with make_pool(settings.database_dsn) as pool:
        assert await publication.publish(pool,fresh,identity)==original|{'deduplicated':True}
        async with pool.connection() as conn:assert await (await conn.execute('SELECT * FROM shadow_publication')).fetchone()==metadata


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['checksum','truncate','oversize'])
async def test_archive_readback_failure_never_grants_verification_and_retry_keeps_original_hashes(settings,monkeypatch,store,fault):
    settings,identity=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        await publication.publish(pool,settings,identity);store.fault=fault
        with pytest.raises(ValueError):await shadow_archive.archive_pending(pool,settings,1)
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM shadow_artifact WHERE upload_attempts>0')).fetchone()
            assert row['verified_remote_at'] is None and row['remote_key'] is None and row['upload_attempts']==1
        store.fault=None;assert await shadow_archive.archive_pending(pool,settings,1)==1
        async with pool.connection() as conn:
            after=await (await conn.execute('SELECT * FROM shadow_artifact WHERE book_id=%s AND name=%s',(identity,row['name']))).fetchone()
            assert after['sha256']==row['sha256'] and after['upload_attempts']==2 and after['verified_remote_at']


@pytest.mark.asyncio
async def test_first_publication_cannot_promote_execution_or_qualification_flags_directly_in_sql(settings,monkeypatch):
    settings,identity=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            book,current=await ops.recover(conn,identity)
            report=await shadow_forward.coverage(conn,settings,identity)
            finalist=await (await conn.execute('SELECT finalist_id FROM shadow_session WHERE book_id=%s',(identity,))).fetchone()
            # Correct structural metadata suffices to reach the authority check;
            # no fabricated files are committed or treated as packet evidence.
            files={name:{'sha256':book['source_hash'],'byte_size':0} for name in publication.FILES}
            for changed in (report|{'qualification_eligible':True},report|{'fill_authorized':True},
                report|{'numeric_gate':report['numeric_gate']|{'execution_accepted':True}},
                report|{'numeric_gate':report['numeric_gate']|{'trading_authorized':True}},
                report|{'summary':report['summary']|{'fill_authorized':True}}):
                with pytest.raises(psycopg.errors.RaiseException,match='unqualified evidence'):
                    async with conn.transaction():
                        await conn.execute('''INSERT INTO shadow_publication(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files)
                            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,finalist['finalist_id'],current['sequence'],current['head_hash'],
                                report['as_of'],Jsonb(changed),shadow.digest(changed),Jsonb(files)))
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM shadow_publication').fetchone()==(0,)


@pytest.mark.asyncio
async def test_armed_finalist_does_not_launch_second_simulated_holdout_that_would_consume_its_window(settings,monkeypatch):
    from peritus.research.evaluate import load_commitment
    settings,_,identity,_=await elapsed_session(local_settings(settings),monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            finalist=(await (await conn.execute('SELECT finalist_id FROM shadow_session WHERE book_id=%s',(identity,))).fetchone())['finalist_id']
            row,spec=await load_commitment(conn,finalist,'holdout')
            with pytest.raises(psycopg.errors.RaiseException,match='combined shadow publication'):
                async with conn.transaction():
                    identity=uuid.uuid4()
                    await conn.execute('''INSERT INTO evaluation_run(id,finalist_id,spec,spec_hash,source_hash,catalog_sha256,catalog_byte_size,catalog,relative_path)
                        VALUES(%s,%s,%s,%s,%s,%s,2,'{}',%s)''',(identity,finalist,Jsonb(spec.model_dump(mode='json')),spec.digest,
                            spec.source_hash,'a'*64,'evaluation/runs/'+str(identity)))


@pytest.mark.asyncio
async def test_collector_can_deliver_registered_packet_but_cannot_read_report_or_change_its_identity(settings,monkeypatch):
    settings,identity=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:await publication.publish(pool,settings,identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_collector')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            row=conn.execute('SELECT * FROM shadow_artifact ORDER BY name LIMIT 1').fetchone()
            assert row['stage_path']=='job-archive/objects/'+row['sha256']
            conn.execute('UPDATE shadow_artifact SET upload_attempts=upload_attempts+1 WHERE book_id=%s AND name=%s',(identity,row['name']))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT report FROM shadow_publication')
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute("UPDATE shadow_artifact SET sha256=%s",('f'*64,))
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_actual_evaluator_grants_can_commit_an_original_unqualified_packet_and_its_disclosure(settings,monkeypatch,tmp_path):
    settings,identity=await finished_fixture(settings,monkeypatch);staging=tmp_path/'prepared-packet';staging.mkdir(mode=0o700)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            book,current=await ops.recover(conn,identity)
            report=await shadow_forward.coverage(conn,settings,identity)
            files=await publication.stage_packet(conn,settings,identity,report,staging)
            finalist=(await (await conn.execute('SELECT finalist_id FROM shadow_session WHERE book_id=%s',(identity,))).fetchone())['finalist_id']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            # Test only: pg_database_owner represents evaluator permissions.
            # The disclosure owner exception is equivalent to the real named
            # evaluator branch; no deployed role/table owner is changed.
            assert conn.info.dbname=='peritus_test'
            conn.execute(f'GRANT USAGE,CREATE ON SCHEMA public TO {ROLE}')
            conn.execute(f'ALTER TABLE research_disclosure OWNER TO {ROLE}')
            conn.execute(f'REVOKE CREATE ON SCHEMA public FROM {ROLE}')
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            conn.execute('''INSERT INTO shadow_publication(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,finalist,current['sequence'],current['head_hash'],report['as_of'],
                    Jsonb(report),shadow.digest(report),Jsonb(files)))
            assert conn.execute("SELECT kind FROM research_disclosure WHERE commitment_id=%s",(finalist,)).fetchone()['kind']=='released_shadow'
        finally:conn.rollback()
