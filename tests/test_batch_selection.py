"""Counted selection mechanics; synthetic scores are never financial acceptance."""
import copy
import asyncio
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.engine.study import reference_specs
from peritus.research import batch_selection as bs,finalists,qualification,registry,jobs
from peritus.research.calendar import batch_windows,serialized
from peritus.research.files import canonical,checksum
from peritus.research.gates import choose_configuration
from peritus.research.policy import load_policy
from peritus.research.spec import StudySpec
from test_capture_boundary import ROLE,install_grants
from test_prospective_calendar import data_evidence
from test_qualification import summary
from test_research_jobs import job_settings,queued


def config(**changes):
    return StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text()).model_copy(update=changes)


def report(spec,score=4,neighbors=(3.2,3.3)):
    refs=reference_specs(spec);books={}
    for role,s in refs.items():
        metrics=summary();metrics['trade_statistics']['sqn']=score if role=='candidate' else neighbors[0] if role=='shorter_lookback' else neighbors[1]
        books[role]={'config_hash':s.digest,'summary':metrics}
    return {'kind':'replay_study','outcome':'exploratory_only','qualification_eligible':False,'trading_authorized':False,
        'summary':{'cases':{'baseline':{'books':books}},'parameter_stability':{'cases':{'baseline':{'formation_cohorts_equal':True}}}}}


def record(identity,spec,value,comparison='a'*64):
    return {'variant_id':identity,'run_id':str(uuid.uuid4()),'state':'completed','outcome':value['outcome'],
        'source_hash':'b'*64,'dataset_hash':'c'*64,'report_hash':bs.digest(value),'comparison_hash':comparison,
        'candidate':bs.candidate(value,spec,load_policy(),coverage_complete=True)}


def trial(identity,spec):
    return {'variant_id':identity,'config_hash':spec.digest,'kind':'replay_study','role':'candidate','study_version':spec.study_version}


def restore_sql():
    source=Path('deploy/restore-check.sh').read_text()
    return 'DO $$ BEGIN\n'+source.split('-- counted_batch_selection_restore_v1_begin')[1].split('-- counted_batch_selection_restore_v1_end')[0]+'END $$;'


def test_complete_population_selects_the_best_robust_plateau_and_keeps_sharp_failure():
    a,b=config(),config(horizon_minutes=20)
    sharp=record('a',a,report(a,6,(1,1)));broad=record('b',b,report(b,4,(3.2,3.3)))
    result=bs.decide([trial('a',a),trial('b',b)],[sharp,broad],load_policy())
    assert result['outcome']=='selected' and result['winner_variant_id']=='b'
    assert len(result['considered'])==2 and result['considered'][0]['candidate']['sqn']==6
    assert not result['qualification_eligible'] and not result['trading_authorized']
    broad['candidate']['neighbor_sqns']=[3.199999999999,3.3]
    assert bs.decide([trial('a',a),trial('b',b)],[sharp,broad],load_policy())['outcome']=='no_robust_candidate'


def test_exact_eighty_percent_is_allowed_and_duplicates_pending_or_incomparable_are_not_hidden():
    spec=config();value=record('a',spec,report(spec,6,(4.8,4.8)))
    assert choose_configuration([value['candidate']],load_policy())==spec.digest
    trials=[trial('a',spec)];assert bs.decide(trials,[],load_policy())['state']=='waiting'
    assert bs.decide(trials,[value,{**value,'state':'pending'}],load_policy())['state']=='waiting'
    assert bs.decide(trials,[value,copy.deepcopy(value)],load_policy())['outcome']=='incomparable_evidence'
    other=config(horizon_minutes=20);other_record=record('b',other,report(other),comparison='d'*64)
    other_record['outcome']='insufficient_evidence'
    result=bs.decide(trials+[trial('b',other)],[value,other_record],load_policy())
    assert result['outcome']=='incomparable_evidence' and len(result['considered'])==2
    with pytest.raises(ValueError):bs.decide(trials*2,[value],load_policy())


async def synthetic_study(conn,settings,spec,*,score=4,neighbors=(3.2,3.3),dataset=None,period='development',start=None,program_id=None):
    """Original SQL/file bindings with deliberately stubbed evaluator metrics."""
    from peritus.research.run import source_bundle
    start=start or (datetime.now(timezone.utc)-timedelta(days=20)).date()
    idea=await registry.register_idea(conn,registry.load_idea(Path('config')))
    batch=await registry.create_batch(conn,idea,start,load_policy(),program_id=program_id)
    registered={role:await registry.prepare(conn,settings,s) for role,s in reference_specs(spec).items()}
    identity=uuid.uuid4();folder=settings.data_dir/f'research/runs/{identity}/input';folder.mkdir(parents=True)
    source=folder/'source.tar.gz';source_hash=source_bundle(Path.cwd(),source)
    data=data_evidence(await batch_windows(conn,batch['id'],period))
    manifest={'source_hash':source_hash,'acceptance':data};manifest['dataset_hash']=dataset or bs.digest(manifest)
    value=report(spec,score,neighbors)
    value.update(source_hash=source_hash,config_hash=spec.digest,dataset_hash=manifest['dataset_hash'])
    primary=registered['candidate']['variant_id']
    await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,source_hash,dataset_hash,relative_path,config,variant_id,batch_id)
      VALUES(%s,%s,'replay_study','running',%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,identity.hex*2,spec.name,spec.digest,source_hash,manifest['dataset_hash'],
        'research/runs/'+str(identity),Jsonb(spec.model_dump()),primary,batch['id']))
    for role,registration in registered.items():
        if role!='candidate':await conn.execute('INSERT INTO research_run_reference VALUES(%s,%s,%s)',(identity,role,registration['variant_id']))
    bodies={'manifest.json':manifest,'spec.json':spec.model_dump(),'report.json':value,'acceptance.json':data,
        'rounds.jsonl.gz':{},'decisions.jsonl.gz':{}}
    for name in ('source.tar.gz',*bodies):
        path=folder/name
        if name!='source.tar.gz':path.write_bytes(canonical(bodies[name])+b'\n')
        sha=checksum(path)
        await conn.execute('''INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size,remote_key,verified_remote_at)
          VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())''',(identity,name,str(path.relative_to(settings.data_dir)),sha,path.stat().st_size,'peritus/research/objects/'+sha))
    await conn.execute("UPDATE research_run SET state='completed',outcome='exploratory_only',summary=%s,finished_at=now() WHERE id=%s",(Jsonb({'study':value['summary'],'data':data}),identity))
    return batch['id'],primary,identity


async def synthetic_loader(conn,settings,identity,config_hash):
    """Checks original fixture bytes; bypasses the real engine verifier ONLY here."""
    row=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(identity,))).fetchone()
    root=settings.data_dir/row['relative_path']/'input'
    metadata=await (await conn.execute("SELECT sha256 FROM research_artifact WHERE run_id=%s AND name='report.json'",(identity,))).fetchone()
    assert checksum(root/'report.json')==metadata['sha256']
    return row,json.loads((root/'report.json').read_text()),json.loads((root/'manifest.json').read_text()),StudySpec.model_validate(row['config']),metadata['sha256']


@pytest.mark.asyncio
async def test_actual_sql_receipt_freeze_dedup_population_and_restore(settings,monkeypatch,tmp_path):
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            batch,a,run_a=await synthetic_study(conn,settings,config(),score=6,neighbors=(1,1))
            _,b,run_b=await synthetic_study(conn,settings,config(horizon_minutes=20))
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==10
        rejected=await finalists.manage(settings,'commit-validation',batch,a,run_a)
        assert rejected['state']=='selected_other_candidate'
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM validation_commitment')).fetchone())['n']==0
            first=await bs.freeze(conn,settings,batch,'development')
            assert first['winner_variant_id']==str(b) and len(first['considered'])==2
            with pytest.raises(psycopg.errors.RaiseException,match='exact selected batch winner'):
                async with conn.transaction():await finalists.commit(conn,settings.data_dir,batch,a,run_a,stage='validation')
        selected=await finalists.manage(settings,'commit-validation',batch,b,run_b)
        assert not selected['deduplicated']
        async with pool.connection() as conn:
            commitment=await (await conn.execute('SELECT * FROM validation_commitment')).fetchone()
            original=await bs.selected_before_commitment(conn,commitment,'development')
            assert original['selected'] and original['decision_hash']==first['decision_hash']
            row=await (await conn.execute('SELECT * FROM research_batch_selection')).fetchone()
    async def forbidden(*a,**k):raise AssertionError('Original selection cannot reload studies after the future freeze')
    monkeypatch.setattr(bs,'collect',forbidden)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await bs.freeze(conn,settings,batch,'development')==first
    assert (await finalists.manage(settings,'commit-validation',batch,b,run_b))['deduplicated']
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(restore_sql())
        for statement in ('DELETE FROM research_batch_selection','TRUNCATE research_batch_selection CASCADE',"UPDATE research_batch_selection SET decision='{}'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
    dump=tmp_path/'selection.dump'
    subprocess.run(['pg_dump','-Fc','--dbname',settings.database_dsn,'--file',str(dump)],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--no-owner','--exit-on-error','--dbname',settings.database_dsn,str(dump)],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(restore_sql())
        assert conn.execute('SELECT * FROM research_batch_selection').fetchone()==row
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE strategy_trial DISABLE TRIGGER selected_trial_population');conn.execute(restore_sql())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await bs.freeze(conn,settings,batch,'development')==first


@pytest.mark.asyncio
async def test_pending_cancelled_trials_and_two_connection_selection_cannot_hide_originals(settings,monkeypatch):
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            batch,primary,run=await synthetic_study(conn,settings,config())
            # Register the second complete counted grid before execution.
            second=config(horizon_minutes=20)
            refs={role:await registry.prepare(conn,settings,s) for role,s in reference_specs(second).items()}
            waiting=await bs.freeze(conn,settings,batch,'development')
            assert waiting['state']=='waiting' and waiting['pending_variants']==[str(refs['candidate']['variant_id'])]
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_batch_selection')).fetchone())['n']==0
            # A deliberately cancelled original job spends its configurations
            # and is retained as a terminal nonwinner, not an endless pending run.
            original=await (await conn.execute('SELECT source_hash FROM research_run WHERE id=%s',(run,))).fetchone()
            source=original['source_hash'];identity=uuid.uuid4()
            dates=await batch_windows(conn,batch,'development')
            await conn.execute('''INSERT INTO research_run_job(id,variant_id,batch_id,period,config_hash,source_hash,source_path,begins_at,ends_at,ready_at)
              VALUES(%s,%s,%s,'development',%s,%s,%s,%s,%s,%s)''',(identity,refs['candidate']['variant_id'],batch,second.digest,source,
                'research/requests/'+source+'/source.tar.gz',dates[0]['begins_at'],dates[-1]['ends_at'],dates[-1]['ends_at']+timedelta(minutes=2)))
            await conn.execute("UPDATE research_run_job SET state='cancelled' WHERE id=%s",(identity,))
        async def select():
            async with pool.connection() as conn:return await bs.freeze(conn,settings,batch,'development')
        first,second=await asyncio.gather(select(),select())
        assert first==second and first['winner_variant_id']==str(primary)
        assert any(item['state']=='cancelled' and item['job_id']==str(identity) for item in first['considered'])
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_batch_selection')).fetchone())['n']==1
            # No new search or outcome mutation after the population is frozen.
            with pytest.raises(psycopg.errors.RaiseException,match='immutable|cannot start another search'):
                async with conn.transaction():await conn.execute("UPDATE research_run_job SET state='cancelled' WHERE id=%s",(identity,))
            with pytest.raises(psycopg.errors.RaiseException):
                async with conn.transaction():await conn.execute("UPDATE research_run SET error_type='changed' WHERE id=%s",(run,))
            await conn.execute(restore_sql())


@pytest.mark.asyncio
async def test_selection_after_a_provisional_freeze_cannot_relabel_it_as_preselected(settings,monkeypatch):
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            batch,primary,run=await synthetic_study(conn,settings,config())
            await finalists.commit(conn,settings.data_dir,batch,primary,run,stage='validation')
        async with pool.connection() as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='before the future freeze'):
                async with conn.transaction():await bs.freeze(conn,settings,batch,'development')
            commitment=await (await conn.execute('SELECT * FROM validation_commitment')).fetchone()
            assert await bs.selected_before_commitment(conn,commitment,'development') is None


@pytest.mark.asyncio
async def test_calibration_winner_uses_actual_fourteen_plus_seven_days_before_future_shadow(settings,monkeypatch):
    from test_prospective_calendar import elapsed_validation,released_validation
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    async with make_pool(settings.database_dsn) as pool:
        prior=await elapsed_validation(pool,settings)
        await released_validation(pool,prior)
        async with pool.connection() as conn:
            batch,primary,run=await synthetic_study(conn,settings,config(),period='calibration',start=prior['batch']['starts_at'].date())
            expected=serialized(await batch_windows(conn,batch,'calibration'))
            assert len(expected)==2
            before=(await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']
        final=await finalists.manage(settings,'commit',batch,primary,run)
        async with pool.connection() as conn:
            receipt=await bs.freeze(conn,settings,batch,'calibration')
            assert receipt['winner_variant_id']==str(primary) and receipt['evidence_windows']==expected
            c=await (await conn.execute('SELECT * FROM finalist_commitment')).fetchone()
            assert (await bs.selected_before_commitment(conn,c,'calibration'))['selected']
            assert c['begins_at']>datetime.now(timezone.utc) and c['ends_at']-c['begins_at']==timedelta(days=3)
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==before
            assert not receipt['qualification_eligible']
            await conn.execute(restore_sql())


@pytest.mark.asyncio
async def test_real_native_job_report_records_no_candidate_without_promoting_incomplete_history(job_settings):
    settings=job_settings;identity,registration,batch=await queued(settings,study=True)
    assert (await jobs.work(settings,identity))['state']=='completed'
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE research_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            value=await bs.freeze(conn,settings,batch['id'],'development')
            assert value['outcome']=='no_robust_candidate' and value['winner_run_id'] is None
            assert len(value['trials'])==5 and len(value['considered'])==1


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_collector','peritus_check','peritus_model'])
def test_selection_cannot_be_written_or_read_as_model_or_browser_authority(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for statement in ('SELECT * FROM research_batch_selection','INSERT INTO research_batch_selection DEFAULT VALUES'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(statement)
        conn.rollback()
