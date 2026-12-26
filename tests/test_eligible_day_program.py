"""Eligible-day selection and fences; all data/financial fixtures are synthetic."""
import copy
from datetime import datetime,timedelta,timezone
from pathlib import Path
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import program,registry,finalists
from peritus.research.calendar import serialized
from peritus.research.good_days import intervals
from peritus.research.historical_quality import ELIGIBLE_VERSION,attach,validate,capture_gate
from test_historical_program import END,NOW,dates,full_health


def selection(days,exposed=()):return program.select(days,exposed,now=NOW,version='historical_oos_program_v2')


def test_count_backward_latest_21_eligible_skips_bad_calendar_dates():
    eligible=dates(END-timedelta(days=28),END)
    for n in (3,6,17):eligible.remove((END-timedelta(days=n)).date().isoformat())
    p=selection(eligible)
    assert p['development_windows']==serialized(intervals(eligible[-21:-7]))
    assert p['validation_begins_at'].date().isoformat()==eligible[-7]
    assert p['validation_ends_at']==END
    assert p['development_ends_at']<=p['validation_begins_at']


def test_prior_exposure_cannot_be_undone_four_good_days_are_retained():
    eligible=dates(END-timedelta(days=28),END)
    for n in (3,6):eligible.remove((END-timedelta(days=n)).date().isoformat())
    p=selection(eligible,[(END-timedelta(days=28),END-timedelta(days=6))])
    assert p['validation_begins_at']==END-timedelta(days=5)
    assert p['validation_ends_at']==END+timedelta(days=3)
    assert p['development_ends_at']==END-timedelta(days=6)
    assert p['development_windows']==serialized(intervals(eligible[-18:-4]))


def segmented_packet(stage,seconds=864):
    count=14 if stage=='development' else 7
    days=[(END-timedelta(days=n)).date().isoformat() for n in range(count+2,0,-1) if n not in (3,6)]
    w=serialized(intervals(days))
    n=count*1440
    a=dict(integrity='passed',rounds=n,expected_rounds=n,missing_rounds=0,observations=n,
        observed_hours=count*24,unverified_remote_artifacts=0,quality_counts={},
        evidence_windows=w,native_sol_seven_day_gate=False,capture_seven_day_gate=False,
        period_start=w[0]['begins_at'],period_end=(datetime.fromisoformat(w[-1]['ends_at'])-timedelta(minutes=1)).isoformat())
    begin=datetime.fromisoformat(w[0]['begins_at'])+timedelta(hours=1)
    m=dict(acceptance=a,admission_policies=['original'],coverage_gaps=[dict(source='pumpportal',pool=None,
        started_at=begin.isoformat(),ended_at=(begin+timedelta(seconds=seconds)).isoformat()),
        dict(source='pumpportal',pool=None,started_at=(END-timedelta(days=3)).isoformat(),ended_at=(END-timedelta(days=2)).isoformat())])
    return m,w


@pytest.mark.parametrize('stage',['development','validation'])
@pytest.mark.parametrize('seconds,passed',[(864,True),(865,False)])
def test_identical_daily_quality_on_both_segmented_stages(stage,seconds,passed):
    m,w=segmented_packet(stage,seconds);before=copy.deepcopy(m)
    attach(m,stage,w,version=ELIGIBLE_VERSION);validate(m)
    assert capture_gate(m,'SOL') is passed
    assert m['coverage_gaps']==before['coverage_gaps']
    assert m['acceptance']['native_sol_seven_day_gate'] is False
    assert len(m['acceptance']['historical_quality']['daily_discovery_gap_seconds'])==(14 if stage=='development' else 7)


@pytest.mark.parametrize('stage',['development','validation'])
@pytest.mark.parametrize('change',[{'missing_rounds':1},{'unverified_remote_artifacts':1},{'rounds':1},
    {'quality_counts':{'unreviewed_selected_states':1}},{'evidence_windows':[]}])
def test_segmented_quality_does_not_relax_native_or_archive_proof(stage,change):
    m,w=segmented_packet(stage);m['acceptance'].update(change);attach(m,stage,w,version=ELIGIBLE_VERSION)
    if change=={'evidence_windows':[]} and stage=='development':
        with pytest.raises(ValueError,match='escapes assigned'):capture_gate(m,'SOL')
    else:assert not capture_gate(m,'SOL')


def test_sql_segmented_receipt_is_fail_closed_on_missing_or_null_fields(settings):
    m,w=segmented_packet('development');attach(m,'development',w,version=ELIGIBLE_VERSION);a=m['acceptance']
    with psycopg.connect(settings.database_dsn) as c:
        def accepted(v):return c.execute('SELECT research_historical_development_quality_valid(%s,%s,%s)',
            (Jsonb(v),datetime.fromisoformat(w[0]['begins_at']),datetime.fromisoformat(w[-1]['ends_at']))).fetchone()[0]
        assert accepted(a)
        for field in ['integrity','rounds','expected_rounds','missing_rounds','observed_hours','unverified_remote_artifacts','quality_counts','evidence_windows']:
            v=copy.deepcopy(a);v.pop(field);assert accepted(v) is False,field
            v=a|{field:None};assert accepted(v) is False,field
        for field in a['historical_quality']:
            v=copy.deepcopy(a);v['historical_quality'].pop(field);assert accepted(v) is False,field
            v=copy.deepcopy(a);v['historical_quality'][field]=None;assert accepted(v) is False,field


async def publish_projection(c,p,data):
    projected=await program.project(c,Path('config'),data)
    assert projected['development_data_ready']
    await c.execute("UPDATE service_status SET details=%s,updated_at=clock_timestamp() WHERE name='collection_integrity'",(Jsonb(projected),))
    return projected


@pytest.mark.asyncio
async def test_v2_seals_latest_split_and_protects_every_future_day(settings):
    from test_capture_boundary import ROLE, install_grants

    source,auditor,data=full_health(settings.database_dsn)
    # Two bad dates, including one in the older development selection.
    for n in (3,17):
        data['days'][-n]['archive_verified']=False
    with psycopg.connect(settings.database_dsn) as c:
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
        assert c.execute("""SELECT has_function_privilege('peritus_evaluator',
            'research_eligible_windows_valid(jsonb,timestamptz,timestamptz,integer)', 'EXECUTE')""").fetchone()[0]
        c.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(c,'peritus_evaluator')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c, c.transaction():
            await c.execute(f'SET LOCAL ROLE {ROLE}')
            p=await program.ensure(c,settings,source,auditor)
        assert p['policy']['version']=='historical_oos_program_v2'
        assert len(p['policy']['development_windows'])==2
        async with pool.connection() as c:
            await publish_projection(c,p,data)
            for a,b in [(p['validation_begins_at'],END),(END+timedelta(days=40),END+timedelta(days=41))]:
                assert not (await (await c.execute('SELECT research_round_scope_clear(%s,%s) AS v',(a,b))).fetchone())['v']
                with pytest.raises(psycopg.errors.RaiseException,match='protected|OOS'):
                    async with c.transaction():await finalists.disclose(c,a,b)
            assert (await (await c.execute('SELECT research_program_guards_intact() AS v')).fetchone())['v']
            ready=(await (await c.execute('SELECT research_program_oos_available(%s) AS v',(p['id'],))).fetchone())['v']
            assert len(ready)==7 and (END-timedelta(days=3)).date().isoformat() not in ready
            idea=await registry.register_idea(c,registry.load_idea(Path('config')))
            from peritus.research.policy import load_policy
            b=await registry.create_batch(c,idea,p['development_begins_at'].date(),load_policy(),
                program_id=p['id'],development_windows=p['policy']['development_windows'])
            assert b['development_windows']==p['policy']['development_windows']
            from peritus.research.calendar import development_batches
            chosen=dates(b['starts_at'],b['development_end'])
            chosen.remove((END-timedelta(days=17)).date().isoformat())
            window={'begins_at':b['starts_at'],'ends_at':b['development_end']}
            health={'data':{'development_begins_at':b['starts_at'].isoformat(),
                'development_dates':chosen,'program_id':str(p['id'])}}
            assert await development_batches(c,window,health,b['policy_hash'])==[b['id']]
            assert not await development_batches(c,window,health,'a'*64)
            # Same outer dates and length, different interior day.
            chosen[4]=(END-timedelta(days=17)).date().isoformat()
            chosen.sort()
            assert not await development_batches(c,window,health,b['policy_hash'])
            assert (await (await c.execute("SELECT research_evidence_windows(%s,'development') AS v",(b['id'],))).fetchone())['v']==p['policy']['development_windows']
            # Mutation of the protocol and malformed direct inserts are rejected.
            with pytest.raises(psycopg.errors.RaiseException,match='seven|source|OOS'):
                async with c.transaction():await c.execute('INSERT INTO research_program_oos_selection VALUES(%s,%s,%s,%s,DEFAULT)',(p['id'],Jsonb(ready),source,auditor))


@pytest.mark.asyncio
async def test_existing_program_upgrade_appends_and_skips_bad_days_without_reset(settings,monkeypatch):
    source,auditor,data=full_health(settings.database_dsn)
    policy=program.policy
    monkeypatch.setattr(program,'policy',lambda cfg:policy(cfg).model_copy(update={'version':'historical_oos_program_v1','qualification_requires_continuous_days':True}))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            # Mimic real history: twenty-two days already exposed, then four
            # usable dates interspersed with two bad dates.
            await finalists.disclose(c,END-timedelta(days=28),END-timedelta(days=6))
        async with pool.connection() as c:old=await program.ensure(c,settings,source,auditor)
        for n in (3,6):data['days'][-n]['archive_verified']=False
        with psycopg.connect(settings.database_dsn) as db:db.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
        monkeypatch.setattr(program,'policy',policy)
        async with pool.connection() as c:new=await program.upgrade(c,settings,source,auditor)
        assert new['id']==old['id'] and new['policy']['version']=='historical_oos_program_v2'
        assert new['development_begins_at']==old['development_begins_at'] and new['development_ends_at']==old['development_ends_at']
        async with pool.connection() as c:
            assert (await (await c.execute('SELECT to_jsonb(p) AS v FROM research_program p WHERE id=%s',(old['id'],))).fetchone())['v']['policy']==old['policy']
            status=(await (await c.execute('SELECT research_program_status() AS v')).fetchone())['v']
            assert status['validation_days_ready']==4 and status['quality_eligible_days_total']==26
            assert status['validation_end_is_estimate'] and status['new_oos_claim_for_exposed_history'] is False
            assert (END-timedelta(days=3)).date().isoformat() in status['excluded_validation_dates']
            assert len(status['validation_dates_ready'])==4
            for table in ('research_program_eligible_plan','research_program_oos_selection'):
                with pytest.raises(psycopg.errors.RaiseException,match='permanent|immutable'):
                    async with c.transaction():await c.execute(f'DELETE FROM {table}')


def v4_spec():
    from peritus.research.evaluation_spec import EvaluationSpec
    from test_prospective_calendar import native_spec
    m,w=segmented_packet('validation')
    a=datetime.fromisoformat(w[0]['begins_at'])
    return EvaluationSpec(version='chronological_execution_v4',stage='validation',batch_id=uuid.uuid4(),commitment_id=uuid.uuid4(),
        source_run_id=uuid.uuid4(),batch_start=(a-timedelta(days=14)).date(),source_hash='a'*64,source_spec=native_spec(),
        validation_begins_at=a,validation_windows=w,actual_development_end=a,
        validation_frozen_at=NOW,validation_sealed_at=NOW-timedelta(seconds=1),validation_program_id=uuid.uuid4())


def test_v4_evaluator_reads_exact_selected_minutes_and_restarts_warmup():
    from peritus.engine.evaluation import evaluate
    s=v4_spec();events=[]
    def rows():
        for w in s.validation_windows:
            t=w['begins_at']
            while t<w['ends_at']:
                yield dict(due_at=t.isoformat(),available_at=(t+timedelta(seconds=2)).isoformat(),observations=[],selected_pools=[],candidate_count=0,
                    policy_version='fixture',marks={'state':'valid','sol_usdc':'100'})
                t+=timedelta(minutes=1)
    summary=evaluate(rows(),s,events.append)
    assert summary['coverage']['period_rounds']==10080 and summary['coverage']['complete']
    assert summary['coverage']['warmup_rounds']==0
    with pytest.raises(ValueError,match='excluded'):
        evaluate([dict(due_at=(END-timedelta(days=3)).isoformat(),available_at=(END-timedelta(days=3)+timedelta(seconds=2)).isoformat(),observations=[],selected_pools=[],marks={})],s,lambda _:None)


@pytest.mark.asyncio
@pytest.mark.parametrize('segmented_development,roll',[(False,False),(True,False),(False,True)])
async def test_entire_v2_handoff_uses_exact_seven_days_and_publishes_once(settings,client,monkeypatch,segmented_development,roll):
    import importlib
    import test_batch_selection
    from test_batch_selection import synthetic_study,synthetic_loader,config
    from test_private_evaluation import local_settings
    from test_auth import login
    from test_research_controls import form
    from peritus.research import qualification,program_runtime
    from peritus.research.evaluate import load_commitment
    coordinator=importlib.import_module('peritus.research.evaluate')
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    monkeypatch.setattr(coordinator,'check_boundary',lambda _: {'state':'passed'})
    settings=local_settings(settings)
    def eligible_data(assigned):
        w=serialized(assigned)
        a=dict(integrity='passed',rounds=20160,expected_rounds=20160,observed_hours=336,missing_rounds=0,
            observations=20160,unverified_remote_artifacts=0,quality_counts={},evidence_windows=w,
            native_sol_seven_day_gate=False,capture_seven_day_gate=False,period_start=w[0]['begins_at'],
            period_end=(assigned[-1]['ends_at']-timedelta(minutes=1)).isoformat())
        m=dict(acceptance=a,admission_policies=['fixture'],coverage_gaps=[])
        attach(m,'development',w,version=ELIGIBLE_VERSION)
        return a
    monkeypatch.setattr(test_batch_selection,'data_evidence',eligible_data)
    source,auditor,data=full_health(settings.database_dsn)
    data['days'][-3]['archive_verified']=False
    if segmented_development:data['days'][-17]['archive_verified']=False
    if roll:
        # Early estimate includes the latest day. A delayed archive fills
        # the seventh slot before that day is ready, so it was never tested.
        for n in (1,4):data['days'][-n]['archive_verified']=False
    with psycopg.connect(settings.database_dsn) as c:c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            if roll:await finalists.disclose(c,END-timedelta(days=28),END-timedelta(days=9))
            p=await program.ensure(c,settings,source,auditor)
            if roll:
                assert p['validation_ends_at']>END
                assert (await (await c.execute("SELECT research_program_status() AS v")).fetchone())['v']['validation_days_ready']==6
                data['days'][-4]['archive_verified']=True
        async with pool.connection() as c:
            await publish_projection(c,p,data)
            b,v,r=await synthetic_study(c,settings,config(),start=p['development_begins_at'].date(),program_id=p['id'])
    login(client);assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
    sealed=await program_runtime.advance(settings)
    assert sealed['state']=='historical_oos_days_sealed'
    frozen=await program_runtime.advance(settings)
    assert frozen['state']=='historical_candidate_frozen'
    identity=uuid.UUID(frozen['id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            row,spec=await load_commitment(c,identity,'validation')
            assert spec.version=='chronological_execution_v4' and spec.actual_development_end==p['development_ends_at']
            assert len(spec.validation_windows)==2 and spec.ends_at==END-timedelta(days=int(roll))
            original=(await (await c.execute('SELECT * FROM research_program_oos_selection')).fetchone())
            assert len(original['dates'])==7
            with pytest.raises(psycopg.errors.RaiseException,match='permanent|immutable'):
                async with c.transaction():await c.execute("UPDATE research_program_oos_selection SET dates='[]'")
    result=await program_runtime.advance(settings)
    assert result['outcome']=='insufficient_evidence'
    def forbidden(*args,**kwargs):raise AssertionError('Released OOS cannot be recalculated')
    with monkeypatch.context() as checker:
        checker.setattr(coordinator,'assigned_catalog',forbidden)
        assert (await coordinator.evaluate(settings,identity,'validation',scheduled=True))['deduplicated']
    retired=await program_runtime.advance(settings)
    assert retired['reason']=='validation_not_passed'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            assert (await (await c.execute('SELECT count(*) AS n FROM evaluation_attempt')).fetchone())['n']==1
            assert (await (await c.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==5
            assert (await (await c.execute('SELECT * FROM research_program_oos_selection')).fetchone())==original
            assert (await (await c.execute('SELECT count(*) AS n FROM llm_request')).fetchone())['n']==0
            checks=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
            await c.execute(checks)
    if not roll:return
    from peritus.research import admission
    from peritus.research.job_fence import singleton
    async with singleton(settings.database_dsn) as guard:
        assert (await admission.one(guard,settings))['reason']=='awaiting_next_development_window'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            # A repeated timer tick must not reopen the same closed test.
            assert await program.ensure(c,settings,source,auditor) is None
            data['days'][-1]['archive_verified']=True
            await c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
            successor=await program.ensure(c,settings,source,auditor)
            assert successor and successor['id']!=p['id']
        # Like the scheduler, commit the program before starting a study.
        async with pool.connection() as c:
            await publish_projection(c,successor,data)
            status=(await (await c.execute('SELECT research_program_status() AS v')).fetchone())['v']
            repeated=original['dates'][1:]
            assert status['previously_tested_dates']==repeated and len(repeated)==6
            from peritus.web.research_progress import describe_program
            assert 'do not provide independent evidence' in describe_program(status)['selection_explanation']
            assert status['validation_dates_ready']==repeated+[(END-timedelta(days=1)).date().isoformat()]
            assert not set(status['development_dates']).intersection(status['validation_dates_ready'])
            assert not status['validation_commitment_id'] and not status['validation_outcome']
            with pytest.raises(psycopg.errors.RaiseException,match='protected|OOS'):
                async with c.transaction():await finalists.disclose(c,successor['validation_begins_at'],END)
            await synthetic_study(c,settings,config(horizon_minutes=20),
                start=successor['development_begins_at'].date(),program_id=successor['id'])
    assert (await program_runtime.advance(settings))['state']=='historical_oos_days_sealed'
    next_frozen=await program_runtime.advance(settings)
    assert next_frozen['state']=='historical_candidate_frozen' and next_frozen['id']!=frozen['id']
    assert (await program_runtime.advance(settings))['outcome']=='insufficient_evidence'
    with psycopg.connect(settings.database_dsn) as c:
        assert c.execute('SELECT count(*) FROM evaluation_release').fetchone()==(2,)
        assert c.execute('SELECT count(*) FROM research_round_trial').fetchone()==(10,)
        assert c.execute('SELECT dates FROM research_program_oos_selection WHERE program_id=%s',(p['id'],)).fetchone()==(original['dates'],)
        assert c.execute('SELECT count(*) FROM llm_request').fetchone()==(0,)
        c.execute(checks)


def test_dashboard_explains_eligible_days_overlap_and_conditional_timing():
    from peritus.web.research_progress import describe_program
    value=dict(version='historical_oos_program_v2',state='validation_data_collecting',validation_ends_at=END.isoformat(),
        quality_eligible_days_total=26,validation_days_ready=4,validation_end_is_estimate=True,
        validation_dates_ready=['2026-11-21','2026-11-22','2026-11-24','2026-11-25'],
        excluded_validation_dates={'2026-11-23':['discovery_loss_exceeds_one_percent']})
    result=describe_program(value)
    assert '26 quality-eligible' in result['selection_explanation'] and '4 of 7' in result['selection_explanation']
    assert 'already used for development' in result['selection_explanation'] and 'Conditional estimate' in result['validation_timing_explanation']
    assert '14 minutes 24 seconds' in result['excluded_validation_dates_display']['2026-11-23'][0]


def test_unresolved_stress_inventory_publishes_insufficiency_without_crossing_gap():
    from peritus.engine.evaluation import evaluate as oos_evaluate
    from peritus.engine.study import evaluate as study_evaluate
    from test_evaluation import shifted
    from test_study import study_spec
    s=v4_spec()
    # USD fixture only exercises clock/book mechanics; production v4 requires SOL.
    source=study_spec(cooldown_minutes=0,horizon_minutes=20)
    s=s.model_copy(update={'source_spec':source})
    a,b=s.validation_windows[:2]
    early=list(shifted(a['begins_at'],130))
    after=list(shifted(b['begins_at'],10))
    events=[];summary=oos_evaluate(early+after,s,events.append)
    assert 'unresolved_evidence_boundary' in summary['insufficient_reasons']
    assert summary['numeric_gate']['outcome']=='insufficient_evidence'
    assert any(e['type']=='evidence_boundary_blocked' for e in events)
    assert all(datetime.fromisoformat(e['at'])<a['ends_at'] for e in events if e['type']=='journal')
    assert summary['coverage']['period_rounds']==140
    # Same behavior for a new development packet, while its old reader retains
    # the original fail-closed exception rather than reinterpreting old bytes.
    raw=[]
    for window,rows in ((a,early),(b,after)):
        raw.extend(r|{'evidence_window':serialized([window])[0]} for r in rows)
    with pytest.raises(ValueError,match='cannot cross'):study_evaluate(raw,source,lambda _:None)
    result=study_evaluate(raw,source,lambda _:None,eligible_days=True)
    assert 'unresolved_evidence_boundary' in result['insufficient_reasons']
    assert result['cases']['baseline']['books']['candidate']['summary']['counts']['unresolved_evidence_boundary']==1


@pytest.mark.asyncio
async def test_program_experiment_cap_counts_the_union_under_one_root(settings):
    from test_sol_policy import spec
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            p=await program.ensure(conn,settings,source,auditor)
            await publish_projection(conn,p,data)
            trials=[await registry.prepare(conn,settings,spec().model_copy(update={'lookback_minutes':30+n}))
                for n in range(12)]
            first=await registry.reserve_experiment(conn,p['id'],trials[:6])
            assert first['counted_configurations']==6
            assert await registry.reserve_experiment(conn,p['id'],trials[:6])==first
            assert (await registry.reserve_experiment(conn,p['id'],[trials[0],*trials[6:10]]))['counted_configurations']==10
            with pytest.raises(psycopg.errors.RaiseException,match='Complete experiment configuration allowance exhausted'):
                async with conn.transaction():
                    await registry.reserve_experiment(conn,p['id'],[trials[0],trials[10]])
            assert (await registry.reserve_experiment(conn,p['id'],trials[10:]))['counted_configurations']==2
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==12
