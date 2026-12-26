"""Trusted queue mechanics with labeled source/data fixtures and no providers."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import subprocess
import asyncio
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import admission,tools,jobs,run,graph_spec,job_recovery
from peritus.research.context import research_context
from peritus.research.files import canonical,write_json
from peritus.research.job_fence import singleton
from test_research_graph import admitted
from test_experiment_proposals import original_card,request
from test_capture_boundary import ROLE,install_grants
from test_private_evaluation import local_settings,add_native


@pytest.mark.asyncio
async def test_missing_enablement_data_or_source_cannot_admit_or_spend_a_trial(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        proposal=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='waiting' and result['reason']=='discovery_not_admitted'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==0
        assert conn.execute("SELECT count(*) AS n FROM research_tool_call WHERE action='admit_experiment'").fetchone()['n']==0


@pytest.mark.asyncio
async def test_sealed_program_admits_counted_edge_screen_once(settings):
    from peritus.research import program
    from test_eligible_day_program import publish_projection
    from test_historical_program import full_health

    settings=local_settings(settings)
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            sealed=await program.ensure(conn,settings,source,auditor)
            await publish_projection(conn,sealed,data)
            await conn.execute('UPDATE control SET research_running=true')
        note,retrieval=await original_card(pool,settings)
        proposal=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,analysis='edge_screen'))
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued',result
        assert result['proposal_id']==proposal['data']['proposal_id']
        assert (await admission.one(guard,settings))['reason']=='original_job_first'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('''SELECT count(*) FROM research_run_job j
            JOIN research_program_experiment_trial m USING (batch_id,variant_id)
            WHERE m.program_id=%s AND m.root_variant_id=j.variant_id AND j.attempt=0''',
            (sealed['id'],)).fetchone()==(1,)
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(1,)


@pytest.mark.asyncio
async def test_grounded_admission_uses_source_owned_identity_and_one_shared_reservation(settings):
    import importlib.util
    module_spec=importlib.util.spec_from_file_location('worker_priority',Path('deploy/research-worker-priority.py'))
    priority=importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(priority)
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        proposal=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
    assert await asyncio.to_thread(priority.pending,settings)
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued',result
        assert result['proposal_id']==proposal['data']['proposal_id'] and result['new_opportunity']
        assert result['family_key']=='reviewed_price_momentum_v1'
        assert result['grounded_hypothesis']['hypothesis']['prediction']==proposal['data']['prediction']
        order=await admission.progress(guard.connection)
        assert order['new_candidate_opportunities']==1 and order['preferred_purpose']=='exploration'
        assert (await admission.one(guard,settings))['reason']=='original_job_first'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==1
        assert conn.execute('SELECT count(*) AS n FROM research_round').fetchone()['n']==1
        assert conn.execute('SELECT count(*) AS n FROM research_run_job').fetchone()['n']==1
        value=conn.execute("SELECT result->'data' AS value FROM research_tool_call WHERE action='admit_experiment'").fetchone()['value']
        assert conn.execute('SELECT research_experiment_admission_valid(%s::jsonb) AS valid',
            (Jsonb(value),)).fetchone()['valid']
    assert not await asyncio.to_thread(priority.pending,settings)


@pytest.mark.asyncio
async def test_only_exhausted_scheduled_job_changes_the_planning_frontier(settings):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
    async with singleton(settings.database_dsn) as guard:
        job=await admission.one(guard,settings)
        identity=job['job_id']
        conn=guard.connection

        async def revision():
            return (await (await conn.execute('SELECT research_graph_revision() AS revision')).fetchone())['revision']

        before=await revision()
        for attempt in (1,2):
            await conn.execute("UPDATE research_run_job SET state='running',attempt=%s,error_code=NULL WHERE id=%s",
                (attempt,identity))
            assert await revision()==before
            await conn.execute("UPDATE research_run_job SET state='technical_failure',error_code='WorkerFailure' WHERE id=%s",
                (identity,))
            assert (await revision()==before)==(attempt==1)
        assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_scheduled_recovery_targets_only_the_current_admitted_job(settings):
    import importlib.util
    import json
    import sys
    from peritus.operations.integrity import auditor_hash
    from peritus.research.job_fence import LOCK, CAPTURE_CACHE_LOCK, RETRYABLE
    from peritus.operations.records import status

    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
        async with singleton(settings.database_dsn) as guard:
            job=await admission.one(guard,settings)
        wait={'job_id':job['job_id'],'reason':'original_input_build_headroom_unavailable',
              'required_free_bytes':18*2**30}
        await status(pool,'research_job','waiting','Fixture capacity wait.',wait)

    module_spec=importlib.util.spec_from_file_location('development_hydration',Path('deploy/hydrate-development.py'))
    hydration=importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(hydration)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
    script=hydration.DB_HELPER.replace('dbname=peritus user=postgres host=/var/run/postgresql',settings.database_dsn)
    project=settings.config_file.parent.parent
    args=[sys.executable,'-c',script,'scheduled',str(LOCK),str(CAPTURE_CACHE_LOCK),json.dumps(RETRYABLE),
          graph_spec.identity(project),auditor_hash(project)]
    result=subprocess.run(args,input='',capture_output=True,text=True,check=True,timeout=15)
    lock,planned=map(json.loads,result.stdout.splitlines())
    assert lock['acquired'] and planned['id']==job['job_id']
    assert planned['required_free_bytes']==wait['required_free_bytes']
    async with make_pool(settings.database_dsn) as pool:
        await status(pool,'research_job','waiting','Fixture collection capacity wait.',
            {'job_id':job['job_id'],'reason':'local_disk_below_collection_floor'})
    # Headroom is above the emergency threshold, but insufficient for a new packet.
    space=[str(n) for n in (13*2**30,10*2**30,768*2**20,2*2**30)]
    result=subprocess.run(args+space,input='',capture_output=True,text=True,check=True,timeout=15)
    lock,planned=map(json.loads,result.stdout.splitlines())
    assert lock['acquired'] and planned['pressure']
    assert planned['required_free_bytes']==16*2**30+768*2**20
    with psycopg.connect(settings.database_dsn) as conn:
        begins,ends=conn.execute('SELECT begins_at,ends_at FROM research_run_job WHERE id=%s',(job['job_id'],)).fetchone()
    assert any(datetime.fromisoformat(item['begins_at'])<=begins
        and datetime.fromisoformat(item['ends_at'])>=ends for item in planned['windows'])
    new_source='f'*64
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        old=conn.execute('SELECT engineering_hash,source_hash,config_hash FROM research_run_job WHERE id=%s',
            (job['job_id'],)).fetchone()
        conn.execute('UPDATE control SET research_engineering_hash=%s WHERE singleton',(new_source,))
    async with make_pool(settings.database_dsn) as pool:
        await status(pool,'research_job','waiting','Fixture capacity wait after reviewed source recovery.',wait)
    recovery={'job_id':job['job_id'],'auditor_hash':args[-1],'catalog_hash':'a'*64}|old
    recovered_args=args[:-2]+[new_source,args[-1]]+space
    result=subprocess.run(recovered_args+[json.dumps([recovery])],input='',capture_output=True,text=True,check=True,timeout=15)
    lock,planned=map(json.loads,result.stdout.splitlines())
    assert lock['acquired'] and planned['id']==job['job_id'] and planned['reviewed_catalog_hash']==recovery['catalog_hash']
    recovery['source_hash']='e'*64
    result=subprocess.run(recovered_args+[json.dumps([recovery])],input='',capture_output=True,text=True,check=True,timeout=15)
    assert list(map(json.loads,result.stdout.splitlines()))==[{'acquired':True},None]
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('UPDATE control SET research_running=false WHERE singleton')
    result=subprocess.run(args+space,input='',capture_output=True,text=True,check=True,timeout=15)
    assert list(map(json.loads,result.stdout.splitlines()))==[{'acquired':True},None]


@pytest.mark.asyncio
async def test_serial_worker_connects_grounded_prediction_actual_inputs_and_one_original_job(settings,monkeypatch,tmp_path):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        proposed=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
    create=asyncio.create_subprocess_exec
    async def declared_before_child(*args,**kwargs):
        if 'peritus.research.packet' in args:return await create(*args,**kwargs)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute("SELECT count(*) FROM research_tool_call WHERE action='bind_experiment_plan'").fetchone()==(1,)
        return await create(*args,**kwargs)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',declared_before_child)
    result=await jobs.work(settings,scheduled=True)
    assert result['state']=='completed' and result['outcome']=='insufficient_evidence'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        declared=conn.execute("SELECT * FROM research_tool_call WHERE action='freeze_experiment_plan'").fetchone()
        binding=conn.execute("SELECT * FROM research_tool_call WHERE action='bind_experiment_plan'").fetchone()
        queued=conn.execute("SELECT * FROM research_tool_call WHERE action='admit_experiment'").fetchone()
        assert binding['result']['data']['plan_id']==str(declared['id'])
        assert binding['result']['data']['plan_result_hash']==declared['result_hash']
        assert binding['result']['data']['admission_id']==str(queued['id'])
        assert queued['result']['data']['proposal_id']==proposed['data']['proposal_id']
        assert declared['result']['data']['actual_data_scope']['acceptance']['rounds']==1
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==1
    again=await jobs.work(settings,scheduled=True)
    assert again['state']=='waiting' and again['reason']=='no_worthwhile_admissible_opportunity'
    dump=tmp_path/'grounded-plan.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- grounded_experiment_admission_restore_v1_begin');end=recipe.index('  -- grounded_experiment_admission_restore_v1_end')
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
    assert await jobs.work(settings,uuid.UUID(result['job_id']))==result


@pytest.mark.asyncio
async def test_two_explorations_then_improvement_persists_across_actual_dump_restore(settings,monkeypatch,tmp_path):
    import test_research_similarity as signals
    from test_experiment_proposals import positive_summary
    settings=await admitted(settings)
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    monkeypatch.setattr(signals,'START',begins)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original,_,_=await signals.original(conn,settings,span_days=14,summary=positive_summary(),complete_coverage=True)
        for purpose,feature,lookback in [('exploration','steady_return_fraction',15),('improvement','steady_return_fraction',30),
                ('exploration','price_reversal',15),('improvement','steady_return_fraction',60),
                ('exploration','momentum',30),('exploration','price_reversal',60)]:
            changes={'origin':'development_result','development_run_ids':[str(original)]} if purpose=='improvement' else {}
            note,retrieval=await original_card(pool,settings,**changes)
            await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,purpose=purpose,
                parameters={'feature':feature,'lookback_minutes':lookback,'horizon_minutes':15,'top_n':3}))
    sequence=[]
    for index in range(6):
        async with singleton(settings.database_dsn) as guard:
            result=await admission.one(guard,settings);assert result['state']=='queued',result
            sequence.append(result['purpose'])
            # Labeled canceled candidate opportunities still retain counted
            # reservations. No synthetic performance is manufactured here.
            await guard.connection.execute("UPDATE research_run_job SET state='cancelled' WHERE id=%s",(uuid.UUID(result['job_id']),))
        if index==1:
            dump=tmp_path/'queue.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
            assert done.returncode==0,done.stderr.decode()
            with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
            done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
            assert done.returncode==0,done.stderr.decode()
            recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- grounded_experiment_admission_restore_v1_begin');end=recipe.index('  -- grounded_experiment_admission_restore_v1_end')
            with psycopg.connect(settings.database_dsn) as conn:conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
    assert sequence==['exploration','exploration','improvement']*2
    async with singleton(settings.database_dsn) as guard:
        assert (await admission.progress(guard.connection))['new_candidate_opportunities']==6
        assert not await admission.pending(guard.connection,result['engineering_hash'])


@pytest.mark.asyncio
async def test_reference_budget_refusal_rolls_back_all_partial_reservations_without_new_round(settings):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        for lookback in (5,10,15,20,30,60,120,240):
            await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,
                parameters={'feature':'steady_return_fraction','lookback_minutes':lookback,'horizon_minutes':15,'top_n':3}))
        study=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,analysis='replay_stability',
            parameters={'feature':'price_reversal','lookback_minutes':15,'horizon_minutes':15,'top_n':3}))
    for _ in range(8):
        async with singleton(settings.database_dsn) as guard:
            result=await admission.one(guard,settings);assert result['state']=='queued',result
            if _%3==2:assert result['fallback_other_purpose']
            await guard.connection.execute("UPDATE research_run_job SET state='cancelled' WHERE id=%s",(uuid.UUID(result['job_id']),))
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='waiting'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for table in ('strategy_variant','strategy_trial','research_round_trial','research_run_job'):
            assert conn.execute('SELECT count(*) AS n FROM '+table).fetchone()['n']==8
        assert conn.execute('SELECT count(*) AS n FROM research_round').fetchone()['n']==1
        blocked=conn.execute("SELECT result->'data' AS value FROM research_tool_call WHERE action='admit_experiment' AND request->>'proposal_id'=%s",
            (study['data']['proposal_id'],)).fetchone()['value']
        assert blocked['state']=='blocked' and 'allowance exhausted' in blocked['reason']


@pytest.mark.asyncio
async def test_real_evaluator_grants_admit_without_control_write_or_private_validator_access(settings):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE);install_grants(conn,'peritus_evaluator')
    async with singleton(settings.database_dsn) as guard:
        await guard.connection.execute('SET ROLE '+ROLE)
        assert (await admission.one(guard,settings))['state']=='queued'
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with guard.connection.transaction():await guard.connection.execute('SELECT research_experiment_admission_valid(%s)',(Jsonb({}),))


@pytest.mark.parametrize('action',['register_candidate','submit_run','admit_experiment','bind_experiment_plan','reuse_experiment_evidence'])
def test_model_decision_menu_has_no_direct_or_internal_admission_action(action):
    from peritus.research.tool_contracts import ToolDecision
    with pytest.raises(ValueError):ToolDecision.model_validate_json(canonical({'request':{'action':action},'rationale':'No model authority is granted.'}),strict=True)


@pytest.mark.asyncio
async def test_available_measured_redundancy_is_enforced_without_an_optional_model_comparison(settings,monkeypatch):
    import test_research_similarity as signals
    settings=await admitted(settings)
    monkeypatch.setattr(signals,'START',datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await signals.original(conn,settings,1,span_days=14)
            related,_,_=await signals.original(conn,settings,2,span_days=14)
        note,memory=await original_card(pool,settings)
        payload=request(note,memory,parameters={'feature':'residual_momentum','lookback_minutes':15,'horizon_minutes':15,'top_n':3})
        first=await tools.call(pool,settings,uuid.uuid4(),payload)
    async with singleton(settings.database_dsn) as guard:
        assert (await admission.one(guard,settings))['state']=='waiting'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        # The new-information gate refuses this nearby insufficient test even
        # before it reaches the queue; serial measured-similarity review remains.
        assert first['data']['state']=='blocked_evidence'
        assert 'nearby_follow_up_requires_new_information_argument' in first['data']['blockers']
        assert conn.execute("SELECT count(*) AS n FROM research_tool_call WHERE action='admit_experiment'").fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==2
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings,development_run_ids=[str(related)])
        payload=request(note,memory,parameters=payload['parameters'])
        refined=await tools.call(pool,settings,uuid.uuid4(),payload|{'incremental_prediction':
            'The same causal ranking should distinguish net outcomes at a fixed top-three budget after the original costs.'})
        assert refined['data']['proposal_id']!=first['data']['proposal_id']
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued' and result['signal_comparisons'][0]['state']=='substantial_redundancy'
        assert result['family_key']=='reviewed_price_momentum_v1'


@pytest.mark.asyncio
async def test_queued_exact_original_manual_evidence_is_reused_without_compute_or_new_opportunity(settings,monkeypatch,tmp_path):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings)
        proposed=await tools.call(pool,settings,uuid.uuid4(),request(note,memory))
    spec_file=tmp_path/'declared.json';write_json(spec_file,proposed['data']['configuration'])
    original=await run.replay(settings,spec_file=spec_file,idea_file=settings.config_file.parent/'research/momentum_idea.json')
    async with singleton(settings.database_dsn) as guard:assert (await admission.one(guard,settings))['state']=='queued'
    def forbidden(*args,**kwargs):raise AssertionError('Exact original evidence must not compute again')
    monkeypatch.setattr(run,'compute',forbidden)
    result=await jobs.work(settings,scheduled=True)
    assert result['run_id']==original['run_id'] and result['state']=='completed'
    async with singleton(settings.database_dsn) as guard:
        assert (await admission.progress(guard.connection))['new_candidate_opportunities']==0
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==1
        reused=conn.execute("SELECT result->'data' AS value FROM research_tool_call WHERE action='reuse_experiment_evidence'").fetchone()['value']
        assert reused['run_id']==original['run_id'] and reused['new_compute'] is False
    assert await jobs.work(settings,uuid.UUID(result['job_id']))==result


@pytest.mark.asyncio
async def test_pause_retains_original_pending_opportunity_then_resume_admits_once(settings):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings)
        proposal=await tools.call(pool,settings,uuid.uuid4(),request(note,memory))
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=false')
    async with singleton(settings.database_dsn) as guard:assert (await admission.one(guard,settings))['state']=='waiting'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM research_run_job').fetchone()==(0,)
        conn.execute('UPDATE control SET research_running=true')
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued' and result['proposal_id']==proposal['data']['proposal_id']


@pytest.mark.asyncio
async def test_crash_after_grounded_plan_recovers_original_job_before_any_new_admission(settings,monkeypatch):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings)
        for top in (3,4):await tools.call(pool,settings,uuid.uuid4(),request(note,memory,
            parameters={'feature':'steady_return_fraction','lookback_minutes':15,'horizon_minutes':15,'top_n':top}))
    create=asyncio.create_subprocess_exec
    async def interrupted(*args,**kwargs):
        if 'peritus.research.packet' in args:return await create(*args,**kwargs)
        raise RuntimeError('Labeled crash after grounded plan before child')
    with monkeypatch.context() as patch:
        patch.setattr(asyncio,'create_subprocess_exec',interrupted)
        with pytest.raises(RuntimeError,match='Labeled crash'):await jobs.work(settings,scheduled=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute("SELECT * FROM research_tool_call WHERE action IN ('admit_experiment','freeze_experiment_plan','bind_experiment_plan') ORDER BY id").fetchall()
        assert len(original)==3
    async def forbidden(*args,**kwargs):raise AssertionError('Recover the original job before admitting another opportunity')
    monkeypatch.setattr(admission,'one',forbidden)
    assert (await jobs.work(settings,scheduled=True))['state']=='completed'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute("SELECT * FROM research_tool_call WHERE action IN ('admit_experiment','freeze_experiment_plan','bind_experiment_plan') ORDER BY id").fetchall()==original
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==1


@pytest.mark.asyncio
async def test_concurrent_serial_workers_admit_and_compute_only_one_original_opportunity(settings,monkeypatch):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(note,memory))
    values=await asyncio.gather(jobs.work(settings,scheduled=True),jobs.work(settings,scheduled=True))
    assert sorted(value['state'] for value in values)==['completed','waiting']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM research_run_job').fetchone()['n']==1
        assert conn.execute("SELECT count(*) AS n FROM research_tool_call WHERE action='admit_experiment'").fetchone()['n']==1


@pytest.mark.asyncio
async def test_pause_during_admission_rolls_back_trial_job_and_disposition_and_retains_opportunity(settings,monkeypatch):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings)
        proposed=await tools.call(pool,settings,uuid.uuid4(),request(note,memory))
    execute=tools.execute
    async def paused(*args,**kwargs):
        result=await execute(*args,**kwargs)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test';conn.execute('UPDATE control SET research_running=false')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(tools,'execute',paused)
        async with singleton(settings.database_dsn) as guard:
            result=await admission.one(guard,settings)
            assert result['reason']=='discovery_admission_stopped'
    with psycopg.connect(settings.database_dsn) as conn:
        for table in ('strategy_trial','research_run_job','research_round'):
            assert conn.execute('SELECT count(*) FROM '+table).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM research_tool_call WHERE action='admit_experiment'").fetchone()==(0,)
        conn.execute('UPDATE control SET research_running=true')
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued' and result['proposal_id']==proposed['data']['proposal_id']


@pytest.mark.parametrize('identity',['peritus_evaluator','peritus_model','peritus_agent','peritus_lab',
    'peritus_collector','peritus_check','peritus_research'])
def test_upgraded_grants_remove_private_discovery_validator_access(database,identity):
    with psycopg.connect(database) as conn:
        try:
            conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
            conn.execute('GRANT EXECUTE ON FUNCTION research_experiment_admission_valid(jsonb),guard_grounded_experiment() TO '+ROLE)
            install_grants(conn,identity)
            conn.execute('SET LOCAL ROLE '+ROLE)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute("SELECT research_experiment_admission_valid('{}')")
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_backlog_changes_for_new_weekly_audited_data_but_not_clock_or_subweekly_movement(settings):
    from test_research_rounds import batch,trial,START
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original=await batch(conn);await trial(conn,original,0)
        async def context_at(step):
            begins=datetime.combine(START+timedelta(days=step),datetime.min.time(),tzinfo=timezone.utc)
            dates=[(begins+timedelta(days=day)).date().isoformat() for day in range(14)]
            async with pool.connection() as conn:
                await conn.execute("""UPDATE service_status SET details=details||%s,updated_at=clock_timestamp()
                    WHERE name='collection_integrity'""",(Jsonb({'development_dates':dates,
                    'development_begins_at':begins.isoformat(),'development_ends_at':(begins+timedelta(days=14)).isoformat()}),))
                return await research_context(conn,settings)
        first=await context_at(1);clock=await context_at(1);next_day=await context_at(2);next_week=await context_at(7)
        assert first['backlog_hash']==clock['backlog_hash']==next_day['backlog_hash']
        assert first['backlog']['admissible_next_development'] is None
        assert next_week['backlog_hash']!=first['backlog_hash']
        assert next_week['backlog']['admissible_next_development']['advances_round']
        assert len(next_week['backlog']['admissible_next_development']['accepted_dates'])==14
        # Context alone never declares a fresh allowance or reserves a trial.
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
            await conn.execute('UPDATE control SET research_running=false')
            assert (await research_context(conn,settings))['backlog']['admissible_next_development'] is None


def test_calendar_scope_decision_does_not_advance_on_exhaustion_or_ordinary_clock_movement():
    now=datetime.now(timezone.utc);begin=now.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=30)
    latest={'starts_at':begin,'development_end':begin+timedelta(days=14)}
    for step in (0,1,6,7):
        scope=admission.development_window({'data':{'development_begins_at':(begin+timedelta(days=step)).isoformat()}},latest,now=now)
        assert scope['advances_round']==(step==7)
        assert scope['begins_at']==begin+timedelta(days=7 if step==7 else 0)
    with pytest.raises(ValueError,match='observed development'):
        admission.development_window({'data':{'development_begins_at':now.isoformat()}},None,now=now)


@pytest.mark.asyncio
async def test_unsettled_actual_window_keeps_original_opportunity_without_terminal_admission(settings,monkeypatch):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings)
        proposal=await tools.call(pool,settings,uuid.uuid4(),request(note,memory))
    original=admission.target_batch
    async def unsettled(*args):raise admission.DevelopmentNotReady('Labeled two-minute settling wait')
    with monkeypatch.context() as patch:
        patch.setattr(admission,'target_batch',unsettled)
        async with singleton(settings.database_dsn) as guard:
            result=await admission.one(guard,settings)
            assert result['reason']=='actual_development_scope_unsettled'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM research_tool_call WHERE action='admit_experiment'").fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(0,)
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued' and result['proposal_id']==proposal['data']['proposal_id']


@pytest.mark.asyncio
async def test_missing_original_improvement_packet_waits_then_recovers_without_redeclaring_opportunity(settings,monkeypatch):
    import test_research_similarity as signals
    from test_experiment_proposals import positive_summary
    settings=await admitted(settings)
    monkeypatch.setattr(signals,'START',datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,files,_=await signals.original(conn,settings,span_days=14,summary=positive_summary(),complete_coverage=True)
        note,memory=await original_card(pool,settings,origin='development_result',development_run_ids=[str(identity)])
        proposal=await tools.call(pool,settings,uuid.uuid4(),request(note,memory,purpose='improvement'))
    artifact=files['report.json'];saved=artifact.read_bytes();artifact.unlink()
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['reason']=='original_development_evidence_unavailable'
        assert len(await admission.pending(guard.connection,proposal['data']['engineering_hash']))==1
    artifact.write_bytes(saved)
    async with singleton(settings.database_dsn) as guard:
        result=await admission.one(guard,settings)
        assert result['state']=='queued' and result['proposal_id']==proposal['data']['proposal_id']
        assert result['fallback_other_purpose']


@pytest.mark.asyncio
async def test_source_change_alone_cannot_repeat_an_unchanged_failed_development_calculation(settings,monkeypatch):
    import test_research_similarity as signals
    settings=await admitted(settings)
    monkeypatch.setattr(signals,'START',datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,_=await signals.original(conn,settings,3,span_days=14,
                summary={'numeric_gate':{'outcome':'rejected','failed_reasons':['nonpositive_net_pnl']}})
        note,memory=await original_card(pool,settings,origin='development_result',development_run_ids=[str(identity)])
        result=await tools.call(pool,settings,uuid.uuid4(),request(note,memory,
            parameters={'feature':'residual_momentum','lookback_minutes':15,'horizon_minutes':15,'top_n':3}))
        assert result['data']['state']=='evidence_reused'
        assert result['data']['existing_evidence']['run_id']==str(identity)
        assert result['data']['existing_evidence']['numeric_outcome']=='rejected'
    async with singleton(settings.database_dsn) as guard:
        assert (await admission.one(guard,settings))['state']=='waiting'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute("SELECT count(*) AS n FROM research_tool_call WHERE action='admit_experiment'").fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==1
        assert conn.execute('SELECT count(*) AS n FROM research_run_job').fetchone()['n']==0


@pytest.mark.asyncio
async def test_reviewed_orchestration_recovery_uses_original_job_packet_and_last_attempt(settings,monkeypatch,tmp_path):
    import json
    from peritus.operations.integrity import auditor_hash
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
    async def interrupted(*a,**kw):raise RuntimeError('Labeled orchestration failure before child compute')
    with monkeypatch.context() as patch:
        patch.setattr(run,'compute',interrupted)
        with pytest.raises(RuntimeError):await jobs.work(settings,scheduled=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        original=c.execute('SELECT * FROM research_run_job').fetchone()
        assignment=c.execute('SELECT * FROM research_job_assignment').fetchone()
        trial_count=c.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']
    current='9'*64;monkeypatch.setattr(graph_spec,'identity',lambda _:current)
    # Labeled owner fixture for the newly approved orchestration source. Real
    # production uses the existing root approval and authenticated enable flow.
    with psycopg.connect(settings.database_dsn) as c:c.execute('UPDATE control SET research_engineering_hash=%s',(current,))
    with pytest.raises(ValueError):await jobs.work(settings,scheduled=True)
    folder=tmp_path/'reviewed-config';(folder/'research').mkdir(parents=True)
    entry={k:original[k] for k in ('engineering_hash','source_hash','config_hash')}
    entry.update(job_id=str(original['id']),catalog_hash=assignment['catalog_hash'],auditor_hash=auditor_hash(Path.cwd()),
        reason='Labeled reviewed orchestration repair. Original kernel, packet, trial and two attempts remain fixed.')
    (folder/'research/job_recoveries.json').write_text(json.dumps({'version':'reviewed_original_job_recoveries_v1','jobs':[entry]}))
    reviewed=job_recovery.reviewed
    monkeypatch.setattr(job_recovery,'reviewed',lambda config,*args:reviewed(config.model_copy(update={'config_file':folder/'application.toml'}),*args))
    result=await jobs.work(settings,scheduled=True)
    assert result['state']=='completed' and not result['qualification_eligible']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        after=c.execute('SELECT * FROM research_run_job').fetchone()
        assert after['id']==original['id'] and after['engineering_hash']==original['engineering_hash']
        assert after['run_id']==original['run_id'] and after['attempt']==2
        assert c.execute('SELECT * FROM research_job_assignment').fetchone()==assignment
        assert c.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==trial_count
        assert c.execute('SELECT count(*) AS n FROM research_run_job').fetchone()['n']==1


@pytest.mark.asyncio
async def test_active_planner_alone_does_not_request_eviction_for_a_speculative_packet(settings):
    import importlib.util
    import json
    import sys
    from peritus.operations.integrity import auditor_hash
    from peritus.research import graph
    from peritus.research.job_fence import LOCK,CAPTURE_CACHE_LOCK,RETRYABLE
    from test_research_graph import ModelStub,ToolStub
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        result=await graph.step(settings,tools=ToolStub(pool,settings),inference=ModelStub([
            {'action':'search_catalog','query':'labeled capacity fixture'}]))
        assert result['state']=='active'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        assert conn.execute('SELECT count(*) FROM research_run_job').fetchone()==(0,)
    spec=importlib.util.spec_from_file_location('hydration',Path('deploy/hydrate-development.py'))
    hydration=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hydration)
    script=hydration.DB_HELPER.replace('dbname=peritus user=postgres host=/var/run/postgresql',settings.database_dsn)
    project=settings.config_file.parent.parent
    for free in (13*2**30,10*2**30+1024):
        args=[sys.executable,'-c',script,'scheduled',str(LOCK),str(CAPTURE_CACHE_LOCK),json.dumps(RETRYABLE),
            graph_spec.identity(project),auditor_hash(project),str(free),str(10*2**30),str(768*2**20),str(2*2**30)]
        response=subprocess.run(args,input='',capture_output=True,text=True,check=True,timeout=15)
        lock,plan=map(json.loads,response.stdout.splitlines())
        assert lock['acquired']
        if free>11*2**30:assert plan is None
        else:assert plan['pressure'] and plan['required_free_bytes']==11*2**30
