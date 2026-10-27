"""Reviewed alternatives and causal full-cohort traces; no alpha claim."""
import copy
from datetime import timedelta
import json
from pathlib import Path
import subprocess

import psycopg
from psycopg.rows import dict_row
import pytest
from pydantic import ValidationError

from peritus.db import make_pool
from peritus.engine.screen import form_decision,index_round
from peritus.research import registry
from peritus.research.spec import ScreenSpec
from test_research import synthetic_rounds,START,SPEC


def decision(rows,feature):
    spec=ScreenSpec.model_validate(SPEC|{'feature':feature,'lookback_minutes':15,'warmup_minutes':30})
    return form_decision([index_round(row) for row in rows],START+timedelta(minutes=35,seconds=10),spec)


def paths():
    rows=synthetic_rounds(70)
    for minute,row in enumerate(rows):
        row['observations'][0]['spot_quote']=str(1+.15*min(15,max(0,minute-20))/15)
        row['observations'][1]['spot_quote']=str(1 if minute<35 else 1.15)
    return rows


def test_reversal_is_exact_opposite_causal_return_and_uses_the_same_eligible_cohort():
    rows=paths();momentum=decision(rows,'momentum');reversal=decision(rows,'price_reversal')
    assert momentum['status']=='formed' and reversal['status']=='formed'
    assert [r['mint'] for r in reversal['cohort']]==[r['mint'] for r in momentum['cohort']]
    assert [r['score'] for r in reversal['cohort']]==[-r['score'] for r in momentum['cohort']]


def test_steady_path_and_single_jump_differ_at_equal_total_momentum_and_flats_count():
    rows=paths();momentum=decision(rows,'momentum');steady=decision(rows,'steady_return_fraction')
    a,b=momentum['cohort'][:2]
    assert a['score']==pytest.approx(b['score'])
    a,b=steady['cohort'][:2]
    assert a['score']==1 and b['score']==pytest.approx(1/15)
    assert all(-1<=r['score']<=1 for r in steady['cohort'])


@pytest.mark.parametrize('feature',['price_reversal','steady_return_fraction'])
def test_future_prices_never_change_new_features_and_a_missing_minute_refuses(feature):
    rows=paths();original=decision(rows,feature);changed=copy.deepcopy(rows)
    for row in changed[36:]:
        for point in row['observations']:point['spot_quote']='99999999'
    assert original==decision(changed,feature)
    assert decision(rows[:25]+rows[26:],feature)['reason']=='sampling_gap'
    changed=copy.deepcopy(rows);changed[24]['observations'][0]['spot_quote']=None
    assert 'm00' not in {row['mint'] for row in decision(changed,feature)['cohort']}


def test_unknown_primitives_are_not_generated_or_silently_interpreted_as_momentum():
    with pytest.raises(ValidationError):ScreenSpec.model_validate(SPEC|{'feature':'model_generated_formula'})


@pytest.mark.asyncio
async def test_reviewed_features_share_the_original_conservative_lineage_and_require_explicit_hypothesis(settings,tmp_path):
    base=ScreenSpec.model_validate_json(Path('config/research/momentum_screen.json').read_text())
    review=json.loads(Path('config/research/feature_review.json').read_text())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await registry.prepare(conn,settings,base)
            for feature in ('price_reversal','steady_return_fraction'):
                spec=base.model_copy(update={'feature':feature})
                with pytest.raises(ValueError,match='explicit hypothesis'):
                    await registry.prepare(conn,settings,spec)
                idea=registry.load_idea(Path('config')).model_copy(update={'mechanism_key':feature+'_explanation','feature_family':feature})
                path=tmp_path/(feature+'.json');path.write_text(idea.model_dump_json())
                await registry.prepare(conn,settings,spec,idea_file=path)
            rows=await (await conn.execute('SELECT family_key FROM research_round_trial')).fetchall()
            assert len(rows)==3 and {r['family_key'] for r in rows}=={review['conservative_lineage']}
            for feature in review['primitives']:
                value=await (await conn.execute('SELECT research_reviewed_signal_lineage(%s) AS family',(feature,))).fetchone()
                assert value['family']==review['conservative_lineage']
            assert (await (await conn.execute("SELECT research_reviewed_signal_lineage('unreviewed') AS family")).fetchone())['family'] is None
            recipe=Path('deploy/restore-check.sh').read_text()
            begin=recipe.index('  -- shared_research_rounds_restore_v1_begin')
            end=recipe.index('  -- shared_research_rounds_restore_v1_end',begin)
            await conn.execute('DO $$ BEGIN\n'+recipe[begin:end]+'END $$;')


def test_full_cohort_signal_trace_contains_only_causal_scores():
    from peritus.engine.replay import evaluate
    from peritus.engine.money import account_scope
    from test_replay import specification,rounds as replay_rounds
    from peritus.engine.screen import clock
    rows=replay_rounds(minutes=70);events=[]
    spec=specification(feature='price_reversal',lookback_minutes=15,warmup_minutes=30)
    with account_scope('USDC'):
        evaluate(rows,spec,events.append)
    event=next(value for value in events if value.get('type')=='formation' and value['status']=='formed')
    formed=form_decision([index_round(row) for row in rows],clock(event['decision_at']),spec)
    assert event['cohort_signal']=={'version':'causal_cohort_signal_v1',
        'scores':[{'mint':point['mint'],'score':point['score']} for point in formed['cohort']]}
    assert len(event['cohort_signal']['scores'])>spec.top_n
    assert all('cohort_signal' not in value for value in events if value.get('type')=='decision')


def test_preflight_refuses_missing_reviewed_primitive_contract(database):
    from peritus.operations.boundary import database_checks
    from test_capture_boundary import ROLE,install_grants
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
        install_grants(conn,'peritus_agent')
        assert database_checks(conn,{'peritus_agent':ROLE})['peritus_agent']['passed']
        conn.execute('DROP FUNCTION research_reviewed_signal_lineage(text)')
        assert not database_checks(conn,{'peritus_agent':ROLE})['peritus_agent']['passed']


@pytest.mark.parametrize('feature',['price_reversal','steady_return_fraction'])
def test_new_reviewed_primitive_is_identical_in_real_sandbox_and_remains_unqualified(tmp_path,feature):
    from test_replay import bundle
    from peritus.engine.replay import run
    from peritus.research.files import write_json
    from peritus.research.sandbox import command
    source=tmp_path/'input';spec,manifest=bundle(source)
    spec=spec.model_copy(update={'feature':feature});write_json(source/'spec.json',spec.model_dump())
    direct=tmp_path/'direct';sandbox=tmp_path/'sandbox';direct.mkdir();sandbox.mkdir()
    report=run(source,direct)
    done=subprocess.run(command(Path.cwd(),source,sandbox,'peritus.engine.replay'),capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):
        assert (direct/name).read_bytes()==(sandbox/name).read_bytes()
    assert report['config_hash']==spec.digest and report['dataset_hash']==manifest['dataset_hash']
    assert report['qualification_eligible'] is False and report['trading_authorized'] is False
    assert report['execution_pnl'] is None
