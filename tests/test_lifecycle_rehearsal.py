"""Positive mechanical integration; synthetic prices cannot establish live alpha."""
from datetime import datetime,timedelta,timezone
import gzip
import importlib
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.engine.study import reference_specs
from peritus.operations.records import status
from peritus.research import batch_selection,finalists,qualification,registry,run
from peritus.research.calendar import batch_windows,serialized
from peritus.research.files import canonical,checksum,write_json
from peritus.research.policy import load_policy
from peritus.research.spec import StudySpec
from lifecycle_fixture import rounds
from lifecycle_shadow import positive_period
from lifecycle_publication import finish as finish_publication
from test_prospective_calendar import data_evidence
from test_private_evaluation import local_settings


async def rehearsal_packet(conn,settings,spec,start,period='development'):
    """Fixture catalog boundary, actual frozen sandbox worker and artifact bytes.

    This does not use/replace qualification.original_run, the study validator,
    numeric gates or any prospective SQL trigger. No manufactured SQN, profit,
    study outcome, selected-winner or qualification report is supplied.
    """
    idea=await registry.register_idea(conn,registry.load_idea(settings.config_file.parent))
    batch=await registry.create_batch(conn,idea,start.date(),load_policy())
    registered={role:await registry.prepare(conn,settings,reference) for role,reference in reference_specs(spec).items()}
    assigned=await batch_windows(conn,batch['id'],period)
    identity=uuid.uuid4();base=settings.data_dir/'research/runs'/str(identity)
    inputs=base/'input';outputs=base/'output';inputs.mkdir(parents=True);outputs.mkdir()
    source_hash=run.source_bundle(settings.config_file.parent.parent,inputs/'source.tar.gz')
    write_json(inputs/'spec.json',spec.model_dump())
    with (inputs/'rounds.jsonl.gz').open('xb') as raw,gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0) as stream:
        for window in assigned:
            for row in rounds(window['begins_at'],int((window['ends_at']-window['begins_at']).days)):
                row['evidence_window']=serialized([window])[0]
                stream.write(canonical(row)+b'\n')
    acceptance=data_evidence(assigned)|{'fixture_label':'Synthetic accepted-catalog boundary only; not native collection acceptance'}
    manifest={'schema_version':2,'scope':'development_observed_cohort','fixture_label':acceptance['fixture_label'],
        'source_hash':source_hash,'rounds_sha256':checksum(inputs/'rounds.jsonl.gz'),'acceptance':acceptance}
    manifest['dataset_hash']=batch_selection.digest(manifest);write_json(inputs/'manifest.json',manifest)
    await conn.commit()
    # Pinned original code, empty environment/network namespace, normal limits.
    async with run.pinned_kernel(settings.config_file.parent.parent,inputs/'source.tar.gz',source_hash,base) as frozen:
        result=subprocess.run(run.command(frozen,inputs,outputs,'peritus.engine.study'),
            capture_output=True,text=True,timeout=180,env={'PATH':'/usr/bin','LANG':'C.UTF-8'})
        assert result.returncode==0,result.stderr
    report=json.loads((outputs/'report.json').read_text())
    run.validate_report(report,spec,manifest,source_hash,'replay_study')
    registration=registered['candidate']
    await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,source_hash,
        dataset_hash,relative_path,config,variant_id,batch_id) VALUES(%s,%s,'replay_study','running',%s,%s,%s,%s,%s,%s,%s,%s)''',
        (identity,identity.hex*2,spec.name,spec.digest,source_hash,manifest['dataset_hash'],str(base.relative_to(settings.data_dir)),
         Jsonb(spec.model_dump()),registration['variant_id'],batch['id']))
    for role,reference in registered.items():
        if role!='candidate':await conn.execute('INSERT INTO research_run_reference VALUES(%s,%s,%s)',(identity,role,reference['variant_id']))
    for directory,names in ((inputs,run.INPUTS),(outputs,run.OUTPUTS)):
        for name in names:
            path=directory/name;sha=checksum(path)
            # Labelled local transport attestation, independently compare bytes.
            archived=settings.data_dir/'fixture-archive'/sha;archived.parent.mkdir(exist_ok=True)
            archived.write_bytes(path.read_bytes());assert checksum(archived)==sha
            await conn.execute('''INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size,remote_key,verified_remote_at)
                VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())''',
                (identity,name,str(path.relative_to(settings.data_dir)),sha,path.stat().st_size,'peritus/research/objects/'+sha))
    await conn.execute("UPDATE research_run SET state='completed',outcome=%s,summary=%s,finished_at=now() WHERE id=%s",
        (report['outcome'],Jsonb({'study':report['summary'],'data':acceptance}),identity))
    return {'run_id':identity,'variant_id':registration['variant_id'],'batch_id':batch['id'],
        'source_hash':source_hash,'report':report,'manifest':manifest,'spec':spec}


@pytest.mark.asyncio
async def test_actual_positive_study_original_loader_counted_selection_future_freeze_and_restore(settings,tmp_path,monkeypatch,client):
    """Whole calculated prospective path; synthetic evidence grants no capital."""
    settings=local_settings(settings) # isolated tmpfs has its own fixture reserve
    start=(datetime.now(timezone.utc)-timedelta(days=45)).replace(hour=0,minute=0,second=0,microsecond=0)
    spec=StudySpec.model_validate(json.loads(Path('config/research/momentum_stability.json').read_text())|{'top_n':5,'horizon_minutes':30})
    from peritus.operations.research_control import identities
    from test_auth import login
    from test_research_controls import approve,health,form
    source,auditor=identities(Path.cwd())
    assert login(client).status_code==303
    approve(settings.database_dsn,source,auditor)
    assert client.post('/research-control',data=form(client)).status_code==409
    accepted=health(settings.database_dsn,auditor)
    accepted.update(development_dates=[(start+timedelta(days=i)).date().isoformat() for i in range(14)],
        development_begins_at=start.isoformat(),development_ends_at=(start+timedelta(days=14)).isoformat(),
        fixture_label='Owner-seeded accepted input boundary only; not actual audited capture')
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(accepted),))
    enabled=form(client)
    assert client.post('/research-control',data=enabled,follow_redirects=False).status_code==303
    assert client.post('/research-control',data=enabled,follow_redirects=False).status_code==303
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT research_running,execution_mode,authorized_capital FROM control').fetchone()==(True,'disabled',0)
        assert conn.execute('SELECT count(*) FROM model_operation').fetchone()==(0,)
    async with make_pool(settings.database_dsn) as pool:
        await status(pool,'snapshot_collector','observing','Labelled fixture heartbeat')
        async with pool.connection() as conn:
            facts=await rehearsal_packet(conn,settings,spec,start)
            report=facts['report'];books=report['summary']['cases']['baseline']['books']
            assert report['outcome']=='exploratory_only' and not report['summary']['insufficient_reasons']
            assert report['summary']['logical_books']==50 and len(books)==5
            gate=report['summary']['numeric_gate'];assert gate['outcome']=='passed' and gate['observed_trades']>=100 and gate['observed_mints']>=20
            assert report['qualification_eligible'] is False and report['trading_authorized'] is False
            original=await qualification.original_run(conn,settings,facts['run_id'],spec.digest)
            assert original[1]==report
            first=await batch_selection.freeze(conn,settings,facts['batch_id'],'development')
            assert first['outcome']=='selected' and first['winner_run_id']==str(facts['run_id'])
            frozen=await finalists.commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'],stage='validation')
            commitment=await (await conn.execute('SELECT * FROM validation_commitment')).fetchone()
            assert commitment['committed_at']<commitment['begins_at'] and commitment['begins_at']>start+timedelta(days=14)
            assert commitment['ends_at']-commitment['begins_at']==timedelta(days=7)
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==5
            with pytest.raises(ValueError,match='passing actual validation'):
                async with conn.transaction():await batch_windows(conn,facts['batch_id'],'calibration')
            await conn.commit()
        complete=await validation_and_calibration(settings,pool,facts,frozen,monkeypatch,tmp_path)
    dump=tmp_path/'positive-study.dump'
    subprocess.run(['pg_dump','-Fc','--no-owner','--no-privileges','-f',str(dump),settings.database_dsn],check=True,capture_output=True,timeout=30)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','-d',settings.database_dsn,str(dump)],check=True,capture_output=True,timeout=30)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert await batch_selection.freeze(conn,settings,facts['batch_id'],'development')==first
            repeated=await finalists.commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'],stage='validation')
            assert repeated==frozen|{'deduplicated':True}
            assert (await qualification.original_run(conn,settings,facts['run_id'],spec.digest))[1]==facts['report']
        def forbidden(*args,**kwargs):raise AssertionError('A restored completed lifecycle cannot recompute or call a provider')
        monkeypatch.setattr(qualification,'collect',forbidden)
        restored=await qualification.qualify(settings,uuid.UUID(complete['book_id']))
        assert restored==complete['qualification']|{'deduplicated':True}
        from peritus.research import releases
        assert await releases.prepare(settings,uuid.UUID(complete['book_id']))==complete['release']|{'deduplicated':True}
        async with pool.connection() as conn:
            accepted=await __import__('peritus.execution.shadow_acceptance',fromlist=['record']).record(conn,uuid.UUID(complete['book_id']))
            assert accepted==complete['shadow_acceptance']
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==5
            assert (await (await conn.execute('SELECT count(*) AS n FROM shadow_decision')).fetchone())['n']==864



def fixture_freeze_period(settings,project,spec,catalog,frozen,directory,stopped=None):
    """Labelled catalog/native-auditor boundary; real private worker follows."""
    from peritus.research.evaluate import audit_compatible
    audit_compatible(project,frozen)
    assert catalog=={'records':[],'gaps':[],'fixture_label':'Synthetic full chronological input; no native acceptance'}
    count=0
    with (directory/'rounds.jsonl.gz').open('xb') as raw,gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0) as stream:
        for row in rounds(spec.begins_at-timedelta(days=1),8):
            at=datetime.fromisoformat(row['due_at'])
            if spec.warmup_start<=at<spec.ends_at:stream.write(canonical(row)+b'\n');count+=1
    manifest={'schema_version':3,'scope':'assigned_chronological_period','evaluation_hash':spec.digest,
        'source_hash':spec.source_hash,'rounds_sha256':checksum(directory/'rounds.jsonl.gz'),
        'fixture_label':catalog['fixture_label'],'admission_policies':['labeled-no-live-acceptance-fixture'],'coverage_gaps':[],
        'acceptance':{'integrity':'passed','unverified_remote_artifacts':0,'quality_counts':{},'rounds':count,'expected_rounds':count,
            'period_start':spec.warmup_start.isoformat(),'period_end':(spec.ends_at-timedelta(minutes=1)).isoformat()}}
    manifest['dataset_hash']=batch_selection.digest(manifest);write_json(directory/'manifest.json',manifest)
    return manifest


async def validation_and_calibration(settings,pool,facts,frozen,monkeypatch,tmp_path):
    from lifecycle_clock import Clock
    from peritus.operations import cos
    from test_job_archive import Store
    coordinator=importlib.import_module('peritus.research.evaluate')
    clock=Clock(settings.database_dsn,monkeypatch)
    # Nothing disables a temporal/identity guard: only test time is translated.
    async with pool.connection() as conn:
        disabled=await (await conn.execute("SELECT count(*) AS n FROM pg_trigger WHERE NOT tgisinternal AND tgenabled='D'")).fetchone()
        assert disabled['n']==0
        with pytest.raises(ValueError,match='not closed'):
            await coordinator.assign(pool,settings,uuid.UUID(frozen['id']),'validation')
        commitment=await (await conn.execute('SELECT * FROM validation_commitment')).fetchone()
    clock.move_to(commitment['ends_at']+timedelta(hours=1))
    await status(pool,'snapshot_collector','observing','Synthetic future capture heartbeat')
    monkeypatch.setattr(coordinator,'check_boundary',lambda _: {'state':'passed','fixture_label':'Host boundary covered independently'})
    async def catalog(conn,spec):return {'records':[],'gaps':[],'fixture_label':'Synthetic full chronological input; no native acceptance'}
    monkeypatch.setattr(coordinator,'assigned_catalog',catalog)
    monkeypatch.setattr(coordinator,'freeze_period',fixture_freeze_period)
    result=await coordinator.evaluate(settings,uuid.UUID(frozen['id']),'validation')
    assert result['outcome']=='exploratory_only'
    local=Store();monkeypatch.setattr(cos,'client',lambda _:local)
    assert await cos.archive_evaluations(pool,settings,20)==8
    async with pool.connection() as conn:
        validated=await qualification.validation_result(conn,settings,commitment)
        assert validated['numeric_gate']['outcome']=='passed' and validated['coverage']['complete']
        assigned=await batch_windows(conn,facts['batch_id'],'calibration')
        assert sum((w['ends_at']-w['begins_at']).days for w in assigned)==21
        assert assigned[0]['ends_at']<assigned[1]['begins_at']
        calibrated=await rehearsal_packet(conn,settings,facts['spec'],assigned[0]['begins_at'],'calibration')
        original=await qualification.original_run(conn,settings,calibrated['run_id'],facts['spec'].digest)
        assert original[1]['outcome']=='exploratory_only'
        chosen=await batch_selection.freeze(conn,settings,facts['batch_id'],'calibration')
        assert chosen['winner_run_id']==str(calibrated['run_id']) and chosen['outcome']=='selected'
        final=await finalists.commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],calibrated['run_id'])
        row=await (await conn.execute('SELECT * FROM finalist_commitment')).fetchone()
        assert commitment['ends_at']<=row['committed_at']<row['begins_at'] and row['ends_at']-row['begins_at']==timedelta(days=3)
        assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==5
    calendar={'fixture_label':'Time-translated peritus_test only, synthetic input, real arithmetic/loaders/gates',
        'validation':result,'validation_gate':validated['numeric_gate'],'calibration_selection':chosen,'future_shadow':final,'clock_rewrites':clock.rewrites}
    write_json(tmp_path/'calendar-rehearsal.json',calendar)
    settings,book,shadow_report=await positive_period(pool,settings,clock,calibrated,row,monkeypatch)
    write_json(tmp_path/'shadow-rehearsal.json',shadow_report)
    complete=await finish_publication(pool,settings,book,clock,monkeypatch)
    write_json(tmp_path/'complete-rehearsal.json',complete)
    return complete
