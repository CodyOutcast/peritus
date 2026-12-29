"""Source-only maintenance cannot rearm paid work on exhausted unchanged facts."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.operations.integrity import auditor_hash
from peritus.research import graph,graph_spec,registry
from peritus.research.job_fence import singleton
from test_research_graph import admitted
from test_research_rounds import batch,trial,SPEC
from test_capture_boundary import ROLE,install_grants


class ReachedNewWork(Exception):pass


class Forbidden:
    async def call(self,*args,**kwargs):raise ReachedNewWork('No provider or tool submission was made')
    async def complete(self,*args,**kwargs):raise ReachedNewWork('No provider or tool submission was made')


async def seed_terminal(settings,revision):
    async with singleton(settings.database_dsn) as guard:
        idea=await registry.register_idea(guard.connection,registry.load_idea(Path('config')))
        source=graph_spec.identity(Path.cwd());task=str(uuid.uuid4())
        manifest={'version':graph_spec.VERSION,'source_hash':source,'idea_id':str(idea),'maximum_decisions':8,
            'auditor_hash':auditor_hash(Path.cwd()),'trading_authorized':False,'qualification_eligible':False,
            'context':{'revision':revision,'planning_round_allowance':{'remaining':0}}}
        await guard.execute('''INSERT INTO research_graph_task(id,idea_id,source_hash,input_hash,manifest,owner_pid)
            VALUES(%s,%s,%s,%s,%s,pg_backend_pid())''',(task,idea,source,uuid.uuid4().hex*2,Jsonb(manifest)))
        await guard.execute("UPDATE research_graph_task SET state='failed',result=%s WHERE id=%s",
            (Jsonb({'scope':'untrusted_research_task','trading_authorized':False,'qualification_eligible':False}),task))


@pytest.mark.asyncio
@pytest.mark.parametrize('case',['exhausted_same_facts','capacity_remaining','new_original_facts','eligible_next_scope'])
async def test_exact_frontier_waits_before_tools_but_preserves_new_work(settings,case):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            b=await batch(conn,start=datetime.now(timezone.utc).date()-timedelta(days=14))
            for n in range(9 if case=='capacity_remaining' else 10):await trial(conn,b,n)
            revision=(await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']
        await seed_terminal(settings,revision)
        if case=='eligible_next_scope':
            async with pool.connection() as conn:
                # A labelled new availability projection changes the original
                # frontier revision. It grants no trial or financial evidence.
                await conn.execute("""CREATE OR REPLACE FUNCTION research_next_development_scope() RETURNS jsonb
                    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
                    SELECT '{"begins_at":"2026-01-01T00:00:00Z","ends_at":"2026-01-15T00:00:00Z"}'::jsonb $$""")
        if case=='new_original_facts':
            async with pool.connection() as conn:
                value=SPEC.model_copy(update={'lookback_minutes':35})
                await registry.register_variant(conn,b['idea_id'],value.model_dump(),value.digest)
        async with pool.connection() as conn:
            before=await (await conn.execute('''SELECT (SELECT count(*) FROM research_graph_task) AS tasks,
                (SELECT count(*) FROM research_round_trial) AS trials,(SELECT count(*) FROM llm_request) AS paid''')).fetchone()
        if case=='exhausted_same_facts':
            for _ in range(2):
                reply=await graph.step(settings,tools=Forbidden(),inference=Forbidden())
                assert reply['reason']=='exhausted_round_unchanged_evidence' and reply['state']=='waiting'
            with psycopg.connect(settings.database_dsn) as conn:
                conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
                install_grants(conn,'peritus_agent')
            scoped=settings.model_copy(update={'database_dsn':settings.database_dsn+" options='-c role="+ROLE+"'"})
            assert (await graph.step(scoped,tools=Forbidden(),inference=Forbidden()))['reason']=='exhausted_round_unchanged_evidence'
        else:
            with pytest.raises(ReachedNewWork):await graph.step(settings,tools=Forbidden(),inference=Forbidden())
        async with pool.connection() as conn:
            after=await (await conn.execute('''SELECT (SELECT count(*) FROM research_graph_task) AS tasks,
                (SELECT count(*) FROM research_round_trial) AS trials,(SELECT count(*) FROM llm_request) AS paid''')).fetchone()
        assert after==before


async def seed_processed(settings,revision,*,source,planning_hash,reason,state='completed'):
    from peritus.research import tools
    async with singleton(settings.database_dsn) as guard:
        idea=await registry.register_idea(guard.connection,registry.load_idea(Path('config')))
        original=graph_spec.identity(settings.config_file.parent.parent)
        await guard.execute('UPDATE control SET research_engineering_hash=%s',(source,))
        task=str(uuid.uuid4())
        context={'revision':revision,'planning_round_allowance':{'remaining':1}}
        if planning_hash is not None:context['planning_contract_hash']=planning_hash
        manifest={'version':graph_spec.VERSION,'source_hash':source,'idea_id':str(idea),'maximum_decisions':8,
            'auditor_hash':auditor_hash(Path.cwd()),'trading_authorized':False,'qualification_eligible':False,
            'context':context}
        await guard.execute("""INSERT INTO research_graph_task(id,idea_id,source_hash,input_hash,manifest,owner_pid)
            VALUES(%s,%s,%s,%s,%s,pg_backend_pid())""",(task,idea,source,uuid.uuid4().hex*2,Jsonb(manifest)))
        result={'reason':reason,'scope':'untrusted_research_task','trading_authorized':False,
            'qualification_eligible':False}
        if state=='completed':
            async with make_pool(settings.database_dsn) as pool:
                reply=await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(idea),
                    'kind':'finding','text':'Labeled fixture terminal conclusion; no research evidence.'},cycle_id=task)
            result['note_id']=reply['data']['note_id']
        await guard.execute("UPDATE research_graph_task SET state=%s,result=%s WHERE id=%s",
            (state,Jsonb(result),task))
        await guard.execute('UPDATE control SET research_engineering_hash=%s',(original,))
        return task


@pytest.mark.asyncio
@pytest.mark.parametrize('case',['same_contract','legacy_exact','legacy_unknown','legacy_changed_contract','changed_contract',
    'new_facts','technical_terminal','latest_failure'])
async def test_source_approval_alone_does_not_purchase_same_reviewed_frontier(settings,case,monkeypatch,tmp_path):
    if case=='legacy_exact':
        # The rolling validation release changed program.json. Replay the
        # actual prior configuration for this exact historical bridge.
        import shutil
        historical=tmp_path/'config/research'
        shutil.copytree('config/research',historical)
        shutil.copyfile('tests/fixtures/planning_v1_program.json',historical/'program.json')
        monkeypatch.setattr(graph_spec,'PLANNING_CONTRACT_VERSION','reviewed_research_frontier_v1')
        original=graph_spec.planning_identity
        monkeypatch.setattr(graph_spec,'planning_identity',lambda project:original(tmp_path))
    settings=await admitted(settings)
    planning=graph_spec.planning_identity(settings.config_file.parent.parent)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            revision=(await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']
        prior=await seed_processed(settings,revision,
            source=graph_spec.LEGACY_PLANNING_SOURCE if case in ('legacy_exact','legacy_changed_contract') else 'e'*64,
            planning_hash=None if case.startswith('legacy') else 'f'*64 if case=='changed_contract' else planning,
            reason='technical_deferrals_exhausted' if case=='technical_terminal' else 'decision_allowance_exhausted')
        if case=='latest_failure':
            await seed_processed(settings,revision,source='d'*64,planning_hash=planning,
                reason='engineering_failure',state='failed')
        if case=='new_facts':
            async with pool.connection() as conn:
                idea=await registry.register_idea(conn,registry.load_idea(Path('config')))
                value=SPEC.model_copy(update={'lookback_minutes':35})
                await registry.register_variant(conn,idea,value.model_dump(),value.digest)
        async with pool.connection() as conn:
            counts=await (await conn.execute("""SELECT (SELECT count(*) FROM research_graph_task) AS tasks,
                (SELECT count(*) FROM research_round_trial) AS trials,(SELECT count(*) FROM llm_request) AS paid""")).fetchone()
        if case in ('same_contract','legacy_exact'):
            if case=='legacy_exact':assert planning==graph_spec.LEGACY_PLANNING_CONTRACT
            with psycopg.connect(settings.database_dsn) as conn:
                conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
                install_grants(conn,'peritus_agent')
            scoped=settings.model_copy(update={'database_dsn':settings.database_dsn+" options='-c role="+ROLE+"'"})
            reply=await graph.step(scoped,tools=Forbidden(),inference=Forbidden())
            assert reply['reason']=='unchanged_reviewed_frontier_already_processed'
            assert reply['task_id']==prior
        else:
            with pytest.raises(ReachedNewWork):await graph.step(settings,tools=Forbidden(),inference=Forbidden())
        async with pool.connection() as conn:
            after=await (await conn.execute("""SELECT (SELECT count(*) FROM research_graph_task) AS tasks,
                (SELECT count(*) FROM research_round_trial) AS trials,(SELECT count(*) FROM llm_request) AS paid""")).fetchone()
        assert counts==after


def test_planning_identity_accounts_for_review_configuration_and_version(tmp_path,monkeypatch):
    folder=tmp_path/'config/research';folder.mkdir(parents=True)
    config=folder/'feature_review.json';config.write_text('{}')
    original=graph_spec.planning_identity(tmp_path)
    (folder/'job_recoveries.json').write_text('{}')
    assert graph_spec.planning_identity(tmp_path)==original
    config.write_text('{"new": true}')
    amended=graph_spec.planning_identity(tmp_path)
    assert amended!=original
    monkeypatch.setattr(graph_spec,'PLANNING_CONTRACT_VERSION','next_reviewed_version')
    assert graph_spec.planning_identity(tmp_path)!=amended
