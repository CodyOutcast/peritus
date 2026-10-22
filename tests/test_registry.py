import asyncio
from dataclasses import replace
from datetime import date,datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research.policy import load_policy
from peritus.research.registry import load_idea,register_idea,register_variant,create_batch,prepare,library
from peritus.research.selection import Candidate,eligible,choose
from peritus.research.spec import ScreenSpec

NOW=datetime(2026,10,20,12,tzinfo=timezone.utc)
SPEC=ScreenSpec.model_validate_json(Path('config/research/momentum_screen.json').read_text())


@pytest.mark.asyncio
async def test_idea_dedup_ignores_cosmetic_names_but_preserves_original_mechanism_and_parameter_variants(settings):
    idea=load_idea(Path('config'))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            first=await register_idea(conn,idea)
            second=await register_idea(conn,idea.model_copy(update={'title':'Changed title','mechanism_key':'LIQUIDITY--AGE CONDITIONED MOMENTUM'}))
            assert first==second
            a=await register_variant(conn,first,SPEC.model_dump(),SPEC.digest)
            changed=SPEC.model_copy(update={'top_n':5})
            b=await register_variant(conn,first,changed.model_dump(),changed.digest)
            assert a!=b
            row=await (await conn.execute('SELECT * FROM alpha_idea')).fetchone()
            assert row['title']==idea.title
        for sql in ("DELETE FROM alpha_idea","UPDATE strategy_variant SET legacy=true","TRUNCATE alpha_idea CASCADE"):
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                async with pool.connection() as conn:await conn.execute(sql)


@pytest.mark.asyncio
async def test_prepare_reserves_trials_before_compute_and_calendar_cannot_reset_allowance(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            one=await prepare(conn,settings,SPEC,now=NOW)
            two=await prepare(conn,settings,SPEC,now=NOW)
            assert one==two
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
            plan=await (await conn.execute('SELECT * FROM research_batch')).fetchone()
            assert plan['scope']=='plan_only'
            start=plan['starts_at'].date()
        with pytest.raises(ValueError,match='weekly step'):
            async with pool.connection() as conn:
                await create_batch(conn,one['idea_id'],start+timedelta(days=1),load_policy(),NOW)
        async with pool.connection() as conn:
            newer=await create_batch(conn,one['idea_id'],start+timedelta(days=7),load_policy(),NOW)
            assert newer['validation_end']>=plan['holdout_end']
        with pytest.raises(ValueError,match='future'):
            async with pool.connection() as conn:
                await create_batch(conn,one['idea_id'],date(2026,8,1),load_policy(),NOW,calendar_version='fixed_v1')


@pytest.mark.asyncio
async def test_database_trial_budget_serializes_concurrent_last_slot_reservations(settings):
    policy=load_policy().model_copy(update={'maximum_trials':2})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            idea=await register_idea(conn,load_idea(Path('config')))
            batch=await create_batch(conn,idea,date(2026,10,21),policy,NOW)
            variants=[]
            for n in [1,2,3]:
                spec=SPEC.model_copy(update={'top_n':n})
                variants.append(await register_variant(conn,idea,spec.model_dump(),spec.digest))
            await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(batch['id'],variants[0]))
        async def reserve(variant):
            async with pool.connection() as conn:
                await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(batch['id'],variant))
        results=await asyncio.gather(reserve(variants[1]),reserve(variants[2]),return_exceptions=True)
        assert sum(isinstance(x,psycopg.errors.RaiseException) for x in results)==1
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==2


@pytest.mark.asyncio
async def test_screen_cannot_qualify_strategy_and_completed_evidence_is_immutable(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            registration=await prepare(conn,settings,SPEC,now=NOW)
            identity=uuid.uuid4()
            await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,outcome,search_family,config_hash,
                source_hash,dataset_hash,relative_path,config,summary,variant_id,batch_id)
                VALUES(%s,%s,'factor_screen','completed','exploratory_only','fixture',%s,%s,%s,%s,%s,%s,%s,%s)''',
                (identity,'a'*64,SPEC.digest,'b'*64,'c'*64,'research/runs/'+str(identity),Jsonb(SPEC.model_dump()),
                 Jsonb({'qualified':True,'net_pnl':999999}),registration['variant_id'],registration['batch_id']))
            assert (await library(conn))[0]['eligibility']=='research_only'
        with pytest.raises(psycopg.errors.RaiseException,match='immutable'):
            async with pool.connection() as conn:await conn.execute("UPDATE research_run SET summary='{}' WHERE id=%s",(identity,))
        with pytest.raises(psycopg.errors.CheckViolation):
            async with pool.connection() as conn:await conn.execute("INSERT INTO strategy_variant(id,idea_id,config_hash,config) VALUES(%s,%s,%s,'{}')",(uuid.uuid4(),registration['idea_id'],'d'*64))


def candidate(identity='a',score=.05,short=.01):
    return Candidate(identity,True,NOW,NOW,'a'*64,'b'*64,100,20,score,short,.01,.05,.001,sqn_7d=score*60,positive_trade_day_fraction=.8,account_currency='SOL')


def test_weekly_replacement_hurdle_recent_confirmation_and_immediate_failure_stop():
    policy=load_policy();a=candidate();b=candidate('b',.06,.02)
    assert choose([a,b],'a',NOW,policy)['action']=='keep'
    b=replace(b,stress_net_return_7d=.08,sqn_7d=4.8)
    decision=choose([a,b],'a',NOW,policy)
    assert decision['action']=='propose_switch' and decision['candidate']=='b' and not decision['activation']
    assert choose([a,replace(b,net_return_3d=.005)],'a',NOW,policy)['action']=='keep'
    assert choose([a,b],'a',NOW,policy,weekly_review=False)['action']=='keep'
    assert choose([replace(a,qualified=False),b],'a',NOW,policy,weekly_review=False)['action']=='stop_entries'
    assert choose([a,replace(b,comparison_hash='c'*64)],'a',NOW,policy)['reason']=='incomparable_evidence'


@pytest.mark.parametrize('override',[{'checked_at':NOW-timedelta(hours=37)}, {'evidence_end':NOW+timedelta(seconds=1)},
    {'round_trips':49},{'mints':9},{'net_return_3d':0},{'stress_net_return_7d':float('nan')},
    {'maximum_drawdown':.06},{'switching_cost_return':-.01}])
def test_unqualified_stale_sparse_or_invalid_evidence_cannot_enter_ready_list(override):
    assert not eligible(replace(candidate(),**override),NOW,load_policy())
