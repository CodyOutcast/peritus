"""One development privacy predicate; consumed originals never become untouched."""
from datetime import timedelta
from pathlib import Path
import subprocess
import uuid
import json

import psycopg
import pytest

from peritus.db import make_pool
from peritus.research import registry,similarity
from peritus.research.finalists import abandon,disclose
from peritus.research.policy import load_policy
from peritus.research.spec import ReplaySpec
from test_private_evaluation import local_settings,private_settings,past_commitment
from test_research_rounds import batch,trial
from test_research_similarity import START,original


async def reservation(conn,identity,stage):
    """Owner-seeded negative collision, not acceptance of a financial gate."""
    assert conn.info.dbname=='peritus_test'
    table='validation_commitment' if stage=='validation' else 'finalist_commitment'
    guard=table+'_guard';coverage='validation_observed_coverage' if stage=='validation' else 'finalist_observed_coverage'
    await conn.execute('ALTER TABLE '+table+' DISABLE TRIGGER '+guard)
    await conn.execute('ALTER TABLE '+table+' DISABLE TRIGGER '+coverage)
    commitment=uuid.uuid4()
    await conn.execute('''INSERT INTO '''+table+'''(id,batch_id,variant_id,source_run_id,config_hash,source_hash,
        policy_hash,relative_path,begins_at,ends_at,committed_at)
        SELECT %s,r.batch_id,r.variant_id,r.id,r.config_hash,r.source_hash,b.policy_hash,%s,%s,%s,%s
        FROM research_run r JOIN research_batch b ON b.id=r.batch_id WHERE r.id=%s''',
        (commitment,'fixture/'+str(commitment)+'/source.tar.gz',START,START+timedelta(days=7),START-timedelta(days=1),identity))
    await conn.execute('ALTER TABLE '+table+' ENABLE TRIGGER '+guard)
    await conn.execute('ALTER TABLE '+table+' ENABLE TRIGGER '+coverage)
    return commitment


@pytest.mark.asyncio
@pytest.mark.parametrize('stage',['validation','holdout'])
async def test_reserved_period_blocks_all_development_until_explicit_full_consumption(settings,stage):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,_=await original(conn,settings)
            linked=await batch(conn,tag='related',start=START.date())
            spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text()).model_copy(update={'top_n':2})
            commitment=await reservation(conn,identity,stage)
            assert not (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',(START,START+timedelta(days=2)))).fetchone())['clear']
            with pytest.raises(psycopg.errors.RaiseException,match='reserved finalist holdout or validation'):
                async with conn.transaction():await disclose(conn,START,START+timedelta(days=2))
            with pytest.raises(psycopg.errors.RaiseException,match='original batch'):
                async with conn.transaction():await trial(conn,linked,0,spec=spec)
            await abandon(conn,commitment,stage=stage)
            assert (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',(START,START+timedelta(days=2)))).fetchone())['clear']
            await disclose(conn,START,START+timedelta(days=2))
            await trial(conn,linked,0,spec=spec)
            result=await similarity.compare_published(conn,settings,identity,identity)
            assert result['state']=='substantial_redundancy' and not result['fresh_family_allowance']
            column='validation_id' if stage=='validation' else 'commitment_id'
            rows=await (await conn.execute('SELECT * FROM research_disclosure WHERE '+column+'=%s',(commitment,))).fetchall()
            assert len(rows)==1 and rows[0]['ends_at']==START+timedelta(days=7)
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==2
            # Original consumption is permanent even though the period is now
            # available for known development rather than private evaluation.
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                async with conn.transaction():await conn.execute('DELETE FROM research_disclosure WHERE '+column+'=%s',(commitment,))


@pytest.mark.asyncio
async def test_old_plan_only_fixed_calendar_does_not_reserve_an_unfrozen_financial_source(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            idea=registry.load_idea(Path('config')).model_copy(update={'mechanism_key':'old fixed plan without any source freeze'})
            identity=await registry.register_idea(conn,idea)
            old=await registry.create_batch(conn,identity,(START-timedelta(days=14)).date(),load_policy(),
                START-timedelta(days=21),calendar_version='fixed_v1')
            assert old['scope']=='plan_only' and old['validation_end']<START+timedelta(days=14)
            assert (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',(START,START+timedelta(days=14)))).fetchone())['clear']
            await original(conn,settings)
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_consumed_period_and_shared_development_authority_survive_actual_dump_restore(settings,tmp_path):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,_=await original(conn,settings);commitment=await reservation(conn,identity,'validation')
            await abandon(conn,commitment,stage='validation')
            original_row=await (await conn.execute('SELECT * FROM research_disclosure WHERE validation_id=%s',(commitment,))).fetchone()
    dump=tmp_path/'disclosure.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert await (await conn.execute('SELECT * FROM research_disclosure WHERE validation_id=%s',(commitment,))).fetchone()==original_row
            await disclose(conn,START,START+timedelta(days=2))
            assert (await similarity.compare_published(conn,settings,identity,identity))['state']=='substantial_redundancy'


@pytest.mark.asyncio
async def test_actual_private_publication_consumes_window_without_erasing_its_original_reservation(private_settings):
    from peritus.research.evaluate import evaluate
    facts=await past_commitment(private_settings,stage='validation')
    async with make_pool(private_settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert not (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',
                (facts['begins_at'],facts['ends_at']))).fetchone())['clear']
    result=await evaluate(private_settings,facts['commitment_id'],stage='validation')
    assert result['outcome']=='insufficient_evidence'
    report=json.loads((private_settings.data_dir/'research/evaluations'/result['run_id']/'report.json').read_text())
    assert report['qualification_eligible'] is False and report['trading_authorized'] is False
    async with make_pool(private_settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',
                (facts['begins_at'],facts['ends_at']))).fetchone())['clear']
            await disclose(conn,facts['begins_at'],facts['ends_at'])
            disclosure=await (await conn.execute("SELECT * FROM research_disclosure WHERE validation_id=%s AND kind='released_evaluation'",
                (facts['commitment_id'],))).fetchone()
            assert disclosure and disclosure['begins_at']==facts['begins_at'] and disclosure['ends_at']==facts['ends_at']
            assert (await (await conn.execute('SELECT count(*) AS n FROM validation_commitment WHERE id=%s',
                (facts['commitment_id'],))).fetchone())['n']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('trigger',['research_disclosure_guard','research_disclosure_permanent'])
async def test_shared_preflight_guard_refuses_missing_development_privacy_or_permanence(settings,trigger):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert conn.info.dbname=='peritus_test'
            assert (await (await conn.execute('SELECT research_round_guards_intact() AS intact')).fetchone())['intact']
            await conn.execute('ALTER TABLE research_disclosure DISABLE TRIGGER '+trigger)
            assert not (await (await conn.execute('SELECT research_round_guards_intact() AS intact')).fetchone())['intact']
            await conn.execute('ALTER TABLE research_disclosure ENABLE TRIGGER '+trigger)
