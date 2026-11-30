"""Bounded deterministic composition; synthetic data, no providers or alpha claims."""
import copy
from datetime import timedelta
import json
from pathlib import Path
import subprocess
import uuid

import numpy as np
import pytest
from pydantic import ValidationError

from peritus.db import make_pool
from peritus.engine.screen import form_decision,index_round,rank_values
from peritus.research import registry,tools,jobs
from peritus.research.discovery import signal_definition,blend_inputs
from peritus.research.files import canonical,write_json
from peritus.research.spec import ReplaySpec,ScreenSpec
from peritus.research.tool_contracts import ExperimentParameters,ToolDecision
from test_research import START,SPEC
from test_research_primitives import paths,decision
from test_research_jobs import job_settings,queued,distinct_job,rows as job_rows

COMPONENTS=[{'feature':'range_position','weight':1},{'feature':'physical_depth_growth','weight':2}]


def screen(components=COMPONENTS):
    return ScreenSpec.model_validate(SPEC|{'feature':'rank_blend','components':components,
        'lookback_minutes':15,'warmup_minutes':30})


def formation(rows=None,components=COMPONENTS):
    return form_decision([index_round(row) for row in (rows or paths())],START+timedelta(minutes=35,seconds=10),screen(components))


def test_rank_blend_matches_exact_weighted_causal_ranks_on_the_common_cohort():
    rows=paths();value=formation(rows)
    assert value['status']=='formed'
    a=decision(rows,'range_position');b=decision(rows,'physical_depth_growth')
    assert [r['mint'] for r in value['cohort']]==[r['mint'] for r in a['cohort']]==[r['mint'] for r in b['cohort']]
    def ranks(v):return 2*rank_values([r['score'] for r in v['cohort']])/(len(v['cohort'])-1)-1
    expected=(ranks(a)+2*ranks(b))/3
    assert [r['score'] for r in value['cohort']]==pytest.approx(expected)
    assert all(-1<=r['score']<=1 for r in value['cohort'])


def test_component_order_and_common_integer_scale_cannot_create_new_calculations():
    one=screen([{'feature':'low_volatility','weight':1},{'feature':'momentum','weight':1}])
    same=screen([{'feature':'momentum','weight':2},{'feature':'low_volatility','weight':2}])
    assert one.digest==same.digest and one.model_dump()==same.model_dump()
    assert one.model_dump()==json.loads(one.model_dump_json())
    different=screen([{'feature':'momentum','weight':2},{'feature':'low_volatility','weight':1}])
    assert one.digest!=different.digest
    assert signal_definition(one.model_dump())!=signal_definition(different.model_dump())
    old=ScreenSpec.model_validate(SPEC)
    assert 'components' not in old.model_dump() and 'components' not in signal_definition(old.model_dump())
    assert blend_inputs(screen())=={'causal_prices','physical_quote_depth'}
    assert blend_inputs(screen([{'feature':'residual_momentum','weight':1},{'feature':'low_volatility','weight':1}]))=={'causal_prices','age_depth_controls'}


@pytest.mark.parametrize('components',[
    [{'feature':'momentum','weight':True},{'feature':'low_volatility','weight':1}],
    [{'feature':'momentum','weight':1.0},{'feature':'low_volatility','weight':1}],
    [{'feature':'momentum','weight':3},{'feature':'low_volatility','weight':1}],
    [{'feature':'momentum','weight':1},{'feature':'momentum','weight':2}],
    [{'feature':'rank_blend','weight':1},{'feature':'momentum','weight':1}],
    [{'feature':'depth_deficit_avoidance','weight':1},{'feature':'momentum','weight':1}],
    [{'feature':'generated_formula','weight':1},{'feature':'momentum','weight':1}],
    [{'feature':'momentum','weight':1}],
])
def test_unreviewed_nested_duplicate_or_noninteger_components_refuse_before_compute(components):
    with pytest.raises(ValidationError):screen(components)


def test_blend_requires_explicit_components_and_simple_features_cannot_hide_them():
    with pytest.raises(ValidationError):ScreenSpec.model_validate(SPEC|{'feature':'rank_blend'})
    with pytest.raises(ValidationError):ScreenSpec.model_validate(SPEC|{'components':COMPONENTS})
    value={'feature':'rank_blend','components':COMPONENTS,'lookback_minutes':15,'horizon_minutes':15,'top_n':3}
    parsed=ExperimentParameters.model_validate_json(canonical(value))
    assert len(parsed.components)==2
    assert len(canonical(ToolDecision.model_json_schema()))<=16384


def test_future_prices_and_depth_do_not_change_blended_scores_and_history_gaps_still_refuse():
    rows=paths();original=formation(rows);changed=copy.deepcopy(rows)
    for row in changed[36:]:
        for point in row['observations']:point.update(spot_quote='99999999',quote_reserve='1')
    assert formation(changed)==original
    assert formation(rows[:25]+rows[26:])['reason']=='sampling_gap'
    changed=copy.deepcopy(rows);changed[25]['observations'][0]['quote_reserve']='0'
    assert 'm00' not in {p['mint'] for p in formation(changed)['cohort']}


@pytest.mark.parametrize('components',[COMPONENTS,[{'feature':'residual_momentum','weight':2},
    {'feature':'low_volatility','weight':1},{'feature':'steady_return_fraction','weight':-1}]])
def test_blended_native_report_is_reproducible_in_the_real_network_free_sandbox(tmp_path,components):
    from test_replay import bundle
    from peritus.engine.replay import run
    from peritus.research.sandbox import command
    source=tmp_path/'input';base,_=bundle(source)
    spec=ReplaySpec.model_validate(base.model_dump()|{'feature':'rank_blend','components':components})
    (source/'spec.json').unlink();write_json(source/'spec.json',spec.model_dump())
    direct=tmp_path/'direct';isolated=tmp_path/'isolated';direct.mkdir();isolated.mkdir()
    report=run(source,direct)
    result=subprocess.run(command(Path.cwd(),source,isolated,'peritus.engine.replay'),capture_output=True)
    assert result.returncode==0,result.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):assert (direct/name).read_bytes()==(isolated/name).read_bytes()
    assert not report['qualification_eligible'] and not report['trading_authorized']


@pytest.mark.asyncio
async def test_blend_orders_share_one_original_trial_and_all_components_share_the_existing_family(settings,tmp_path):
    path=tmp_path/'explicit-idea.json';path.write_text(registry.load_idea(Path('config')).model_dump_json())
    a=screen([{'feature':'momentum','weight':1},{'feature':'low_volatility','weight':1}])
    b=screen([{'feature':'low_volatility','weight':2},{'feature':'momentum','weight':2}])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            first=await registry.prepare(conn,settings,a,idea_file=path)
            repeated=await registry.prepare(conn,settings,b,idea_file=path)
            assert first['variant_id']==repeated['variant_id']
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT family_key FROM research_round_trial')).fetchone())['family_key']=='reviewed_price_momentum_v1'


@pytest.mark.asyncio
async def test_original_worker_publishes_blend_components_in_permanent_scoped_learning(job_settings,tmp_path,monkeypatch):
    settings=job_settings;original,_,_=await queued(settings)
    assert (await jobs.work(settings,original))['state']=='completed'
    def no_reaudit(*args,**kwargs):raise AssertionError('An exact verified packet must be reused even when raw originals remain local')
    monkeypatch.setattr(jobs,'audit_input',no_reaudit)
    monkeypatch.setattr(jobs,'native_inventory',no_reaudit)
    base=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    spec=ReplaySpec.model_validate(base.model_dump()|{'name':'reviewed_rank_blend_development_v1',
        'feature':'rank_blend','components':COMPONENTS})
    path=tmp_path/'explicit-idea.json';path.write_text(registry.load_idea(Path('config')).model_dump_json())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:candidate=await registry.prepare(conn,settings,spec,idea_file=path)
        request={'action':'submit_run','variant_id':str(candidate['variant_id']),'batch_id':str(candidate['batch_id'])}
        value=await tools.call(pool,settings,uuid.uuid4(),request)
        result=await jobs.work(settings,uuid.UUID(value['data']['job_id']))
        assert result['state']=='completed' and not result['qualification_eligible']
        async with pool.connection() as conn:
            digest=(await (await conn.execute('SELECT value FROM research_learning_digest WHERE run_id=%s',(result['run_id'],))).fetchone())['value']
            assert digest['configuration']['components']==spec.model_dump(mode='json')['components']
            assert not digest['qualification_eligible'] and not digest['trading_authorized']
        current=settings.data_dir/'research/jobs'/str(value['data']['job_id'])/'input'
        previous=settings.data_dir/'research/jobs'/str(original)/'input'
        assert (current/'reuse-receipt.json').is_file()
        assert (current/'rounds.jsonl.gz').stat().st_ino==(previous/'rounds.jsonl.gz').stat().st_ino


@pytest.mark.asyncio
async def test_changed_local_catalog_falls_back_to_the_original_audit_instead_of_reusing_old_observations(job_settings,monkeypatch):
    from test_private_evaluation import add_native
    settings=job_settings;first,_,batch=await queued(settings)
    assert (await jobs.work(settings,first))['state']=='completed'
    old=job_rows(settings)['research_job_assignment'][0]
    await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=2)})
    second=await distinct_job(settings);audits=[];original_audit=jobs.audit_input
    def audited(*args,**kwargs):audits.append(True);return original_audit(*args,**kwargs)
    monkeypatch.setattr(jobs,'audit_input',audited)
    assert (await jobs.work(settings,second))['state']=='completed'
    new=next(row for row in job_rows(settings)['research_job_assignment'] if row['job_id']==second)
    assert audits==[True] and new['dataset_hash']!=old['dataset_hash']
    assert len(new['catalog']['records'])==2


@pytest.mark.asyncio
async def test_compatible_packet_copy_headroom_waits_before_attempt_even_with_all_raw_inputs_local(job_settings,monkeypatch):
    settings=job_settings;first,_,_=await queued(settings)
    assert (await jobs.work(settings,first))['state']=='completed'
    old=job_rows(settings)['research_job_assignment'][0]
    size=old['inputs']['rounds.jsonl.gz']['byte_size'];second=await distinct_job(settings)
    actual=jobs.shutil.disk_usage(settings.data_dir)
    # The completed immutable packet is shared by inode on this filesystem.
    # Even one byte below its actual one-copy allowance must wait; the older
    # three-copy fallback is no longer the premise of this fixture.
    free=settings.policy['collection']['local_disk_floor_bytes']+jobs.PACKET_HEADROOM+size-1
    monkeypatch.setattr(jobs.shutil,'disk_usage',lambda _:actual._replace(free=free,used=actual.total-free))
    result=await jobs.work(settings,second)
    assert result['state']=='waiting' and result['reason']=='original_input_copy_headroom_unavailable'
    current=next(row for row in job_rows(settings)['research_run_job'] if row['id']==second)
    assert current['state']=='queued' and current['attempt']==0 and current['run_id'] is None


@pytest.mark.asyncio
async def test_next_alpha_reuses_complete_prepared_packet_after_both_registration_attempts_failed(job_settings,monkeypatch):
    settings=job_settings;first,_,_=await queued(settings);original_register=jobs.archive_register
    async def unavailable(conn,settings,job_id,stage,*args,**kwargs):
        if stage=='input':raise RuntimeError('Synthetic input registration interruption; no compute')
        return await original_register(conn,settings,job_id,stage,*args,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'archive_register',unavailable)
        for _ in range(2):
            with pytest.raises(RuntimeError,match='Synthetic input'):await jobs.work(settings,first)
    before=job_rows(settings)
    original=next(r for r in before['research_run_job'] if r['id']==first)
    assert original['state']=='technical_failure' and original['attempt']==2 and original['run_id'] is None
    assignment=next(r for r in before['research_job_assignment'] if r['job_id']==first)
    assert assignment['inputs'] is None and assignment['dataset_hash'] is None
    def no_reaudit(*args,**kwargs):raise AssertionError('Complete verified preparation must survive its failed strategy job')
    monkeypatch.setattr(jobs,'audit_input',no_reaudit)
    second=await distinct_job(settings);assert (await jobs.work(settings,second))['state']=='completed'
    after=job_rows(settings)
    assert next(r for r in after['research_run_job'] if r['id']==first)==original
    assert next(r for r in after['research_job_assignment'] if r['job_id']==first)==assignment
    base=settings.data_dir/'research/jobs';packet=base/str(second)/'input'
    receipt=json.loads((packet/'reuse-receipt.json').read_text())
    assert receipt['original_job_state']=='technical_failure'
    assert receipt['original_input_metadata_state']=='verified_prepared_packet'
    assert (packet/'rounds.jsonl.gz').stat().st_ino==(base/str(first)/'input/rounds.jsonl.gz').stat().st_ino


@pytest.mark.asyncio
async def test_unregistered_prepared_packet_corruption_falls_back_to_original_audit_without_an_extra_attempt(job_settings,monkeypatch):
    settings=job_settings;first,_,_=await queued(settings);original_register=jobs.archive_register
    async def unavailable(conn,settings,job_id,stage,*args,**kwargs):
        if stage=='input':raise RuntimeError('Synthetic input registration interruption')
        return await original_register(conn,settings,job_id,stage,*args,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'archive_register',unavailable)
        for _ in range(2):
            with pytest.raises(RuntimeError):await jobs.work(settings,first)
    packet=settings.data_dir/'research/jobs'/str(first)/'input'
    (packet/'manifest.json').write_text('{"incomplete":true}')
    audits=[];audit=jobs.audit_input
    def counted(*args,**kwargs):audits.append(True);return audit(*args,**kwargs)
    monkeypatch.setattr(jobs,'audit_input',counted)
    second=await distinct_job(settings);assert (await jobs.work(settings,second))['state']=='completed'
    assert audits==[True]
    new=next(r for r in job_rows(settings)['research_run_job'] if r['id']==second)
    assert new['attempt']==1
    assert not (settings.data_dir/'research/jobs'/str(second)/'input/reuse-receipt.json').exists()
