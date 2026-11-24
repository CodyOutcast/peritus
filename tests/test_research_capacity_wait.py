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
