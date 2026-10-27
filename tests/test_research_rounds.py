"""Prospective shared allowance mechanics; isolated labels, no real research."""
import asyncio
from datetime import datetime,timedelta,timezone
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import registry
from peritus.research.policy import load_policy
from peritus.research.spec import ScreenSpec
from test_capture_boundary import ROLE,install_grants

SPEC=ScreenSpec.model_validate_json(Path('config/research/momentum_screen.json').read_text())
START=datetime.now(timezone.utc).date()-timedelta(days=28)


async def batch(conn,*,tag='first',start=START,policy=None):
    idea=registry.load_idea(Path('config')).model_copy(update={'title':'Declared '+tag+' mechanism','mechanism_key':tag+'_causal_explanation','feature_family':tag+'_family'})
    identity=await registry.register_idea(conn,idea)
    return await registry.create_batch(conn,identity,start,policy or load_policy())


async def trial(conn,batch,n,*,spec=None):
    value=spec or SPEC.model_copy(update={'lookback_minutes':10+n})
    identity=await registry.register_variant(conn,batch['idea_id'],value.model_dump(),value.digest)
    await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(batch['id'],identity))
    return identity


@pytest.mark.asyncio
async def test_ten_configurations_shared_across_all_families_screens_failures_and_retry_ids(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a=await batch(conn);b=await batch(conn,tag='second')
            variants=[await trial(conn,a,n) for n in range(5)]
            variants += [await trial(conn,b,n) for n in range(5,10)]
            rounds=await (await conn.execute('SELECT * FROM research_round')).fetchall();assert len(rounds)==1
            original=rounds[0];assert original['maximum_trials']==10
            assert original['manifest']['plan']['screens_and_failures_count']
            assert original['manifest']['plan']['mandatory_references_and_coarse_neighbors_count']
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==10
            assert not original['manifest']['trading_authorized']
            # Original binding recovery is independent of new source/task IDs.
            assert (await (await conn.execute('SELECT reserve_research_round_trial(%s,%s) AS id',(a['id'],variants[0]))).fetchone())['id']==original['id']
        with pytest.raises(psycopg.errors.RaiseException,match='round allowance exhausted'):
            async with pool.connection() as conn:await trial(conn,b,10)
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==10


@pytest.mark.asyncio
async def test_last_shared_slot_serializes_across_different_batches_and_preserves_originals(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a=await batch(conn);b=await batch(conn,tag='second')
            for n in range(9):await trial(conn,a,n)
        async def reserve(owner,n):
            async with pool.connection() as conn:return await trial(conn,owner,n)
        results=await asyncio.gather(reserve(a,9),reserve(b,10),return_exceptions=True)
        assert sum(isinstance(r,psycopg.errors.RaiseException) for r in results)==1
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==10


@pytest.mark.asyncio
async def test_cosmetic_parameters_or_new_family_names_cannot_create_a_duplicate_calculation(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a=await batch(conn);original=await trial(conn,a,0)
        for field,value in [('name','renamed_numeric_program'),('mechanism','A differently worded narrative has exactly the same reviewed calculation.'),
            ('falsifier','Different words do not alter the frozen calculation or original evidence.'),('maximum_trials',9)]:
            with pytest.raises(psycopg.errors.RaiseException,match='Reuse original calculation variant'):
                async with pool.connection() as conn:
                    await trial(conn,a,0,spec=SPEC.model_copy(update={'lookback_minutes':10,field:value}))
        async with pool.connection() as conn:b=await batch(conn,tag='renamed')
        with pytest.raises(psycopg.errors.RaiseException,match='Reuse original calculation variant'):
            async with pool.connection() as conn:await trial(conn,b,0)
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT variant_id FROM research_round_trial')).fetchone();assert row['variant_id']==original
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_stricter_original_family_allowance_survives_new_labels_and_wider_declared_variant(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a=await batch(conn);b=await batch(conn,tag='another')
            await trial(conn,a,0,spec=SPEC.model_copy(update={'maximum_trials':2}))
            await trial(conn,b,1)
        with pytest.raises(psycopg.errors.RaiseException,match='Original family allowance exhausted'):
            async with pool.connection() as conn:await trial(conn,b,2)
        async with pool.connection() as conn:
            status=(await (await conn.execute('SELECT research_round_status() AS value')).fetchone())['value']
            assert status['remaining']==8 and status['families']==[{'family':'reviewed_price_momentum_v1',
                'maximum_trials':2,'used':2,'remaining':0}]


@pytest.mark.asyncio
async def test_new_round_requires_global_weekly_step_and_actual_new_accepted_data_not_exhaustion(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:a=await batch(conn);await trial(conn,a,0)
        for step,reason in [(1,'seven-day step'),(7,'genuinely new audited')]:
            with pytest.raises(psycopg.errors.RaiseException,match=reason):
                async with pool.connection() as conn:
                    b=await batch(conn,tag='new_'+str(step),start=START+timedelta(days=step));await trial(conn,b,1)
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_actual_approved_readiness_allows_next_window_but_source_change_does_not_reset_same_window(settings):
    from test_research_graph import admitted
    from peritus.operations.research_control import identities
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:a=await batch(conn);await trial(conn,a,0)
    settings=await admitted(settings);source,auditor=identities(Path.cwd())
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('SELECT research_approve_source(%s,%s,%s,0)',(uuid.uuid4(),source,auditor))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            current=await batch(conn,tag='next',start=datetime.now(timezone.utc).date()-timedelta(days=14))
            await trial(conn,current,1)
            rows=await (await conn.execute('SELECT * FROM research_round ORDER BY starts_at')).fetchall()
            assert len(rows)==2 and rows[0]['id']!=rows[1]['id']
            assert rows[1]['starts_at']-rows[0]['starts_at']>=timedelta(days=7)
            # Same data window under another policy cannot create a new quota.
            other=await batch(conn,tag='new_policy',start=current['starts_at'].date(),policy=load_policy().model_copy(update={'maximum_trials':9}))
        with pytest.raises(psycopg.errors.RaiseException,match='original batch'):
            async with pool.connection() as conn:await trial(conn,other,2)
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round')).fetchone())['n']==2


@pytest.mark.asyncio
async def test_round_dump_restore_and_owner_write_denials_keep_exact_bindings(settings,tmp_path):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            b=await batch(conn);identity=await trial(conn,b,0)
            original=await (await conn.execute('SELECT reserve_research_round_trial(%s,%s) AS id',(b['id'],identity))).fetchone()
    dump=tmp_path/'rounds.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT reserve_research_round_trial(%s,%s) AS id',(b['id'],identity)).fetchone()==original
        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- shared_research_rounds_restore_v1_begin');end=recipe.index('  -- shared_research_rounds_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        with conn.transaction():
            conn.execute('ALTER TABLE research_round_trial DISABLE TRIGGER research_round_trial_guard')
            with pytest.raises(psycopg.errors.RaiseException,match='round guards missing'):
                with conn.transaction():conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
            conn.execute('ALTER TABLE research_round_trial ENABLE TRIGGER research_round_trial_guard')
        for query in ('DELETE FROM research_round_trial','UPDATE research_round SET maximum_trials=10','TRUNCATE research_round CASCADE'):
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                with conn.transaction():conn.execute(query)


@pytest.mark.asyncio
async def test_old_immutable_trial_can_bind_prospectively_and_unbound_new_compute_is_refused(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            b=await batch(conn)
            assert conn.info.dbname=='peritus_test'
            # Model one pre082 immutable original without changing its rows.
            await conn.execute('ALTER TABLE strategy_trial DISABLE TRIGGER shared_research_trial')
            identity=await trial(conn,b,0)
            await conn.execute('ALTER TABLE strategy_trial ENABLE TRIGGER shared_research_trial')
            old=await (await conn.execute('SELECT * FROM strategy_trial')).fetchone()
        spec=SPEC.model_copy(update={'lookback_minutes':10});run_id=uuid.uuid4()
        query="""INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,source_hash,dataset_hash,
          relative_path,config,variant_id,batch_id) VALUES(%s,%s,'factor_screen','running',%s,%s,%s,%s,%s,%s,%s,%s)"""
        values=(run_id,'a'*64,spec.name,spec.digest,'b'*64,'c'*64,'research/runs/'+str(run_id),Jsonb(spec.model_dump()),identity,b['id'])
        with pytest.raises(psycopg.errors.RaiseException,match='permanent shared round'):
            async with pool.connection() as conn:await conn.execute(query,values)
        async with pool.connection() as conn:
            await conn.execute('SELECT reserve_research_round_trial(%s,%s)',(b['id'],identity))
            assert (await (await conn.execute('SELECT * FROM strategy_trial')).fetchone())==old
            await conn.execute(query,values)
            await conn.execute("UPDATE research_run SET state='technical_failure',error_type='InjectedFixture',finished_at=clock_timestamp() WHERE id=%s",(run_id,))
            assert (await (await conn.execute('SELECT research_round_status() AS value')).fetchone())['value']['used']==1


@pytest.mark.asyncio
async def test_later_protected_commitment_in_other_calendar_refuses_new_shared_trial(settings):
    from test_finalists import evidence,insert
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings)
            assert conn.info.dbname=='peritus_test'
            # Owner-seeded future protected calendar only; no fabricated gate
            # acceptance. Exercise actual global exclusion of new reservations.
            await conn.execute('ALTER TABLE finalist_commitment DISABLE TRIGGER USER')
            begin=facts['batch']['starts_at']+timedelta(days=2)
            await insert(conn,facts,begins_at=begin,ends_at=begin+timedelta(days=3))
            await conn.execute('ALTER TABLE finalist_commitment ENABLE TRIGGER USER')
        with pytest.raises(psycopg.errors.RaiseException,match='original batch'):
            async with pool.connection() as conn:await trial(conn,facts['batch'],99)


def test_authenticated_round_status_is_aggregate_and_separate_from_data_or_financial_readiness(client):
    from test_auth import login
    login(client);response=client.get('/api/status');assert response.status_code==200
    value=response.json()['research_round'];assert value['used']==0 and value['remaining']==10
    assert value['scope']=='no_declared_round' and value['data_readiness_is_separate'] and not value['trading_authorized']
    assert 'hypothesis' not in str(value) and client.get('/research').status_code==200


@pytest.mark.asyncio
async def test_missing_shared_guards_refuse_reservation_and_fail_boundary_preflight(settings):
    from peritus.operations.boundary import database_checks
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:b=await batch(conn);await trial(conn,b,0)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_agent')
        assert database_checks(conn,{'peritus_agent':ROLE})['peritus_agent']['passed']
        conn.execute('ALTER TABLE research_round_trial DISABLE TRIGGER research_round_trial_guard')
        assert not database_checks(conn,{'peritus_agent':ROLE})['peritus_agent']['shared_research_round_guards']
        conn.commit()
    with pytest.raises(psycopg.errors.RaiseException,match='Shared round guards missing'):
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:await trial(conn,b,1)


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_model','peritus_collector','peritus_check'])
def test_untrusted_roles_cannot_reset_or_reserve_shared_allowance_even_after_stale_grants(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT ALL ON research_round,research_round_trial TO {ROLE}')
        conn.execute(f'GRANT EXECUTE ON FUNCTION reserve_research_round_trial(uuid,uuid) TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        assert conn.execute('SELECT research_round_guards_intact()').fetchone()==(True,)
        for query in ('SELECT * FROM research_round_trial','UPDATE research_round SET maximum_trials=10','SELECT reserve_research_round_trial(gen_random_uuid(),gen_random_uuid())'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(query)
