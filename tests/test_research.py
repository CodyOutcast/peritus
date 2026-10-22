import base64
import copy
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

import polars as pl
import pytest
from pydantic import ValidationError

from peritus.data.segments import Segments,register
from peritus.data.snapshots import decode_batches,policy_record
from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.engine.screen import evaluate,form_decision,index_round,rank_ic,run
from peritus.research.dataset import catalog,freeze
from peritus.research.files import canonical,checksum,write_json
from peritus.research.sandbox import command
from peritus.research.spec import ScreenSpec

SPEC=json.loads(Path('tests/fixtures/legacy_momentum_screen.json').read_text())
START=datetime(2026,10,20,12,tzinfo=timezone.utc)


def synthetic_rounds(minutes=100,names=25):
    result=[]
    for minute in range(minutes):
        now=START+timedelta(minutes=minute,seconds=2)
        observations=[]
        for i in range(names):
            # Different ages and nonlinear depth yield full-rank controls.
            growth=(i%7-2)*.0007+(i//7)*.0001
            price=(1+growth)**minute
            observations.append({'mint':f'm{i:02}','pool':f'p{i:02}','selected':True,'valid':True,
                'spot_quote':str(price),'quote_reserve':str(int((i+1)**1.3*1e9)),
                'graduated_at':(START-timedelta(minutes=60+i*2)).isoformat(),'controls_reviewed':True})
        result.append({'due_at':(START+timedelta(minutes=minute)).isoformat(),'available_at':now.isoformat(),
            'observations':observations,'marks':{'state':'valid','sol_usdc':'100'},'selected_pools':[r['pool'] for r in observations],
            'candidate_count':names,'policy_version':'fixture-policy'})
    return result


def diagnostic(rows,spec=None):
    out=[]
    summary=evaluate(rows,spec or ScreenSpec(**SPEC),out.append)
    return summary,out


def test_spec_cannot_enable_trading_or_unknown_fields():
    with pytest.raises(ValidationError):ScreenSpec(**(SPEC|{'development_only':False}))
    with pytest.raises(ValidationError):ScreenSpec(**(SPEC|{'authorized_capital':1}))
    with pytest.raises(ValidationError):ScreenSpec(**(SPEC|{'warmup_minutes':1}))
    for override in ({'direction':'long_short'},{'top_n':6},{'top_n':0},{'horizon_minutes':4},{'horizon_minutes':61},
                     {'selection_fraction':.2}):
        with pytest.raises(ValidationError):ScreenSpec(**(SPEC|override))


def test_future_price_or_membership_never_changes_earlier_factor_and_first_later_endpoint_is_used():
    rows=synthetic_rounds()
    summary,out=diagnostic(rows)
    decision=next(r for r in out if r['decision_at']==(START+timedelta(minutes=35)).isoformat())
    assert len(decision['cohort'])==25 and decision['complete_outcomes']
    assert decision['feature_available_at']==rows[34]['available_at']
    assert decision['entry_at']==rows[36]['available_at']
    assert decision['exit_at']==rows[51]['available_at']
    coin=decision['cohort'][0]
    expected=float(rows[51]['observations'][0]['spot_quote'])/float(rows[36]['observations'][0]['spot_quote'])-1
    assert coin['gross_reference_return']==pytest.approx(expected)
    changed=copy.deepcopy(rows)
    for row in changed[40:]:
        row['observations'][0]['spot_quote']='9000'
        row['observations'][0]['selected']=False
    _,out2=diagnostic(changed)
    earlier=next(r for r in out2 if r['decision_at']==decision['decision_at'])
    assert [(p['mint'],p['score'],p['selected']) for p in decision['cohort']]==[(p['mint'],p['score'],p['selected']) for p in earlier['cohort']]
    assert earlier['cohort'][0]['label_status']=='observed'  # no future-membership survivor filter
    assert summary['complete_decisions']>0


def test_disappeared_selected_coin_stays_in_cohort_and_suppresses_survivor_means():
    rows=synthetic_rounds()
    _,initial=diagnostic(rows)
    first=next(r for r in initial if r['status']=='complete')
    missing=next(p['mint'] for p in first['cohort'] if p['selected'])
    for row in rows[45:]:row['observations']=[p for p in row['observations'] if p['mint']!=missing]
    summary,out=diagnostic(rows)
    same=next(r for r in out if r['decision_at']==first['decision_at'])
    assert len(same['cohort'])==25
    lost=next(p for p in same['cohort'] if p['mint']==missing)
    assert lost['label_status']=='outcome_unavailable' and lost['gross_reference_return'] is None
    assert same['selected_gross_reference_mean'] is None and same['selection_excess'] is None
    assert same['selected_zero_recovery_scenario_mean'] is not None
    assert summary['missing_matured_outcomes']>0
    assert summary['descriptive_mean_selection_excess'] is None


def test_sampling_holes_currency_holes_and_singular_controls_do_not_get_filled():
    rows=synthetic_rounds()
    _,out=diagnostic(rows[:30]+rows[31:])
    affected=next(r for r in out if r['decision_at']==(START+timedelta(minutes=35)).isoformat())
    assert affected['reason']=='sampling_gap'
    rows[51]['marks']={'state':'unavailable'}
    _,out=diagnostic(rows)
    affected=next(r for r in out if r['decision_at']==(START+timedelta(minutes=35)).isoformat())
    assert all(p['label_status']=='outcome_unavailable' for p in affected['cohort'])
    for row in rows:
        for p in row['observations']:
            p['quote_reserve']='1000000000';p['graduated_at']=(START-timedelta(hours=1)).isoformat()
    _,out=diagnostic(rows)
    assert any(r.get('reason')=='rank_deficient_controls' for r in out)


def test_empty_physical_quote_vault_cannot_become_a_positive_virtual_reserve_exit():
    rows=synthetic_rounds()
    rows[51]['observations'][0]['quote_reserve']='0'
    rows[51]['observations'][0]['spot_quote']='9999'  # positive virtual marginal price
    summary,out=diagnostic(rows)
    decision=next(r for r in out if r['decision_at']==(START+timedelta(minutes=35)).isoformat())
    point=next(p for p in decision['cohort'] if p['mint']=='m00')
    assert point['label_status']=='unusable_exit' and point['gross_reference_return'] is None
    assert summary['missing_matured_outcomes']>0 and summary['descriptive_mean_selection_excess'] is None


def test_tie_breaks_undefined_ic_and_right_censoring_are_explicit():
    rows=synthetic_rounds(minutes=41)
    for row in rows:
        for p in row['observations']:p['spot_quote']='1'
    spec=ScreenSpec(**(SPEC|{'feature':'momentum'}))
    summary,out=diagnostic(rows,spec)
    decision=next(r for r in out if r['cohort'])
    assert [p['mint'] for p in decision['cohort'] if p['selected']]==['m00','m01','m02']
    assert summary['complete_decisions']==0 and summary['outcome_counts']['right_censored']>0
    assert rank_ic([1,1,1],[1,2,3]) is None
    assert decision['selected_zero_recovery_scenario_mean'] is None


@pytest.mark.parametrize('top_n,horizon',[(3,5),(5,60)])
def test_fixed_long_selection_and_holding_horizon_do_not_expand_with_cohort(top_n,horizon):
    spec=ScreenSpec(**(SPEC|{'top_n':top_n,'horizon_minutes':horizon}))
    _,out=diagnostic(synthetic_rounds(minutes=120,names=45),spec)
    complete=next(row for row in out if row['status']=='complete')
    assert sum(point['selected'] for point in complete['cohort'])==top_n
    assert sum(point['simple_momentum_selected'] for point in complete['cohort'])==top_n
    assert datetime.fromisoformat(complete['exit_at'])-datetime.fromisoformat(complete['entry_at'])==timedelta(minutes=horizon)


def test_unreviewed_controls_block_formation_and_later_changes_retain_unavailable_exit():
    rows=synthetic_rounds()
    for row in rows:row['observations'][0]['controls_reviewed']=False
    _,out=diagnostic(rows)
    first=next(row for row in out if row['status']=='complete')
    assert all(point['mint']!='m00' for point in first['cohort'])
    assert first['excluded']['unsupported_token_controls']==1
    rows=synthetic_rounds()
    rows[51]['observations'][0]['controls_reviewed']=False
    summary,out=diagnostic(rows)
    formed=next(row for row in out if row['decision_at']==(START+timedelta(minutes=35)).isoformat())
    assert next(p for p in formed['cohort'] if p['mint']=='m00')['label_status']=='outcome_unavailable'
    assert summary['descriptive_mean_selection_excess'] is None


def input_bundle(path):
    path.mkdir()
    write_json(path/'spec.json',SPEC)
    with (path/'rounds.jsonl.gz').open('wb') as target,gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as f:
        for row in synthetic_rounds():f.write(canonical(row)+b'\n')
    manifest={'rounds_sha256':checksum(path/'rounds.jsonl.gz'),'source_hash':'a'*64,
              'acceptance':{'integrity':'passed','capture_seven_day_gate':False}}
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(path/'manifest.json',manifest)


def test_repeated_frozen_screen_is_identical_and_cannot_report_executable_profit(tmp_path):
    source=tmp_path/'input';input_bundle(source)
    first=tmp_path/'first';second=tmp_path/'second';first.mkdir();second.mkdir()
    report=run(source,first);run(source,second)
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):
        assert (first/name).read_bytes()==(second/name).read_bytes()
    isolated=tmp_path/'isolated';isolated.mkdir()
    finished=subprocess.run(command(Path.cwd(),source,isolated),capture_output=True)
    assert finished.returncode==0,finished.stderr.decode()
    assert (first/'report.json').read_bytes()==(isolated/'report.json').read_bytes()
    assert report['outcome']=='insufficient_evidence' and report['execution_pnl'] is None and report['trading_authorized'] is False
    with (source/'rounds.jsonl.gz').open('ab') as f:f.write(b'bad')
    with pytest.raises(ValueError,match='checksum'):run(source,second)


def test_compute_mounts_hide_credentials_database_network_and_other_inputs(tmp_path):
    source=tmp_path/'input';target=tmp_path/'output';source.mkdir();target.mkdir()
    completed=subprocess.run(command(Path.cwd(),source,target,'peritus.engine.probe'),
        env={'PATH':'/usr/bin','DEEPINFRA_API_KEY':'fixture-secret','PERITUS_DATABASE_DSN':'fixture-only'},capture_output=True)
    assert completed.returncode==0,completed.stderr.decode()
    assert all(json.loads((target/'probe.json').read_text()).values())


@pytest.mark.asyncio
async def test_dataset_audits_raw_provenance_without_present_day_registry_leakage(settings,tmp_path):
    evidence=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    decoder=Decoder(Path('config'));now=START;policy=policy_record(settings)|{'name':'sol-physical-quote-depth-v1'}
    states=decode_batches(evidence['markets'],evidence['batches'],decoder,now.isoformat())
    candidates=[{k:s.get(k) for k in ('pool','mint','quote_mint','valid','error','available_at','base_reserve','quote_reserve')}|
        {'graduated_at':m['graduated_at']} for s,m in zip(states,evidence['markets'],strict=True)]
    payload={'due_at':now.isoformat(),'decided_at':now.isoformat(),'policy':policy,'markets':evidence['markets'],
        'batches':evidence['batches'],'marks_body':evidence['marks_body'],'candidates':candidates}
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for m in evidence['markets']:
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                    verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'fixture',%s,%s,'verified',%s,1,%s,%s)''',
                    (m['mint'],now,now,m['graduated_at'],m['pool'],m['quote_mint']))
        segment=Segments(settings.data_dir,source='helius_snapshot');segment.append(payload,now)
        await register(pool,settings.data_dir,segment.seal(),decoder)
        records,gaps=await catalog(pool,24,now+timedelta(minutes=5))
        one=freeze(settings.data_dir,records,gaps,tmp_path/'one',decoder,'a'*64)
        assert one['acceptance']['integrity']=='passed' and one['acceptance']['observations']==3
        assert not one['acceptance']['capture_seven_day_gate'] and not one['acceptance']['execution_ready']
        assert one['acceptance']['execution_quote_review']['observation_counts']=={'unavailable':3}
        assert one['acceptance']['execution_quote_review']['reason_counts']=={'missing_program_state':3}
        async with pool.connection() as conn:await conn.execute("UPDATE market SET verification_state='rejected',creator='later-information'")
        records2,gaps2=await catalog(pool,24,now+timedelta(minutes=5))
        two=freeze(settings.data_dir,records2,gaps2,tmp_path/'two',decoder,'a'*64)
        assert one['dataset_hash']==two['dataset_hash']
        async with pool.connection() as conn:await conn.execute("UPDATE snapshot_round SET selected_pools='{}'")
        bad,_=await catalog(pool,24,now+timedelta(minutes=5))
        with pytest.raises(ValueError,match='admission'):freeze(settings.data_dir,bad,gaps,tmp_path/'bad',decoder,'a'*64)
        # Even a catalog-updated checksum cannot bless incorrect financial normalization.
        original=records[0]['derived'];source=next(s for s in original if s['kind']=='pool_snapshots')
        path=settings.data_dir/source['relative_path'];frame=pl.read_parquet(path).to_dicts();frame[0]['spot_quote']='99999'
        pl.DataFrame(frame).write_parquet(path)
        source['sha256']=checksum(path);source['byte_size']=path.stat().st_size
        with pytest.raises(ValueError,match='differs from chain'):freeze(settings.data_dir,records,gaps,tmp_path/'wrong-price',decoder,'a'*64)
