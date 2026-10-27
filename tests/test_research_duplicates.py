"""Original configuration reuse is mechanical, never evidence of novelty/alpha."""
import asyncio
from datetime import datetime,timedelta,timezone
from pathlib import Path
import uuid
import subprocess

import psycopg
import pytest

from peritus.db import make_pool
from peritus.research import registry,tools
from peritus.research.spec import ScreenSpec,ReplaySpec
from peritus.research.tool_contracts import TOOL_REQUEST
from peritus.research.files import canonical
from test_research_tools import registration
from test_capture_boundary import ROLE,install_grants

SPEC=ScreenSpec.model_validate_json(Path('config/research/momentum_screen.json').read_text())


def alias(path,tag):
    idea=registry.load_idea(Path('config')).model_copy(update={'title':'A cosmetic '+tag+' title',
        'mechanism_key':tag+'_same_reviewed_math','feature_family':tag+'_claimed_family'})
    path.write_text(idea.model_dump_json());return path


@pytest.mark.asyncio
async def test_cosmetic_calculation_and_family_reuse_original_without_new_registry_or_budget(settings,tmp_path):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original=await registry.prepare(conn,settings,SPEC)
            changed=SPEC.model_copy(update={'name':'a_new_model_label','mechanism':'A distinct story does not alter this exact frozen numerical calculation.',
                'falsifier':'The original falsifier and numeric inputs remain the tested original.', 'maximum_trials':9})
            reused=await registry.prepare(conn,settings,changed,alias(tmp_path/'alias.json','renamed'))
            assert original==reused
            assert await registry.original_spec(conn,reused,changed)==SPEC
            for table in ('alpha_idea','strategy_variant','research_batch','strategy_trial','research_round','research_round_trial'):
                assert (await (await conn.execute('SELECT count(*) AS n FROM '+table)).fetchone())['n']==1


@pytest.mark.asyncio
async def test_different_numeric_configuration_still_counts_and_keeps_the_original_family(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original=await registry.prepare(conn,settings,SPEC)
            changed=await registry.prepare(conn,settings,SPEC.model_copy(update={'top_n':1 if SPEC.top_n!=1 else 2}))
            assert changed['variant_id']!=original['variant_id']
            rows=await (await conn.execute('SELECT family_key FROM research_round_trial')).fetchall()
            assert len(rows)==2 and {r['family_key'] for r in rows}=={'reviewed_price_momentum_v1'}


@pytest.mark.asyncio
async def test_concurrent_cosmetic_and_family_aliases_choose_one_original_configuration(settings,tmp_path):
    now=datetime.now(timezone.utc)
    paths=[alias(tmp_path/(tag+'.json'),tag) for tag in ('first','second')]
    async with make_pool(settings.database_dsn) as pool:
        async def reserve(index):
            async with pool.connection() as conn:
                return await registry.prepare(conn,settings,SPEC.model_copy(update={'name':'label_'+str(index)}),paths[index],now)
        values=await asyncio.gather(reserve(0),reserve(1))
        assert values[0]==values[1]
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_batch')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_typed_registration_returns_original_configuration_and_hash_after_alias(settings,tmp_path):
    request=registration();typed=TOOL_REQUEST.validate_json(canonical(request),strict=True)
    spec=tools.configuration(settings,typed)
    named=spec.model_copy(update={'name':'original_explicit_name','mechanism':'A reviewed explicit original mechanism with the same actual configuration.'})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original=await registry.prepare(conn,settings,named,alias(tmp_path/'original.json','original'))
        reply=await tools.call(pool,settings,uuid.uuid4(),request)
        assert reply['data']['variant_id']==str(original['variant_id'])
        assert reply['data']['configuration']==named.model_dump() and reply['data']['config_hash']==named.digest
        again=await tools.call(pool,settings,uuid.uuid4(),request)
        assert again['data']==reply['data']
        submit={'action':'submit_run','variant_id':reply['data']['variant_id'],'batch_id':reply['data']['batch_id']}
        first_job=await tools.call(pool,settings,uuid.uuid4(),submit)
        second_job=await tools.call(pool,settings,uuid.uuid4(),submit)
        assert first_job['data']['job_id']==second_job['data']['job_id']
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_actual_evaluator_grants_allow_canonical_lookup_and_original_reuse(settings):
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
        install_grants(conn,'peritus_evaluator')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await conn.execute('SET LOCAL ROLE '+ROLE)
            first=await registry.prepare(conn,settings,SPEC)
            second=await registry.prepare(conn,settings,SPEC.model_copy(update={'mechanism':'A changed narrative keeps the exact same reviewed configuration and inputs.'}))
            assert first==second


@pytest.mark.asyncio
async def test_canonical_reuse_after_actual_dump_restore_keeps_original_registry_and_budget(settings,tmp_path):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:original=await registry.prepare(conn,settings,SPEC)
    dump=tmp_path/'duplicates.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            reused=await registry.prepare(conn,settings,SPEC.model_copy(update={'name':'a_restored_alias'}),alias(tmp_path/'alias.json','restored'))
            assert reused==original and await registry.original_spec(conn,reused,SPEC)==SPEC
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_new_actual_admitted_window_links_evidence_to_original_variant_instead_of_new_names(settings,tmp_path):
    from test_research_graph import admitted
    from peritus.operations.research_control import identities
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original=await registry.prepare(conn,settings,spec,now=datetime.now(timezone.utc)-timedelta(days=29))
    settings=await admitted(settings);source,auditor=identities(Path.cwd())
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('SELECT research_approve_source(%s,%s,%s,0)',(uuid.uuid4(),source,auditor))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            changed=spec.model_copy(update={'name':'same_math_on_new_data','mechanism':'New admitted observations test the original reviewed calculation without a fresh variant.'})
            current=await registry.prepare(conn,settings,changed,alias(tmp_path/'new.json','newdata'))
            assert current['variant_id']==original['variant_id'] and current['idea_id']==original['idea_id']
            assert current['batch_id']!=original['batch_id']
            assert await registry.original_spec(conn,current,changed)==spec
            for table,count in [('alpha_idea',1),('strategy_variant',1),('research_batch',2),('research_round',2),('research_round_trial',2)]:
                assert (await (await conn.execute('SELECT count(*) AS n FROM '+table)).fetchone())['n']==count
