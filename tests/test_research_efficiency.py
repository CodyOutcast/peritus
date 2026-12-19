"""Labelled deterministic mechanics; no providers or production state."""
import copy
from datetime import datetime,timedelta,timezone
import json
import math
import os
from pathlib import Path

import pytest

from peritus.db import make_pool
from peritus.engine.path_features import PATH_FEATURES,path_score
from peritus.research import history_exception,ideation,learning
from peritus.research.context import research_context
from peritus.research.files import canonical
from test_history_exception import report,Connection
from test_research_primitives import decision,paths

END=datetime(2026,11,20,tzinfo=timezone.utc)
BEGIN=END-timedelta(days=14)


def rolling_report():
    value=report();value['as_of']=(END+timedelta(hours=1)).isoformat()
    for n,day in enumerate(value['days']):day['date']=(BEGIN+timedelta(days=n)).date().isoformat()
    return value


def connection(**change):
    conn=Connection();conn.window=(END,END-timedelta(days=28))
    conn.gaps=[dict(source='pumpportal',pool=None,started_at=BEGIN+timedelta(hours=1),
        ended_at=BEGIN+timedelta(hours=1,seconds=8))|change]
    return conn


@pytest.mark.asyncio
async def test_rolling_recent_data_retains_native_gaps_and_selects_latest_fourteen_dates():
    original=rolling_report();before=copy.deepcopy(original)
    value=await history_exception.project(connection(),Path('config'),original)
    assert original==before and value['accepted_dates']==[]
    assert value['development_dates']==[d['date'] for d in original['days']]
    exception=value['history_exception']
    assert exception['version']=='near_complete_discovery_v2'
    assert exception['daily_discovery_gap_seconds'][BEGIN.date().isoformat()]==8
    assert not exception['complete_history_accepted'] and not exception['qualification_eligible'] and not exception['trading_authorized']
    assert value['development_begins_at']==BEGIN.isoformat() and value['development_ends_at']==END.isoformat()


@pytest.mark.asyncio
async def test_older_strict_window_does_not_hide_new_eligible_observations_and_equal_strict_scope_stays_strict():
    original=rolling_report();original.update(development_data_ready=True,
        development_begins_at=(BEGIN-timedelta(days=7)).isoformat(),
        development_ends_at=(END-timedelta(days=7)).isoformat(),accepted_dates=['original-strict-date'])
    value=await history_exception.project(connection(),Path('config'),original)
    assert value['development_ends_at']==END.isoformat() and value['accepted_dates']==['original-strict-date']
    original.update(development_begins_at=BEGIN.isoformat(),development_ends_at=END.isoformat())
    assert await history_exception.project(connection(),Path('config'),original)==original


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[{'ended_at':None},{'source':'snapshots'},{'pool':'unsupported-pool'},
    {'ended_at':BEGIN+timedelta(hours=1,seconds=865)}])
async def test_rolling_policy_refuses_open_unknown_or_material_discovery_loss(change):
    original=rolling_report()
    value=await history_exception.project_near_complete(connection(**change),Path('config/research/observed_cohort_policy.json').read_bytes(),original)
    assert value==original


@pytest.mark.asyncio
@pytest.mark.parametrize('field,value',[('audited',1439),('passed',1439),('archive_verified',False),
    ('integrity_failures',1),('missing_minutes',1)])
async def test_rolling_policy_preserves_original_snapshot_integrity_and_archive_gates(field,value):
    original=rolling_report();original['days'][-1][field]=value
    assert await history_exception.project_near_complete(connection(),Path('config/research/observed_cohort_policy.json').read_bytes(),original)==original


def test_discovery_outage_union_clips_day_boundaries_and_does_not_double_count():
    def gap(start,end):return {'started_at':BEGIN+timedelta(seconds=start),'ended_at':BEGIN+timedelta(seconds=end)}
    assert history_exception.gap_seconds([gap(-10,10),gap(5,20),gap(40,50)],BEGIN,BEGIN+timedelta(days=1))==30
    assert history_exception.gap_seconds([gap(0,864)],BEGIN,BEGIN+timedelta(days=1))==864


def test_planning_scope_keeps_original_discovery_policy_and_limitations_without_duplicate_day_vectors():
    from peritus.research.graph import discovery_scope
    original={'development_dates':['2026-11-06'],'history_exception':{
        'version':'near_complete_discovery_v2','policy_sha256':'a'*64,'eligible':True,
        'maximum_discovery_gap_seconds_per_day':864,'required_snapshot_minutes':1440,
        'daily_discovery_gap_seconds':{'2026-11-06':8},'development_dates':['2026-11-06'],
        'complete_history_accepted':False,'qualification_eligible':False,'trading_authorized':False}}
    before=copy.deepcopy(original);view=discovery_scope(original)
    assert original==before and view['development_dates']==original['development_dates']
    for key in ('policy_sha256','eligible','maximum_discovery_gap_seconds_per_day','required_snapshot_minutes',
        'complete_history_accepted','qualification_eligible','trading_authorized'):
        assert view['history_exception'][key]==original['history_exception'][key]
    assert view['history_exception']['daily_gap_evidence']=='original_task_context_and_integrity_status'


def test_large_note_inventory_retains_typed_ids_and_a_targeted_read_without_claiming_full_text():
    from peritus.research.graph import compact
    import uuid
    original={'action':'read_notes','data':{'notes':[{'note_id':str(uuid.uuid4()),'kind':'finding',
        'text':'original immutable note body '*1000} for _ in range(10)]}}
    before=copy.deepcopy(original);view=compact(original)
    assert original==before and view['action']=='read_notes'
    assert [r['note_id'] for r in view['data']['notes']]==[r['note_id'] for r in original['data']['notes']]
    assert all(r['kind']=='finding' and r['text_omitted'] and 'text' not in r for r in view['data']['notes'])
    assert view['data']['total_notes']==10 and 'note_id=' in view['data']['next_read']
    assert len(canonical(view))<=8000


def test_small_exact_note_read_keeps_original_full_text_and_large_inventory_can_fit_a_narrower_prompt():
    from peritus.research.graph import compact
    exact={'action':'read_notes','data':{'notes':[{'note_id':'original','kind':'finding','text':'Exact original draft.'}]}}
    assert compact(exact)==exact
    large={'action':'read_notes','data':{'notes':[{'note_id':str(n),'kind':'finding','text':'x'*10000} for n in range(20)]}}
    view=compact(large,2000)
    assert view['action']=='read_notes' and view['data']['total_notes']==20 and len(canonical(view))<=2000


@pytest.mark.parametrize('feature',sorted(PATH_FEATURES))
def test_all_new_calculations_are_causal_and_preserve_incomplete_history_refusals(feature):
    rows=paths();formed=decision(rows,feature)
    assert formed['status']=='formed' and len(formed['cohort'])==25
    changed=copy.deepcopy(rows)
    for row in changed[36:]:
        for point in row['observations']:point.update(spot_quote='999999',quote_reserve='1')
    assert formed==decision(changed,feature)
    assert decision(rows[:25]+rows[26:],feature)['reason']=='sampling_gap'
    assert all(math.isfinite(point['score']) for point in formed['cohort'])


def test_path_calculations_distinguish_risk_shape_and_physical_depth_without_flow_claims():
    smooth=[1.,2.,4.,8.,16.];choppy=[1.,4.,2.,8.,16.]
    assert path_score('low_volatility',smooth,[])==pytest.approx(0)
    assert path_score('low_volatility',choppy,[])<0
    assert path_score('downside_resilience',smooth,[])==0
    assert path_score('downside_resilience',choppy,[])<0
    assert path_score('price_path_efficiency',smooth,[])==pytest.approx(1)
    assert path_score('price_path_efficiency',choppy,[])<1
    assert path_score('trend_acceleration',[1.,1.,1.,2.,4.],[])>0
    assert path_score('range_position',[1.,4.,2.],[])==pytest.approx(0)
    assert path_score('range_position',[2.,2.,2.],[])==0
    assert path_score('physical_depth_growth',[1.,1.,1.],[5.,8.,10.])==pytest.approx(math.log(2))
    with pytest.raises(ValueError):path_score('physical_depth_growth',[1.,1.,1.],[5.,0.,10.])
    with pytest.raises(ValueError):path_score('generated_formula',[1.,1.,1.],[])


def test_verified_immutable_packets_share_storage_and_mutable_legacy_inputs_keep_independent_bytes(tmp_path):
    from peritus.research.jobs import share_packet
    source=tmp_path/'original';source.write_bytes(b'labelled verified packet fixture');source.chmod(0o440)
    first=tmp_path/'published';share_packet(source,first)
    assert source.stat().st_ino==first.stat().st_ino and first.stat().st_mode&0o777==0o440
    source.unlink();assert first.read_bytes()==b'labelled verified packet fixture'
    legacy=tmp_path/'legacy';legacy.write_bytes(b'legacy mutable fixture');legacy.chmod(0o640)
    second=tmp_path/'independent';share_packet(legacy,second)
    assert legacy.stat().st_ino!=second.stat().st_ino
    legacy.write_bytes(b'changed legacy fixture');assert second.read_bytes()==b'legacy mutable fixture'
    link=tmp_path/'symlink';link.symlink_to(first)
    with pytest.raises(ValueError):share_packet(link,tmp_path/'forbidden')


@pytest.mark.parametrize('feature',sorted(PATH_FEATURES))
def test_new_calculations_reproduce_in_the_real_network_free_sandbox(tmp_path,feature):
    import subprocess
    from test_replay import bundle
    from peritus.engine.replay import run
    from peritus.research.files import write_json
    from peritus.research.sandbox import command
    source=tmp_path/'input';spec,manifest=bundle(source)
    spec=spec.model_copy(update={'feature':feature});write_json(source/'spec.json',spec.model_dump())
    direct=tmp_path/'direct';isolated=tmp_path/'isolated';direct.mkdir();isolated.mkdir()
    report=run(source,direct)
    result=subprocess.run(command(Path.cwd(),source,isolated,'peritus.engine.replay'),capture_output=True)
    assert result.returncode==0,result.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):assert (direct/name).read_bytes()==(isolated/name).read_bytes()
    assert not report['qualification_eligible'] and not report['trading_authorized']


@pytest.mark.asyncio
async def test_new_eligible_window_plans_capacity_without_resetting_the_exhausted_prior_round(settings):
    from test_research_graph import admitted
    from test_research_rounds import batch,trial
    settings=await admitted(settings)
    today=datetime.now(timezone.utc).date()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            old=await batch(conn,start=today-timedelta(days=22))
            for n in range(10):await trial(conn,old,n)
            value=await research_context(conn,settings)
            assert value['round_allowance']['used']==10 and value['round_allowance']['remaining']==0
            projected=value['planning_round_allowance']
            assert projected['scope']=='eligible_next_development_unreserved' and projected['remaining']==10
            assert projected['prior_round_id']==value['round_allowance']['round_id'] and projected['reservation_required']
            assert value['research_plan']['remaining_configurations']==10
            prompt=ideation.invention_prompt(value['idea_generation'])
            assert [row['feature'] for row in prompt['context']['experiment_feasibility']['questions']]==[
                row['feature'] for row in value['research_plan']['questions']]
            assert all(q['state']=='question_available' for q in prompt['context']['experiment_feasibility']['questions'])
            assert len(canonical(prompt))<=24000
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==10


def test_reuse_disk_budget_preserves_floor_and_copy_fallback_for_mutable_or_cross_device_packets(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from peritus.research import jobs
    source=tmp_path/'original';source.write_bytes(b'fixture immutable packet');source.chmod(0o440)
    settings=SimpleNamespace(policy={'collection':{'local_disk_floor_bytes':10_000}})
    fixed=10_000+jobs.PACKET_HEADROOM;size=source.stat().st_size
    assert jobs.reusable_packet_required_free(settings,source,tmp_path)==fixed+size
    source.chmod(0o640)
    assert jobs.reusable_packet_required_free(settings,source,tmp_path)==fixed+3*size
    source.chmod(0o440);original=Path.stat
    def other_device(path,*args,**kwargs):
        meta=original(path,*args,**kwargs)
        if path==tmp_path:return SimpleNamespace(st_gid=meta.st_gid,st_dev=meta.st_dev+1)
        return meta
    monkeypatch.setattr(Path,'stat',other_device)
    assert jobs.reusable_packet_required_free(settings,source,tmp_path)==fixed+3*size
