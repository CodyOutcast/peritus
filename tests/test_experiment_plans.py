"""Labeled actual-input/declaration mechanics, not financial acceptance."""
import asyncio
import copy
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from pydantic import ValidationError

from peritus.research import experiment,jobs,run
from peritus.research.files import checksum
from peritus.research.job_fence import singleton
from peritus.research.tool_contracts import TOOL_REQUEST
from test_research_jobs import job_settings,queued,rows,forbidden
from test_private_evaluation import add_native
from test_capture_boundary import ROLE,install_grants
from datetime import timedelta


def receipts(settings):
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM research_tool_call WHERE action='freeze_experiment_plan'").fetchall()


@pytest.mark.asyncio
@pytest.mark.parametrize('study',[False,True])
async def test_original_actual_plan_is_committed_before_any_child_compute(job_settings,monkeypatch,study):
    settings=job_settings;identity,_,_=await queued(settings,study=study)
    create=asyncio.create_subprocess_exec;observed=[]
    async def checked(*args,**kwargs):
        if 'peritus.research.packet' in args:return await create(*args,**kwargs)
        stored=receipts(settings);assert len(stored)==1
        value=stored[0]['result']['data'];observed.append(stored[0]['id'])
        assert value['counted_configurations']==(5 if study else 1)
        assert len(value['references'])==(4 if study else 0)
        assert value['actual_data_scope']['acceptance']['rounds']==1
        assert not value['historical_predeclaration_claimed'] and not value['qualification_eligible']
        assert value['maximum_trials']==10 and value['family_key']=='reviewed_price_momentum_v1'
        if study:assert value['protocol']['parameter_stability']['delta_minutes']==5
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert not conn.execute('SELECT 1 FROM research_artifact WHERE run_id=%s',(uuid.UUID(value['run_id']),)).fetchone()
            assert conn.execute('SELECT research_experiment_plan_valid(%s) AS valid',(Jsonb(value),)).fetchone()['valid']
        return await create(*args,**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',checked)
    result=await jobs.work(settings,identity)
    assert result['state']=='completed' and len(observed)==1
    value=receipts(settings)[0]['result']['data']
    original=settings.data_dir/'research/jobs'/str(identity)/'input'
    for name,metadata in value['inputs'].items():
        assert metadata['sha256']==checksum(original/name) and metadata['byte_size']==(original/name).stat().st_size
    monkeypatch.setattr(jobs.run,'compute',forbidden)
    assert await jobs.work(settings,identity)==result
    assert len(receipts(settings))==1


@pytest.mark.asyncio
async def test_interrupted_child_start_reuses_the_original_plan_and_catalog(job_settings,monkeypatch):
    settings=job_settings;identity,_,batch=await queued(settings)
    create=asyncio.create_subprocess_exec
    async def interrupted(*args,**kwargs):
        if 'peritus.research.packet' in args:return await create(*args,**kwargs)
        raise RuntimeError('Labeled crash after durable plan, before child start')
    with monkeypatch.context() as patch:
        patch.setattr(asyncio,'create_subprocess_exec',interrupted)
        with pytest.raises(RuntimeError,match='Labeled crash'):await jobs.work(settings,identity)
    original=receipts(settings);assert len(original)==1
    await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=2)})
    monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs,'audit_input',forbidden)
    assert (await jobs.work(settings,identity))['state']=='completed'
    assert receipts(settings)==original and rows(settings)['research_run_job'][0]['attempt']==2


@pytest.mark.asyncio
async def test_manual_coordinator_uses_the_same_actual_input_plan(job_settings):
    settings=job_settings;_,_,_=await queued(settings)
    # Explicit manual development remains a labeled mechanics coordinator; the
    # goal's operator readiness/manual-enablement integration is still pending.
    result=await run.replay(settings)
    assert not result['deduplicated']
    stored=receipts(settings);assert len(stored)==1
    value=stored[0]['result']['data'];assert value['run_id']==result['run_id']
    assert value['inputs']['source.tar.gz']['sha256']==value['source_hash']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['source','rounds','manifest','spec','symlink'])
async def test_bad_actual_input_is_rejected_before_child_or_new_plan(job_settings,monkeypatch,fault):
    settings=job_settings;identity,_,_=await queued(settings)
    async def interrupted(*args,**kwargs):raise RuntimeError('Labeled stop before plan')
    with monkeypatch.context() as patch:
        patch.setattr(jobs.run,'compute',interrupted)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    directory=settings.data_dir/'research/jobs'/str(identity)/'input'
    name={'source':'source.tar.gz','rounds':'rounds.jsonl.gz','manifest':'manifest.json','spec':'spec.json','symlink':'spec.json'}[fault]
    file=directory/name;file.chmod(0o600)
    if fault=='symlink':
        original=file.read_bytes();file.unlink();outside=settings.data_dir/'outside.json';outside.write_bytes(original);file.symlink_to(outside)
    elif fault in ('source','rounds'):file.write_bytes(b'labeled broken input')
    else:file.write_bytes(b'{}')
    monkeypatch.setattr(asyncio,'create_subprocess_exec',forbidden)
    async with singleton(settings.database_dsn) as guard:
        with pytest.raises((ValueError,KeyError)):await experiment.freeze(settings,guard,directory,'portfolio_replay')
    assert not receipts(settings)


@pytest.mark.asyncio
async def test_sql_plan_identity_permanence_grants_and_actual_dump_restore(job_settings,tmp_path):
    settings=job_settings;identity,_,_=await queued(settings,study=True)
    assert (await jobs.work(settings,identity))['state']=='completed'
    original=receipts(settings);value=original[0]['result']['data']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for field,changed in [('configuration',{}),('dataset_hash','f'*64),('round_id',str(uuid.uuid4())),
                ('maximum_trials',11),('policy',{}),('references',{}),('counted_configurations',1)]:
            candidate=copy.deepcopy(value);candidate[field]=changed
            assert not conn.execute('SELECT research_experiment_plan_valid(%s) AS valid',(Jsonb(candidate),)).fetchone()['valid']
        for sql in ('DELETE FROM research_tool_call',"UPDATE research_tool_call SET result='{}'",'TRUNCATE research_tool_call CASCADE'):
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                with conn.transaction():conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='before publication'):
            with conn.transaction():
                conn.execute('''INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash)
                    VALUES(%s,%s,%s,%s,%s,%s)''',(uuid.uuid4(),experiment.ACTION,Jsonb(original[0]['request']),
                    original[0]['request_hash'],Jsonb(original[0]['result']),original[0]['result_hash']))
    dump=tmp_path/'plans.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    assert receipts(settings)==original
    recipe=Path('deploy/restore-check.sh').read_text();begin=recipe.index('  -- frozen_experiment_plans_restore_v1_begin');end=recipe.index('  -- frozen_experiment_plans_restore_v1_end')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute('DO $$ BEGIN\n'+recipe[begin:end]+'END $$;')
        with conn.transaction():
            conn.execute('ALTER TABLE research_tool_call DISABLE TRIGGER research_experiment_plan_guard')
            with pytest.raises(psycopg.errors.RaiseException,match='plan or guards mismatch'):
                with conn.transaction():conn.execute('DO $$ BEGIN\n'+recipe[begin:end]+'END $$;')
            conn.execute('ALTER TABLE research_tool_call ENABLE TRIGGER research_experiment_plan_guard')


def test_internal_plan_action_is_not_a_model_tool():
    with pytest.raises(ValidationError):TOOL_REQUEST.validate_python({'action':experiment.ACTION,'run_id':str(uuid.uuid4())})


@pytest.mark.parametrize('identity',['peritus_evaluator','peritus_model','peritus_agent','peritus_lab',
    'peritus_collector','peritus_check','peritus_research'])
def test_internal_plan_validator_stays_private_after_stale_grants(database,identity):
    with psycopg.connect(database) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT EXECUTE ON FUNCTION research_experiment_plan_valid(jsonb),guard_research_experiment_plan() TO {ROLE}')
            install_grants(conn,identity)
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute("SELECT research_experiment_plan_valid('{}')")
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_missing_original_coarse_neighbor_refuses_compute(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings,study=True)
    bind=jobs.bind_run
    async def incomplete(guard,*args):
        result=await bind(guard,*args)
        # Deliberately corrupt only the isolated fixture's declared reference
        # links; shared trial reservations themselves remain present/counted.
        async with guard.connection.transaction():
            await guard.connection.execute('ALTER TABLE research_run_reference DISABLE TRIGGER research_reference_permanent')
            await guard.connection.execute("DELETE FROM research_run_reference WHERE run_id=%s AND role='longer_lookback'",(result,))
            await guard.connection.execute('ALTER TABLE research_run_reference ENABLE TRIGGER research_reference_permanent')
        return result
    monkeypatch.setattr(jobs,'bind_run',incomplete)
    create=asyncio.create_subprocess_exec
    async def only_verification(*args,**kwargs):
        if 'peritus.research.packet' in args:return await create(*args,**kwargs)
        return forbidden(*args,**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',only_verification)
    with pytest.raises(ValueError,match='mandatory reference or coarse neighbor'):await jobs.work(settings,identity)
    assert not receipts(settings)
