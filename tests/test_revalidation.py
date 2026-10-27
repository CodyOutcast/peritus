"""Labeled fixed-rule mechanics. Synthetic release fixtures grant no authority."""
import copy
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import gzip
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.engine import evaluation
from peritus.engine.money import account_scope
from peritus.research import jobs,qualification,releases,revalidation as rv
from peritus.research.policy import load_policy
from peritus.research.revalidation_spec import RevalidationSpec
from peritus.research.spec import StudySpec
from peritus.research.files import canonical,write_json,checksum
from test_capture_boundary import ROLE,install_grants
from test_private_evaluation import add_native
from test_qualification import published,fixture_loader,summary as numeric_summary
from test_sol_policy import spec as native_spec
from test_research_jobs import job_settings


def restore_sql():
    source=Path('deploy/restore-check.sh').read_text()
    return 'DO $$ BEGIN\n'+source.split('-- fixed_library_revalidation_restore_v1_begin')[1].split('-- fixed_library_revalidation_restore_v1_end')[0]+'END $$;'


def specification(**changes):
    source=StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text())
    return RevalidationSpec(release_id=uuid.UUID(int=1),release_hash='a'*64,source_hash='b'*64,
        strategy_config_hash=source.digest,period_end=datetime(2026,10,20,tzinfo=timezone.utc),policy=load_policy(),source_spec=source,**changes)


def book(spec,pnl='1',recent='0.3'):
    value=numeric_summary(120,7);initial=Decimal(10);total=Decimal(pnl);short=Decimal(recent)
    changes=[(total-short)/4]*4+[short/3]*3;nav=initial;daily=[]
    for i,change in enumerate(changes):
        nav+=change;daily.append({'utc_date':(spec.begins_at+timedelta(days=i)).date().isoformat(),
            'closing_nav_account':str(nav),'change_account':str(change)})
    value.update(initial_cash_account=str(initial),ending_liquidation_nav_account=str(nav),
        modeled_net_pnl_account=str(nav-initial),daily=daily)
    return value


def report(spec):
    from peritus.engine.study import CASE_NAMES
    base=book(spec);stress=book(spec,pnl='0.5',recent='0.3')
    return {'kind':'fixed_revalidation','spec':spec.model_dump(mode='json'),'config_hash':spec.strategy_config_hash,
        'source_hash':spec.source_hash,'dataset_hash':'c'*64,'comparison_dataset_hash':'f'*64,'qualification_eligible':False,'trading_authorized':False,
        'summary':{'insufficient_reasons':[],'numeric_gate':{'outcome':'passed','numeric_pass':True,'insufficient_reasons':[],'failed_reasons':[]},
            'cases':{k:{'books':{'candidate':{'summary':copy.deepcopy(base if k=='baseline' else stress)}}} for k in CASE_NAMES}}}


def assessment(value,spec):return rv.assess(value,spec,job_id=uuid.UUID(int=2),report_hash=rv.digest(value))


def test_fixed_rules_and_settled_full_utc_days_do_not_create_a_new_search():
    spec=specification();assert spec.ends_at-spec.begins_at==timedelta(days=7)
    assert spec.begins_at-spec.warmup_start==timedelta(minutes=245)
    assert len(spec.bindings())==3 and spec.bindings()['candidate'].digest==spec.strategy_config_hash
    assert rv.latest_end(datetime(2026,10,24,0,1,tzinfo=timezone.utc)).day==23
    assert rv.latest_end(datetime(2026,10,24,0,2,tzinfo=timezone.utc)).day==24
    for change in ({'strategy_config_hash':'d'*64},{'period_end':spec.ends_at+timedelta(seconds=1)}):
        with pytest.raises(ValueError):RevalidationSpec.model_validate(spec.model_dump()|change)
    selected=spec.bindings()
    assert spec.model_dump(mode='json')['source_spec']==spec.source_spec.model_dump()
    assert selected['simple_momentum'].digest!=selected['candidate'].digest


def test_daily_three_day_subset_and_stressed_returns_use_one_original_book():
    spec=specification();value=report(spec);result=assessment(value,spec)
    assert result['eligible'] and result['outcome']=='eligible' and not result['trading_authorized']
    assert Decimal(result['numbers']['net_return_7d'])==Decimal('0.1')
    assert Decimal(result['numbers']['net_return_3d'])==Decimal('0.03')
    assert Decimal(result['numbers']['stress_net_return_7d'])==Decimal('0.05')
    assert result['comparison']['stress_case']=='minimum_mandatory_stress_cases_v1'
    second=copy.deepcopy(value);second['dataset_hash']='d'*64
    assert assessment(second,spec)['comparison_hash']==result['comparison_hash']
    # No reset at the recent boundary: negative recent changes remove eligibility
    # even when the full seven days remain profitable.
    value['summary']['cases']['baseline']['books']['candidate']['summary']=book(spec,recent='-0.3')
    result=assessment(value,spec)
    assert not result['eligible'] and 'nonpositive_recent_three_day_net_return' in result['failed_reasons']


def test_released_stricter_drawdown_limit_is_not_relaxed_to_the_global_limit():
    spec=specification();source=spec.source_spec.model_copy(update={'maximum_drawdown_bps':1000})
    strict=RevalidationSpec.model_validate(spec.model_dump()|{'source_spec':source,'strategy_config_hash':source.digest})
    value=report(strict)
    value['summary']['cases']['baseline']['books']['candidate']['summary']['maximum_drawdown_fraction']={'loss_units':'1','peak_units':'10'}
    result=assessment(value,strict)
    assert not result['eligible'] and 'released_drawdown_limit_breached' in result['failed_reasons']


@pytest.mark.parametrize('fault',['missing_day','changed_change','stress_loss','inventory','missing_gate','source','hash','missing_case'])
def test_missing_failed_or_changed_originals_never_become_daily_eligibility(fault):
    spec=specification();value=report(spec);base=value['summary']['cases']['baseline']['books']['candidate']['summary']
    if fault=='missing_day':base['daily'].pop()
    elif fault=='changed_change':base['daily'][-1]['change_account']='9'
    elif fault=='stress_loss':value['summary']['cases']['double_friction']['books']['candidate']['summary']=book(spec,pnl='-0.5')
    elif fault=='inventory':base['positions']=[{'mint':'held'}]
    elif fault=='missing_case':value['summary']['cases'].pop('delay_30s')
    elif fault=='missing_gate':value['summary']['numeric_gate']=None
    elif fault=='source':value['source_hash']='e'*64
    if fault in ('source','hash'):
        with pytest.raises(ValueError):rv.assess(value,spec,job_id=uuid.uuid4(),report_hash='0'*64 if fault=='hash' else rv.digest(value))
    else:assert not assessment(value,spec)['eligible']


async def release_fixture(settings,monkeypatch):
    """Owner-only hypothetical positive, bypassing only insertion in peritus_test.

    Current complete execution acceptance is unfinished. This exercises the real
    revalidation queue/result/retry/archive pipeline against a labeled synthetic
    release; it is not the missing positive financial qualification producer.
    """
    settings,book_id=await published(settings,monkeypatch)
    from peritus.operations import boundary
    monkeypatch.setattr(boundary,'check',lambda _: {'state':'passed'})
    monkeypatch.setattr(qualification,'collect',fixture_loader)
    original=qualification.verdict
    def hypothetical(value):
        result=original(value);result.update(outcome='qualified_for_proposal',qualification_eligible=True)
        return result
    monkeypatch.setattr(qualification,'verdict',hypothetical)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute("UPDATE research_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
        conn.execute('ALTER TABLE strategy_qualification DISABLE TRIGGER strategy_qualification_guard')
        conn.execute('ALTER TABLE strategy_qualification DISABLE TRIGGER qualification_batch_selection')
    await qualification.qualify(settings,book_id)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        conn.execute('ALTER TABLE strategy_qualification ENABLE TRIGGER strategy_qualification_guard')
        conn.execute('ALTER TABLE strategy_qualification ENABLE TRIGGER qualification_batch_selection')
        q=conn.execute('SELECT * FROM strategy_qualification').fetchone()
        config=conn.execute('SELECT config FROM strategy_variant WHERE id=%s',(q['variant_id'],)).fetchone()['config']
        policy=conn.execute('SELECT policy FROM research_batch WHERE id=%s',(q['batch_id'],)).fetchone()['policy']
        artifact=conn.execute("SELECT a.* FROM finalist_commitment f JOIN research_artifact a ON a.run_id=f.source_run_id WHERE f.id=%s AND a.name='source.tar.gz'",(q['finalist_id'],)).fetchone()
        manifest=releases.manifest(q,config,policy,artifact)
        conn.execute('''INSERT INTO strategy_release(id,book_id,variant_id,source_hash,config_hash,qualification_hash,manifest,manifest_hash)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(manifest['id'],book_id,q['variant_id'],q['source_hash'],q['config_hash'],q['report_hash'],Jsonb(manifest),rv.digest(manifest)))
    monkeypatch.setattr(jobs,'check_boundary',lambda _: {'state':'passed'})
    return settings,uuid.UUID(manifest['id'])


@pytest.mark.asyncio
async def test_real_fixed_job_native_input_worker_original_publication_and_duplicate_reuse(settings,monkeypatch,tmp_path):
    settings,release_id=await release_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            job_id=await rv.enqueue(conn,settings,release_id)
            assert await rv.enqueue(conn,settings,release_id)==job_id
            job=await jobs.load_job(conn,job_id);spec=jobs.job_spec(job)
            before=(await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']
        await add_native(settings,{'begins_at':spec.begins_at+timedelta(minutes=1)})
    first=await jobs.work(settings,job_id)
    assert first['state']=='completed' and first['outcome']=='insufficient_evidence'
    def forbidden(*args,**kwargs):raise AssertionError('Original completed job cannot replay or refresh its input')
    monkeypatch.setattr(jobs,'audit_input',forbidden);monkeypatch.setattr(jobs.run,'compute',forbidden)
    monkeypatch.setattr(rv,'assess',forbidden)
    assert await jobs.work(settings,job_id)==first
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM strategy_revalidation').fetchone()
        assert not original['assessment']['eligible'] and not original['assessment']['activation']
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==before
        assert conn.execute('SELECT count(*) AS n FROM research_job_archive WHERE job_id=%s',(job_id,)).fetchone()['n']==9
        rows=conn.execute('SELECT count(*) AS n FROM research_publication_summary').fetchone()['n']
        assert rows>0
        conn.execute(restore_sql())
        gate=conn.execute('SELECT fixed_strategy_entry_status(%s) AS v',(release_id,)).fetchone()['v']
        assert not gate['eligible'] and not gate['activation']
        for statement in ('DELETE FROM strategy_revalidation','TRUNCATE strategy_revalidation CASCADE',"UPDATE strategy_revalidation SET assessment='{}'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            current=await rv.library_status(conn,load_policy(),datetime.now(timezone.utc))
            assert len(current)==1 and not current[0]['eligible']
    dump=tmp_path/'revalidation.dump'
    subprocess.run(['pg_dump','-Fc','--dbname',settings.database_dsn,'--file',str(dump)],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--no-owner','--exit-on-error','--dbname',settings.database_dsn,str(dump)],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(restore_sql())
        assert conn.execute('SELECT * FROM strategy_revalidation').fetchone()==original
        with pytest.raises(psycopg.errors.RaiseException,match='guards or original'):
            with conn.transaction():
                conn.execute('ALTER TABLE research_run_job DISABLE TRIGGER fixed_revalidation_job_guard')
                conn.execute(restore_sql())
    assert await jobs.work(settings,job_id)==first


@pytest.mark.asyncio
async def test_interrupted_complete_fixed_output_recovers_before_another_attempt(settings,monkeypatch):
    settings,release_id=await release_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity=await rv.enqueue(conn,settings,release_id)
            job=await jobs.load_job(conn,identity);spec=jobs.job_spec(job)
        await add_native(settings,{'begins_at':spec.begins_at+timedelta(minutes=1)})
    original=jobs.seal
    async def interrupted(*a,**k):raise RuntimeError('labeled lost reply after complete original output')
    monkeypatch.setattr(jobs,'seal',interrupted)
    with pytest.raises(RuntimeError,match='lost reply'):await jobs.work(settings,identity)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT state,attempt FROM research_run_job WHERE id=%s',(identity,)).fetchone()==('running',1)
    monkeypatch.setattr(jobs,'seal',original)
    def forbidden(*a,**k):raise AssertionError('Complete original output cannot be computed again')
    monkeypatch.setattr(jobs.run,'compute',forbidden)
    assert (await jobs.work(settings,identity))['state']=='completed'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT attempt FROM research_run_job WHERE id=%s',(identity,)).fetchone()==(1,)


@pytest.mark.asyncio
async def test_changed_fixed_policy_dates_source_or_configuration_cannot_be_queued(settings,monkeypatch):
    settings,release_id=await release_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity=await rv.enqueue(conn,settings,release_id)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        job=conn.execute('SELECT * FROM research_run_job WHERE id=%s',(identity,)).fetchone()
        for clause in ("ends_at=ends_at+interval '1 day'", "source_hash=repeat('d',64)",
            "revalidation_spec=jsonb_set(revalidation_spec,'{source_spec,lookback_minutes}','30')",
            "revalidation_spec=jsonb_set(revalidation_spec,'{policy,maximum_drawdown}','0.9')"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('UPDATE research_run_job SET '+clause+' WHERE id=%s',(identity,))
        assert conn.execute('SELECT * FROM research_run_job WHERE id=%s',(identity,)).fetchone()==job


def test_weekly_review_ranks_the_entire_library_and_requires_trusted_handover_costs():
    from peritus.research.selection import choose
    spec=specification();value=assessment(report(spec),spec);now=spec.ends_at+timedelta(hours=4)
    library=[];costs={}
    for index in range(140):
        item=copy.deepcopy(value);item['numbers']['trade_statistics']['sqn']=Decimal(3)+Decimal(index)/100
        identity=str(uuid.UUID(int=index+1));costs[identity]='0.001'
        library.append({'release_id':identity,'eligible':True,'assessment':item,'checked_at':now,'ends_at':spec.ends_at})
    candidates,missing=rv.selection_candidates(library,load_policy(),switching_costs=costs)
    assert len(candidates)==140 and not missing
    assert choose(candidates,None,now,load_policy())['candidate']==library[-1]['release_id']
    candidates,missing=rv.selection_candidates(library,load_policy(),switching_costs={})
    assert not candidates and len(missing)==140
    # Exactly the approved SQN hurdle keeps the incumbent; no binary-float
    # approximation may turn 25% equality into a replacement proposal.
    from dataclasses import replace
    a=replace(rv.selection_candidates(library[:1],load_policy(),switching_costs=costs)[0][0],sqn_7d=Decimal('3'))
    b=replace(a,variant_id='challenger',sqn_7d=Decimal('3.75'),stress_net_return_7d=Decimal('.2'),net_return_3d=Decimal('.1'))
    assert choose([a,b],a.variant_id,now,load_policy())['action']=='keep'
    b=replace(b,sqn_7d=Decimal('3.750000000000001'))
    assert choose([a,b],a.variant_id,now,load_policy())['action']=='propose_switch'


def test_comparison_keeps_aggregate_budget_while_distinguishing_real_costs_and_all_stress_losses():
    spec=specification();value=report(spec);original=assessment(value,spec)
    source=spec.source_spec.model_copy(update={'top_n':5})
    other=RevalidationSpec.model_validate(spec.model_dump()|{'source_spec':source,'strategy_config_hash':source.digest})
    assert assessment(report(other),other)['comparison_hash']==original['comparison_hash']
    source=spec.source_spec.model_copy(update={'network_fee_lamports':100000})
    changed=RevalidationSpec.model_validate(spec.model_dump()|{'source_spec':source,'strategy_config_hash':source.digest})
    assert assessment(report(changed),changed)['comparison_hash']!=original['comparison_hash']
    value['summary']['cases']['delay_30s']['books']['candidate']['summary']=book(spec,pnl='-0.1')
    result=assessment(value,spec)
    assert not result['eligible'] and Decimal(result['numbers']['stress_net_return_7d'])==Decimal('-.01')
    # Deliberate counterfactual stranded holdings remain at the report's zero
    # recovery; they are not misclassified as actual baseline inventory.
    value=report(spec);value['summary']['cases']['unsellable_inventory']['books']['candidate']['summary']['positions']=[{'mint':'stranded'}]
    assert assessment(value,spec)['eligible']


@pytest.mark.asyncio
async def test_late_monday_publication_waits_for_retryable_jobs_and_records_once(settings,monkeypatch):
    monday=datetime(2026,10,26,5,tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return monday
    monkeypatch.setattr(rv,'datetime',Clock)
    state={'job_terminal':False,'job_state':'technical_failure'}
    async def review(*args,**kwargs):return {'weekly_review':True,'library':[state.copy()],'decision':{'action':'cash','activation':False},'trading_authorized':False}
    monkeypatch.setattr(rv,'review',review)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await rv.publication_review(conn,settings)
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_review')).fetchone())['n']==0
            state.update(job_terminal=True,job_state='completed')
            await rv.publication_review(conn,settings)
            await rv.publication_review(conn,settings)
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_review')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_manual_research_maintenance_has_no_fixed_empty_candidate_shortcut(settings,monkeypatch):
    from peritus.operations import maintenance
    policy=copy.deepcopy(settings.policy);policy['operations']['profile']='manual_research'
    settings=settings.model_copy(update={'policy':policy})
    called=[]
    async def review(conn,settings,now,policy,**kwargs):
        called.append('whole_library')
        return {'eligible':2,'library_size':2,'library':[],'weekly_review':False,'decision':{'action':'cash','activation':False},'trading_authorized':False}
    monkeypatch.setattr(rv,'review',review)
    result=await maintenance.maintain(settings)
    assert called==['whole_library'] and result['eligible']==2 and result['research_paused']


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_collector','peritus_check','peritus_model'])
def test_only_evaluator_can_write_private_fixed_rule_assessments(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity)
        conn.execute(f'SET LOCAL ROLE {ROLE}')
        for sql in ('SELECT * FROM strategy_revalidation','INSERT INTO strategy_revalidation DEFAULT VALUES'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)
        conn.rollback()
