"""Fixed causal depth pairs, honest missing labels, counted admission and no promotion."""
import copy
from datetime import timedelta
import gzip
import json
from pathlib import Path
import subprocess
import uuid

import pytest
from pydantic import ValidationError

from peritus.engine.screen import form_decision,index_round,evaluate as screen_evaluate
from peritus.engine.study import evaluate,reference_specs,replay_spec,run,validate_study_report
from peritus.engine.replay import Book
from peritus.engine.money import account_scope
from peritus.research.spec import DepthProtocol,ScreenSpec,StudySpec
from peritus.research.files import canonical,checksum,write_json
from peritus.research.tool_contracts import TOOL_REQUEST
from test_replay import rounds,START


def specification(**changes):
    return StudySpec.model_validate(json.loads(Path('config/research/momentum_study.json').read_text())|{
        'feature':'depth_deficit_avoidance','depth_protocol':DepthProtocol().model_dump(),
        'study_version':'matched_depth_replay_v1','minimum_round_trips':1,'cooldown_minutes':0}|changes)


def data(minutes=90,pairs=20):
    rows=rounds(minutes=minutes,names=pairs*2,growing=False)
    for minute,row in enumerate(rows):
        for i,p in enumerate(row['observations']):
            pair=i//2;deficient=i%2==1
            depth=(50+pair*3)*10**9
            if minute>=30 and deficient:depth=depth*7//10
            p['quote_reserve']=str(depth)
            p['base_reserve']=str(depth*20)
            p['spot_quote']='0.00005'
            p['graduated_at']=(START-timedelta(minutes=60+pair*pair)).isoformat()
    return rows


def formation(rows=None,**changes):
    return form_decision([index_round(r) for r in (rows if rows is not None else data())],
        START+timedelta(minutes=35,seconds=10),specification(**changes))


def test_observed_physical_deficit_matches_without_replacement_before_entry():
    formed=formation();assert formed['status']=='formed'
    matching=formed['depth_matching'];points={p['mint']:p for p in formed['cohort']}
    assert len(matching['pairs'])==20 and len(points)==40
    assert len({p['deficit_mint'] for p in matching['pairs']})==20
    for pair in matching['pairs']:
        stable=points[pair['stable_mint']];deficit=points[pair['deficit_mint']]
        assert stable['depth_group']=='stable' and deficit['depth_group']=='deficit'
        assert stable['score']>0>deficit['score']
        assert pair['standardized_distance']==0 and stable['matched_mint']==deficit['mint']
        assert deficit['matched_mint']==stable['mint'] and stable['log_momentum']==deficit['log_momentum']==0
    assert all(p['depth_group']=='stable' for p in points.values() if p['selected'])
    changed=data()
    for row in changed:
        row['observations'].reverse()
        for p in row['observations']:p['virtual_quote_reserve']=str(10**20)
    assert formed==formation(changed)
    for row in changed[36:]:
        for p in row['observations']:p['quote_reserve']='0';p['spot_quote']='99'
    assert formed==formation(changed)


def test_no_price_decline_is_required_and_unmatched_or_invalid_controls_refuse():
    rows=data()
    for row in rows[30:]:
        for i,p in enumerate(row['observations']):
            if i%2:p['spot_quote']='0.00003'
    assert formation(rows)['reason']=='insufficient_causal_depth_pairs'
    rows=data()
    for row in rows:
        for p in row['observations']:p['graduated_at']=START.isoformat()
    assert formation(rows)['reason']=='rank_deficient_depth_controls'
    rows=data()
    for row in rows[30:]:
        for p in row['observations']:p['quote_reserve']='50000000000'
    assert formation(rows)['status']=='skipped'
    assert formation(data()[:25]+data()[26:])['reason']=='sampling_gap'
    rows=data();rows[25]['policy_version']='changed'
    assert formation(rows)['reason']=='capture_policy_changed'
    rows=data()
    for row in rows[20:36]:
        for p in row['observations'][1::2]:p['controls_reviewed']=False
    assert formation(rows)['status']=='skipped'
    assert formation(data(pairs=9))['reason']=='insufficient_cross_section'


def test_matched_control_uses_exact_selected_mates_and_frozen_candidate_weight_priorities():
    decision=formation();before=copy.deepcopy(decision);spec=replay_spec(specification())
    candidate=Book(spec,lambda _:None);control=Book(spec,lambda _:None,selection_role='matched_depth_deficit')
    selected=candidate.select(decision);matched=control.select(decision)
    assert [p['mint'] for p in matched]==[p['matched_mint'] for p in selected]
    assert [p['score'] for p in matched]==[p['score'] for p in selected]
    assert all(p['matched_original_signal_score']<0 for p in matched)
    assert decision==before


def test_four_books_all_treatments_bound_matching_trace_and_descriptive_contrast():
    events=[];spec=specification();summary=evaluate(data(),spec,events.append)
    assert summary['logical_books']==40 and summary['physical_books']==36
    assert len(reference_specs(spec))==4
    for case in summary['cases'].values():
        assert len(case['books'])==4 and len(case['comparisons'])==3
        assert len({b['formation_hash'] for b in case['books'].values()})==1
        for b in case['books'].values():assert b['summary']['maximum_held_and_reserved_slots']<=spec.top_n
    normal=next(e for e in events if e.get('type')=='formation' and e['status']=='formed' and e['stream']=='normal')
    assert normal['depth_matching']==formation()['depth_matching']
    assert 'matched_depth_deficit' not in summary['analysis']['estimates']
    assert summary['full_cohort_factor_diagnostic']['summary']['depth_matching']['counts']['complete_decisions']>0
    assert 'inference_scope' in summary['protocol']['depth_matching']


def test_missing_matured_pair_outcome_suppresses_the_entire_headline():
    spec=specification();values=spec.model_dump(include=set(ScreenSpec.model_fields)-{'minimum_complete_decisions'})
    screen=ScreenSpec.model_validate(values|{'minimum_complete_decisions':1})
    source=data();events=[];full=screen_evaluate(source,screen,events.append)
    assert full['depth_matching']['descriptive_mean_gross_stable_minus_deficit']==0
    changed=copy.deepcopy(source)
    for row in changed[40:]:row['observations'][1]['valid']=False
    result=screen_evaluate(changed,screen,lambda _:None)
    assert result['missing_matured_outcomes']>0
    assert result['depth_matching']['descriptive_mean_gross_stable_minus_deficit'] is None
    short=screen_evaluate(source[:40],screen,lambda _:None)
    assert short['depth_matching']['counts'].get('complete_decisions',0)==0
    assert short['depth_matching']['descriptive_mean_gross_stable_minus_deficit'] is None


def test_fixed_thresholds_native_units_analysis_pairing_and_legacy_identity():
    with pytest.raises(ValidationError):DepthProtocol(deficit_ratio=.99)
    for changes in ({'signal_currency':'USDC'},{'depth_protocol':None},{'study_version':'matched_replay_stress_v1'},
        {'maximum_trials':3},{'selection_role':'shorter_lookback'},{'lookback_minutes':10},{'horizon_minutes':20},{'cost_model':'reference_conversion_fixed_costs_v1'}):
        with pytest.raises(ValidationError):specification(**changes)
    for file,model in [('momentum_study.json',StudySpec)]:
        original=json.loads((Path('config/research')/file).read_text())
        assert model.model_validate(original).model_dump()==original
    from test_experiment_proposals import request
    raw=request(uuid.uuid4(),uuid.uuid4(),analysis='replay_depth_match')
    raw['parameters']['feature']='depth_deficit_avoidance'
    parsed=TOOL_REQUEST.validate_json(json.dumps(raw));assert parsed.analysis=='replay_depth_match'
    for changes in ({'analysis':'portfolio_replay'},{'analysis':'replay_stability'},
        {'parameters':raw['parameters']|{'horizon_minutes':20}},
        {'parameters':raw['parameters']|{'feature':'momentum'}}):
        with pytest.raises(ValidationError):TOOL_REQUEST.validate_json(json.dumps(raw|changes))


@pytest.mark.asyncio
async def test_grounded_depth_proposal_freezes_four_books_same_family_without_compute(settings):
    from test_experiment_proposals import original_card,request
    from test_private_evaluation import local_settings
    from peritus.db import make_pool
    from peritus.research import tools
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings,required_inputs=[{'name':name,
            'available_before_decision':'Original selected, valid reserve and price observations available before entry.'}
            for name in ('causal_prices','graduation_age','physical_quote_depth','age_depth_controls')])
        raw=request(note,retrieval,analysis='replay_depth_match');raw['parameters']['feature']='depth_deficit_avoidance'
        value=(await tools.call(pool,settings,uuid.uuid4(),raw))['data']
        assert value['counted_configuration_upper_bound']==4 and value['trials_reserved']==0
        assert value['family_key']=='reviewed_price_momentum_v1' and not value['fresh_family_allowance']
        assert value['configuration']['depth_protocol']==DepthProtocol().model_dump()
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==0
            for role,reference in reference_specs(specification()).items():
                if role=='candidate':continue
                from psycopg.types.json import Jsonb
                row=await (await conn.execute('SELECT study_reference_matches(%s,%s,%s) AS value',
                    (Jsonb(specification().model_dump()),Jsonb(reference.model_dump()),role))).fetchone()
                assert row['value']
                changed=reference.model_dump()|{'top_n':2}
                assert not (await (await conn.execute('SELECT study_reference_matches(%s,%s,%s) AS value',
                    (Jsonb(specification().model_dump()),Jsonb(changed),role))).fetchone())['value']


def test_matched_depth_is_identical_in_real_sandbox_and_report_stays_unqualified(tmp_path):
    from test_study import input_bundle
    from peritus.research.sandbox import command
    source=tmp_path/'input';_,manifest=input_bundle(source);spec=specification()
    write_json(source/'spec.json',spec.model_dump())
    with (source/'rounds.jsonl.gz').open('wb') as target,gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as stream:
        for row in data():stream.write(canonical(row)+b'\n')
    manifest['rounds_sha256']=checksum(source/'rounds.jsonl.gz')
    from peritus.engine.study import digest
    manifest['dataset_hash']=digest({k:v for k,v in manifest.items() if k!='dataset_hash'});write_json(source/'manifest.json',manifest)
    direct=tmp_path/'direct';sandbox=tmp_path/'sandbox';direct.mkdir();sandbox.mkdir()
    report=run(source,direct)
    with account_scope('SOL'):validate_study_report(report,spec,manifest)
    done=subprocess.run(command(Path.cwd(),source,sandbox,'peritus.engine.study'),capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):assert (direct/name).read_bytes()==(sandbox/name).read_bytes()
    assert report['qualification_eligible'] is False and report['trading_authorized'] is False
    assert report['execution_pnl'] is None
    changed=copy.deepcopy(report);del changed['summary']['cases']['baseline']['books']['matched_depth_deficit']
    with account_scope('SOL'),pytest.raises(ValueError):validate_study_report(changed,spec,manifest)


@pytest.mark.asyncio
async def test_depth_reserves_four_of_remaining_five_and_overflow_is_atomic(settings):
    import psycopg
    from peritus.db import make_pool
    from test_research_rounds import batch,trial
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            owner=await batch(conn)
            for n in range(5):await trial(conn,owner,n)
            async with conn.transaction():
                for ref in reference_specs(specification()).values():await trial(conn,owner,0,spec=ref)
            status=(await (await conn.execute('SELECT research_round_status() AS value')).fetchone())['value']
            assert status['used']==9 and status['remaining']==1
            assert status['families'][0]['family']=='reviewed_price_momentum_v1'
            other=await batch(conn,tag='overflow')
        with pytest.raises(psycopg.errors.RaiseException,match='round allowance exhausted'):
            async with pool.connection() as conn:
                async with conn.transaction():
                    await trial(conn,other,90);await trial(conn,other,91)
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==9


from test_research_jobs import job_settings


@pytest.mark.asyncio
async def test_queued_depth_worker_freezes_all_four_before_compute_preserves_recovery_and_review_packet(job_settings,tmp_path,monkeypatch,client):
    from datetime import datetime,timezone
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from peritus.db import make_pool
    from peritus.research import registry,tools,jobs
    from peritus.research.context import review_packet
    from test_private_evaluation import add_native
    from test_research_jobs import forbidden
    from test_experiment_plans import receipts
    settings=job_settings;spec=specification()
    idea=registry.load_idea(Path('config')).model_copy(update={'mechanism_key':'fixture_depth_pairs','feature_family':'fixture_depth'})
    hypothesis=tmp_path/'depth-idea.json';hypothesis.write_text(idea.model_dump_json())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for role,ref in reference_specs(spec).items():
                registration=await registry.prepare(conn,settings,ref,idea_file=hypothesis,now=datetime.now(timezone.utc)-timedelta(days=25))
                if role=='candidate':candidate=registration
            batch=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(candidate['batch_id'],))).fetchone()
        await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=1)})
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','variant_id':str(candidate['variant_id']),
            'batch_id':str(candidate['batch_id']),'period':'development'})
    job_id=uuid.UUID(result['data']['job_id']);create=__import__('asyncio').create_subprocess_exec;checked=[]
    async def before_compute(*args,**kwargs):
        if 'peritus.research.packet' not in args:
            receipt=receipts(settings)[0]['result']['data'];checked.append(receipt)
            assert receipt['counted_configurations']==4 and len(receipt['references'])==3
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                assert conn.execute('SELECT research_experiment_plan_valid(%s) AS valid',(Jsonb(receipt),)).fetchone()['valid']
                altered=receipt|{'counted_configurations':3}
                assert not conn.execute('SELECT research_experiment_plan_valid(%s) AS valid',(Jsonb(altered),)).fetchone()['valid']
        return await create(*args,**kwargs)
    monkeypatch.setattr(__import__('asyncio'),'create_subprocess_exec',before_compute)
    done=await jobs.work(settings,job_id);assert done['state']=='completed' and len(checked)==1
    monkeypatch.setattr(jobs.run,'compute',forbidden)
    assert await jobs.work(settings,job_id)==done and len(receipts(settings))==1
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            packet=await review_packet(conn,settings,uuid.UUID(done['run_id']))
            assert 'src/peritus/engine/depth.py' in packet['source']
            assert 'depth_comparison' in packet['deterministic_evidence']
            assert not packet['financial_acceptance']
            recipe=Path('deploy/restore-check.sh').read_text()
            begin=recipe.index('  -- matched_depth_research_restore_v1_begin');end=recipe.index('  -- matched_depth_research_restore_v1_end',begin)
            await conn.execute('DO $$ BEGIN\n'+recipe[begin:end]+'END $$;')
    from peritus.research.batch_selection import candidate as promote
    from peritus.research.policy import load_policy
    assert promote({},spec,load_policy(),coverage_complete=True) is None
    from test_auth import login
    assert login(client).status_code==303
    page=client.get(f"/research/{done['run_id']}")
    assert page.status_code==200
    assert 'matched depth deficit' in page.text and 'Four configurations count' in page.text
    assert 'Matched gross endpoint diagnostic' in page.text and 'no adjusted interval or causal interpretation' in page.text
