from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import program,registry,graph_spec


@pytest.fixture(autouse=True)
def original_contiguous_protocol_reader(monkeypatch):
    """These original v1 regressions retain their frozen calendar semantics."""
    load=program.policy
    def legacy(config):
        p=load(config)
        return p.model_copy(update={'version':'historical_oos_program_v1','qualification_requires_continuous_days':True}) if p else None
    monkeypatch.setattr(program,'policy',legacy)
from peritus.operations.integrity import auditor_hash
from peritus.research.policy import load_policy
from test_research_controls import health,approve
from test_history_exception import report as sample_report

NOW=datetime.now(timezone.utc)
END=NOW.replace(hour=0,minute=0,second=0,microsecond=0)


def dates(begin,end):
    return [(begin+timedelta(days=n)).date().isoformat() for n in range((end-begin).days)]


def test_historical_split_uses_only_quality_and_previous_exposure():
    days=dates(END-timedelta(days=28),END)
    selection=program.select(days,[],now=NOW)
    assert selection['validation_ends_at']==END
    assert selection['development_ends_at']==END-timedelta(days=7)
    exposed=[(END-timedelta(days=28),END-timedelta(days=3))]
    selection=program.select(days,exposed,now=NOW)
    assert selection['validation_begins_at']==END-timedelta(days=3)
    assert selection['validation_ends_at']==END+timedelta(days=4)


def test_bad_day_does_not_disappear_from_a_formal_continuous_oos_window():
    days=dates(END-timedelta(days=28),END)
    days.remove((END-timedelta(days=2)).date().isoformat())
    selection=program.select(days,[(END-timedelta(days=28),END-timedelta(days=5))],now=NOW)
    assert selection['validation_begins_at']==END-timedelta(days=1)
    assert selection['validation_ends_at']==END+timedelta(days=6)


def full_health(dsn):
    source=graph_spec.identity(Path.cwd());auditor=auditor_hash(Path.cwd());data=health(dsn,auditor)
    template=sample_report()['days'][0]
    data.update(as_of=NOW.isoformat(),limitations=[],accepted_dates=[],days=[dict(template,date=day)
        for day in dates(END-timedelta(days=28),END)])
    with psycopg.connect(dsn) as c:
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
    approve(dsn,source,auditor)
    return source,auditor,data


@pytest.mark.asyncio
async def test_program_seals_before_reads_and_retains_every_trial_after_ten(settings):
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            p=await program.ensure(c,settings,source,auditor)
            assert p and p['validation_ends_at']==END
        async with pool.connection() as c:
            assert (await program.ensure(c,settings,source,auditor))['id']==p['id']
            assert not (await (await c.execute('SELECT research_round_scope_clear(%s,%s) AS clear',
                (p['validation_begins_at'],p['validation_ends_at']))).fetchone())['clear']
            from peritus.research.finalists import disclose
            with pytest.raises(psycopg.errors.RaiseException,match='withheld|Withheld'):
                async with c.transaction():await disclose(c,p['validation_begins_at'],p['validation_ends_at'])
            projected=await program.project(c,Path('config'),data)
            assert projected['program_id']==str(p['id'])
            await c.execute("UPDATE service_status SET details=%s,updated_at=clock_timestamp() WHERE name='collection_integrity'",(Jsonb(projected),))
            assert (await (await c.execute('SELECT research_enable_blockers(%s,%s) AS v',(source,auditor))).fetchone())['v']==[]
            idea=await registry.register_idea(c,registry.load_idea(Path('config')))
            b=await registry.create_batch(c,idea,p['development_begins_at'].date(),load_policy(),program_id=p['id'])
            from test_sol_policy import spec
            for n in range(12):
                s=spec().model_copy(update={'lookback_minutes':30+n})
                v=await registry.register_variant(c,idea,s.model_dump(),s.digest)
                await c.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(b['id'],v))
            status=(await (await c.execute('SELECT research_round_status() AS v')).fetchone())['v']
            assert status['used']==status['lifetime_counted_configurations']==12
            assert status['maximum_trials'] is None and status['planning_configurations_per_experiment']==10
            assert status['remaining']==10 and status['allowance_kind']=='existing_spend_and_compute_limits'
            assert (await (await c.execute('SELECT count(*) AS n FROM llm_request')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_exposed_history_cannot_be_relabelled_as_oos(settings):
    source,auditor,data=full_health(settings.database_dsn)
    from peritus.research.finalists import disclose
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            await disclose(c,END-timedelta(days=28),END)
        async with pool.connection() as c:
            p=await program.ensure(c,settings,source,auditor)
            assert p['validation_begins_at']==END and p['validation_ends_at']==END+timedelta(days=7)
            assert p['created_at']>=END


@pytest.mark.asyncio
@pytest.mark.parametrize('aligned_quality',[False,True])
async def test_historical_commitment_freezes_after_market_time_but_after_original_seal(settings,monkeypatch,aligned_quality):
    from peritus.research import finalists,qualification
    from peritus.research.evaluate import load_commitment
    from test_batch_selection import synthetic_study,synthetic_loader,config
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    if aligned_quality:
        import test_batch_selection
        from peritus.research.historical_quality import attach
        original_data=test_batch_selection.data_evidence
        def labeled_quality(assigned):
            # Deliberately synthetic financial fixture; exercise the real SQL
            # handoff with native flag false and a checked new-quality receipt.
            a=original_data(assigned)
            a.update(native_sol_seven_day_gate=False,quality_counts={},observations=20160,
                period_start=assigned[0]['begins_at'].isoformat(),
                period_end=(assigned[-1]['ends_at']-timedelta(minutes=1)).isoformat())
            m=dict(acceptance=a,admission_policies=['fixture'],coverage_gaps=[dict(source='pumpportal',pool=None,
                started_at=(assigned[0]['begins_at']+timedelta(hours=1)).isoformat(),
                ended_at=(assigned[0]['begins_at']+timedelta(hours=1,seconds=864)).isoformat())])
            attach(m,'development',[{k:v.isoformat() for k,v in w.items()} for w in assigned])
            assert a['historical_quality']['passed'] and a['native_sol_seven_day_gate'] is False
            return a
        monkeypatch.setattr(test_batch_selection,'data_evidence',labeled_quality)
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:p=await program.ensure(c,settings,source,auditor)
        async with pool.connection() as c:
            projected=await program.project(c,Path('config'),data)
            await c.execute("UPDATE service_status SET details=%s,updated_at=clock_timestamp() WHERE name='collection_integrity'",(Jsonb(projected),))
            batch,variant,run=await synthetic_study(c,settings,config(),start=p['development_begins_at'].date(),program_id=p['id'])
        selected=await finalists.manage(settings,'commit-validation',batch,variant,run)
        async with pool.connection() as c:
            row,spec=await load_commitment(c,uuid.UUID(selected['id']),'validation')
            assert row['begins_at']<row['committed_at']
            assert spec.version=='chronological_execution_v3' and spec.validation_program_id==p['id']
            assert spec.validation_sealed_at==p['created_at']<row['committed_at']
            assert spec.begins_at==p['validation_begins_at'] and spec.ends_at==p['validation_ends_at']
            assert (await (await c.execute('SELECT count(*) AS n FROM research_batch_selection')).fetchone())['n']==1
            with pytest.raises((ValueError,psycopg.errors.RaiseException),match='passing|requires|Direct shadow'):
                async with c.transaction():await finalists.commit(c,settings.data_dir,batch,variant,run,stage='holdout')


def test_historical_spec_rejects_missing_or_late_seal_and_preserves_old_spec_bytes():
    from peritus.research.evaluation_spec import EvaluationSpec
    from test_prospective_calendar import native_spec
    common=dict(stage='validation',batch_id=uuid.uuid4(),commitment_id=uuid.uuid4(),source_run_id=uuid.uuid4(),
        batch_start=(END-timedelta(days=21)).date(),source_hash='a'*64,source_spec=native_spec())
    legacy=EvaluationSpec(**common)
    assert 'validation_program_id' not in legacy.model_dump(mode='json')
    fields=dict(common,version='chronological_execution_v3',validation_begins_at=END-timedelta(days=7),
        validation_frozen_at=NOW,validation_sealed_at=NOW-timedelta(seconds=1),validation_program_id=uuid.uuid4())
    assert EvaluationSpec(**fields).begins_at==END-timedelta(days=7)
    for change in ({'validation_sealed_at':None},{'validation_program_id':None},{'validation_sealed_at':NOW+timedelta(seconds=1)}):
        with pytest.raises(ValueError,match='protected program'):
            EvaluationSpec(**(fields|change))


@pytest.mark.asyncio
async def test_automatic_historical_worker_freezes_evaluates_once_and_restore_checks_originals(settings,client,monkeypatch,tmp_path):
    """Synthetic development only; real private worker must reject sparse OOS."""
    import importlib
    from test_auth import login
    from test_research_controls import form
    from test_batch_selection import synthetic_study,synthetic_loader,config
    from test_private_evaluation import local_settings,add_native
    from peritus.research import qualification,program_runtime
    coordinator=importlib.import_module('peritus.research.evaluate')
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    monkeypatch.setattr(coordinator,'check_boundary',lambda _: {'state':'passed'})
    settings=local_settings(settings)
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:p=await program.ensure(c,settings,source,auditor)
        async with pool.connection() as c:
            projected=await program.project(c,Path('config'),data)
            await c.execute("UPDATE service_status SET details=%s,updated_at=clock_timestamp() WHERE name='collection_integrity'",(Jsonb(projected),))
            b,v,r=await synthetic_study(c,settings,config(),start=p['development_begins_at'].date(),program_id=p['id'])
    login(client)
    response=client.post('/research-control',data=form(client),follow_redirects=False)
    assert response.status_code==303
    frozen=await program_runtime.advance(settings)
    assert frozen['state']=='historical_candidate_frozen'
    await add_native(settings,{'begins_at':p['validation_begins_at']+timedelta(minutes=1)})
    result=await program_runtime.advance(settings)
    assert result['outcome']=='insufficient_evidence'
    original=uuid.UUID(frozen['id'])
    def forbidden(*args,**kwargs):raise AssertionError('Published historical OOS cannot recatalog or recompute')
    monkeypatch.setattr(coordinator,'assigned_catalog',forbidden);monkeypatch.setattr(coordinator,'compute',forbidden)
    assert (await coordinator.evaluate(settings,original,'validation',scheduled=True))['deduplicated']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            check=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
            await c.execute(check)
            assert (await (await c.execute('SELECT count(*) AS n FROM evaluation_attempt')).fetchone())['n']==1
            with pytest.raises(psycopg.errors.RaiseException,match='Historical OOS|candidate|requires|terminal'):
                async with c.transaction():await c.execute("INSERT INTO research_program_end(program_id,reason) VALUES(%s,'shadow_handoff')",(p['id'],))
    retired=await program_runtime.advance(settings)
    assert retired['state']=='program_retired' and retired['reason']=='validation_not_passed'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            assert await program.active(c) is None
            assert (await (await c.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==5
            assert (await (await c.execute('SELECT count(*) AS n FROM llm_request')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_late_audit_wait_is_distinct_from_permanent_outage_and_retirement_is_guarded(settings):
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:p=await program.ensure(c,settings,source,auditor)
        async with pool.connection() as c:
            data['days'][-1]['archive_verified']=False
            await c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
            current=(await (await c.execute('SELECT research_program_status() AS v')).fetchone())['v']
            assert current['state']=='validation_audit_pending' and current['validation_days_ready']==6
            with pytest.raises(psycopg.errors.RaiseException,match='enablement|terminal'):
                async with c.transaction():await c.execute("INSERT INTO research_program_end(program_id,reason) VALUES(%s,'validation_data_ineligible')",(p['id'],))
            await c.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('pumpportal',%s,%s,'labeled fixture: unrecoverable discovery loss')",
                (END-timedelta(hours=3),END-timedelta(hours=2)))
            current=(await (await c.execute('SELECT research_program_status() AS v')).fetchone())['v']
            assert current['state']=='validation_data_ineligible'


def test_program_selection_handles_large_full_population_without_hidden_ten_limit():
    from peritus.research import batch_selection as bs
    from test_batch_selection import config,record,report,trial
    specs=[config(horizon_minutes=10+n) for n in range(12)]
    candidates=[record(str(n),s,report(s)) for n,s in enumerate(specs)]
    selected=bs.decide([trial(str(n),s) for n,s in enumerate(specs)],candidates,load_policy(),maximum_trials=1000)
    assert selected['outcome']=='selected' and len(selected['considered'])==12


def test_discovery_orchestration_does_not_reinterpret_frozen_native_data(tmp_path):
    import shutil
    from peritus.research.evaluate import audit_compatible
    root=Path.cwd();frozen=tmp_path/'source'
    shutil.copytree(root/'src',frozen/'src',ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(root/'config',frozen/'config')
    (frozen/'src/peritus/data/collector.py').write_text('changed supervisor only')
    (frozen/'src/peritus/data/discovery_connection.py').write_text('changed safe diagnostics only')
    for name in ('receipts.py','reconciliation.py','verification.py'):
        (frozen/'src/peritus/data'/name).write_text('changed capture projection only')
    audit_compatible(root,frozen)
    (frozen/'src/peritus/data/solana.py').write_text('changed native interpretation')
    with pytest.raises(ValueError,match='audit|auditor|source|decoder'):audit_compatible(root,frozen)


@pytest.mark.asyncio
@pytest.mark.parametrize('committed',[False,True])
async def test_closed_bad_oos_day_is_reported_and_retired_before_whole_window_ends(settings,client,monkeypatch,committed):
    from peritus.research import finalists,program_runtime
    from test_auth import login
    from test_research_controls import form
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            await finalists.disclose(c,END-timedelta(days=28),END-timedelta(days=2))
        async with pool.connection() as c:p=await program.ensure(c,settings,source,auditor)
        assert p['validation_begins_at']==END-timedelta(days=2) and p['validation_ends_at']>NOW
        async with pool.connection() as c:
            projected=await program.project(c,Path('config'),data)
            await c.execute("UPDATE service_status SET details=%s,updated_at=clock_timestamp() WHERE name='collection_integrity'",(Jsonb(projected),))
            assert (await (await c.execute('SELECT research_program_status() AS v')).fetchone())['v']['state']=='validation_data_collecting'
            # An open gap/current day and a delayed archive are not proof of a
            # failed closed day. Only the original closed-day loss guard is.
            await c.execute("INSERT INTO coverage_gap(source,started_at,reason) VALUES('pumpportal',%s,'labeled current-day fixture')",(END,))
            assert not (await (await c.execute('SELECT research_program_window_failed(%s) AS v',(p['id'],))).fetchone())['v']
        if committed:
            from peritus.research import qualification
            from test_batch_selection import synthetic_study,synthetic_loader,config
            monkeypatch.setattr(qualification,'original_run',synthetic_loader)
            async with pool.connection() as c:
                batch,variant,run=await synthetic_study(c,settings,config(),start=p['development_begins_at'].date(),program_id=p['id'])
            await finalists.manage(settings,'commit-validation',batch,variant,run)
        async with pool.connection() as c:
            await c.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('pumpportal',%s,%s,'labeled closed-day excessive outage fixture')",(END-timedelta(hours=3),END-timedelta(hours=2)))
            current=(await (await c.execute('SELECT research_program_status() AS v')).fetchone())['v']
            assert current['state']=='validation_data_ineligible'
        login(client);assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
        retired=await program_runtime.advance(settings)
        assert retired['state']=='program_retired' and retired['reason']=='validation_data_ineligible'
        async with pool.connection() as c:
            assert await program.active(c) is None
            assert (await (await c.execute('SELECT count(*) AS n FROM research_program_end')).fetchone())['n']==1
            successor=await program.ensure(c,settings,source,auditor)
            assert successor and successor['id']!=p['id']
            assert successor['validation_begins_at']==p['validation_ends_at']
            assert successor['development_ends_at']-successor['development_begins_at']==timedelta(days=14)
            assert successor['development_ends_at']<=successor['validation_begins_at']
            assert (await (await c.execute('SELECT count(*) AS n FROM research_program')).fetchone())['n']==2
            if committed:
                assert (await (await c.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='abandoned_validation'")).fetchone())['n']==1
                assert (await (await c.execute('SELECT count(*) AS n FROM evaluation_run')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_passing_historical_validation_reuses_unchanged_development_candidate_for_live_shadow(settings,client,monkeypatch):
    """Passing metrics are labeled fixtures; arm uses real original SQL guards."""
    from test_auth import login
    from test_research_controls import form
    from test_batch_selection import synthetic_study,synthetic_loader,config
    from test_prospective_calendar import released_validation
    from peritus.research import qualification,program_runtime,finalists
    from peritus.research.evaluate import load_commitment
    from peritus.execution import shadow_forward
    from solders.pubkey import Pubkey
    monkeypatch.setattr(qualification,'original_run',synthetic_loader)
    settings=settings.model_copy(update={'trading_wallet_address':str(Pubkey.new_unique())})
    source,auditor,data=full_health(settings.database_dsn)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:p=await program.ensure(c,settings,source,auditor)
        async with pool.connection() as c:
            projected=await program.project(c,Path('config'),data)
            await c.execute("UPDATE service_status SET details=%s,updated_at=clock_timestamp() WHERE name='collection_integrity'",(Jsonb(projected),))
            b,v,r=await synthetic_study(c,settings,config(),start=p['development_begins_at'].date(),program_id=p['id'])
        frozen=await finalists.manage(settings,'commit-validation',b,v,r)
        async with pool.connection() as c:
            _,spec=await load_commitment(c,uuid.UUID(frozen['id']),'validation')
        await released_validation(pool,{'commitment_id':uuid.UUID(frozen['id']),'batch_id':b,'variant_id':v,'spec':spec.bindings()['candidate']})
        login(client);assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
        armed=await program_runtime.shadow(settings)
        assert armed['state']=='armed'
        async with pool.connection() as c:
            f=await (await c.execute('SELECT * FROM finalist_commitment WHERE batch_id=%s',(b,))).fetchone()
            assert f['source_run_id']==r and f['variant_id']==v
            assert f['begins_at']>f['committed_at'] and f['ends_at']-f['begins_at']==timedelta(days=3)
            assert (await (await c.execute('SELECT count(*) AS n FROM research_run')).fetchone())['n']==1
            assert (await (await c.execute('SELECT count(*) AS n FROM research_batch_selection')).fetchone())['n']==1
            assert (await (await c.execute("SELECT count(*) AS n FROM research_run_job WHERE period='calibration'")).fetchone())['n']==0
            assert (await (await c.execute('SELECT count(*) AS n FROM jupiter_request')).fetchone())['n']==0
            assert (await (await c.execute('SELECT authorized_capital=0 AND execution_mode=\'disabled\' AS safe FROM control')).fetchone())['safe']
        again=await shadow_forward.arm(pool,settings,f['id'])
        assert again['deduplicated'] and again['id']==armed['book_id']


@pytest.mark.asyncio
async def test_exhausted_legacy_round_and_new_program_share_dates_without_reset_or_id_collision(settings):
    source,auditor,data=full_health(settings.database_dsn)
    chosen=program.select(dates(END-timedelta(days=28),END),[],now=NOW)
    from test_sol_policy import spec
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            idea=await registry.register_idea(c,registry.load_idea(Path('config')))
            old=await registry.create_batch(c,idea,chosen['development_begins_at'].date(),load_policy())
            identities=[]
            for n in range(10):
                s=spec().model_copy(update={'lookback_minutes':30+n})
                v=await registry.register_variant(c,idea,s.model_dump(),s.digest);identities.append(v)
                await c.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(old['id'],v))
            before=await (await c.execute('SELECT * FROM research_round_trial ORDER BY variant_id')).fetchall()
        async with pool.connection() as c:p=await program.ensure(c,settings,source,auditor)
        async with pool.connection() as c:
            await c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(await program.project(c,Path('config'),data)),))
            new=await registry.create_batch(c,idea,p['development_begins_at'].date(),load_policy(),program_id=p['id'])
            assert new['id']!=old['id'] and new['starts_at']==old['starts_at']
            for n in range(12):
                s=spec().model_copy(update={'lookback_minutes':30+n})
                v=await registry.register_variant(c,idea,s.model_dump(),s.digest)
                await c.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(new['id'],v))
            assert before==await (await c.execute('SELECT * FROM research_round_trial WHERE batch_id=%s ORDER BY variant_id',(old['id'],))).fetchall()
            current=(await (await c.execute('SELECT research_round_status() AS v')).fetchone())['v']
            assert current['used']==12 and current['lifetime_counted_configurations']==22
            assert (await (await c.execute('SELECT count(*) AS n FROM research_round')).fetchone())['n']==2
            check=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
            await c.execute(check)
