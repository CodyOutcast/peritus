"""Typed immutable fields retain the complete original first-freeze boundary."""
import copy
import asyncio
from pathlib import Path
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.research import jobs
from peritus.db import migrate
from test_research_jobs import job_settings,queued,rows


@pytest.mark.asyncio
async def test_typed_guard_refuses_each_immutable_field_during_valid_first_input_binding(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    verify=jobs.verify_packet;checked=[]
    async def verified(pool,guard,settings,job,spec,original,*args,**kwargs):
        manifest,metadata=await verify(pool,guard,settings,job,spec,original,*args,**kwargs)
        if checked:return manifest,metadata
        row=await (await guard.execute('SELECT * FROM research_job_assignment WHERE job_id=%s',(identity,))).fetchone()
        assert row['inputs'] is None
        mutations={'job_id':uuid.uuid4(),'catalog_hash':'f'*64,'catalog_byte_size':row['catalog_byte_size']+1,
            'created_at':row['created_at'].replace(microsecond=(row['created_at'].microsecond+1)%1000000),
            'catalog':Jsonb(copy.deepcopy(row['catalog'])|{'unrequested_change':True})}
        for column,value in mutations.items():
            with pytest.raises(psycopg.Error):
                async with guard.connection.transaction():
                    await guard.connection.execute('UPDATE research_job_assignment SET dataset_hash=%s,inputs=%s,'+column+'=%s WHERE job_id=%s',
                        (manifest['dataset_hash'],Jsonb(metadata),value,identity))
            checked.append(column)
        bad=metadata.copy();bad.pop('manifest.json')
        with pytest.raises(psycopg.Error):
            async with guard.connection.transaction():
                await guard.connection.execute('UPDATE research_job_assignment SET dataset_hash=%s,inputs=%s WHERE job_id=%s',
                    (manifest['dataset_hash'],Jsonb(bad),identity))
        return manifest,metadata
    monkeypatch.setattr(jobs,'verify_packet',verified)
    assert (await jobs.work(settings,identity))['state']=='completed'
    assert set(checked)=={'job_id','catalog','catalog_hash','catalog_byte_size','created_at'}
    stored=rows(settings)
    assert stored['research_run_job'][0]['attempt']==1 and len(stored['strategy_trial'])==1
    assert stored['research_job_assignment'][0]['inputs'] is not None


@pytest.mark.asyncio
async def test_128_to_129_upgrade_preserves_original_migrations_and_counted_trial(job_settings,tmp_path):
    settings=job_settings
    old=tmp_path/'baseline-migrations';old.mkdir()
    for source in Path('db/migrations').glob('*.sql'):
        if source.name<'129_':(old/source.name).write_bytes(source.read_bytes())
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    assert len(migrate(settings.database_dsn,old,config_file=settings.config_file))==128
    identity,_,_=await queued(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        before=dict(conn.execute('SELECT name,sha256 FROM schema_migration').fetchall())
        trials=conn.execute('SELECT row_to_json(t) FROM strategy_trial t').fetchall()
    assert migrate(settings.database_dsn,Path('db/migrations'),config_file=settings.config_file)==['129_typed_assignment_immutability.sql']
    with psycopg.connect(settings.database_dsn) as conn:
        after=dict(conn.execute('SELECT name,sha256 FROM schema_migration').fetchall())
        assert all(after[name]==digest for name,digest in before.items())
        assert conn.execute('SELECT row_to_json(t) FROM strategy_trial t').fetchall()==trials
        assert conn.execute('SELECT research_round_guards_intact()').fetchone()[0] is True
    assert (await jobs.work(settings,identity))['state']=='completed'
    assert rows(settings)['research_run_job'][0]['attempt']==1


@pytest.mark.asyncio
async def test_exhausted_interruption_closes_original_run_without_reset_or_financial_result(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    async def interrupted(project,input_dir,output_dir,pool,guard,*args,**kwargs):
        guard.failure_code='admission_RuntimeError';guard.lost=True
        raise asyncio.CancelledError
    with monkeypatch.context() as patch:
        patch.setattr(jobs.run,'compute',interrupted)
        for _ in range(2):
            with pytest.raises(asyncio.CancelledError):await jobs.work(settings,identity)
    before=rows(settings);run_id=before['research_run_job'][0]['run_id']
    assert before['research_run_job'][0]['attempt']==2 and before['research_run'][0]['state']=='running'
    result=await jobs.work(settings,identity)
    assert result['state']=='technical_failure' and result['reason']=='attempts_exhausted'
    after=rows(settings)
    assert after['research_run_job'][0]['run_id']==run_id and after['research_run_job'][0]['attempt']==2
    assert after['research_run'][0]['state']=='technical_failure' and after['research_run'][0]['error_type']=='Interrupted'
    assert not after['research_job_result'] and len(after['strategy_trial'])==1
