"""Regression: terminal graph cards preserve memory without self-funded cycles."""
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import graph,tools,context
from peritus.research.job_fence import singleton
from test_research_graph import admitted,ToolStub
from test_strategy_creation import CreativeModel


class DeferredModel(CreativeModel):
    def __init__(self,kind):super().__init__();self.kind=kind
    async def complete(self,identity,messages,**kwargs):
        prompt=json.loads(messages[0]['content'])
        if prompt.get('working_card'):
            self.calls.append((identity,prompt,kwargs))
            if self.kind=='budget_exhausted':
                request={'action':'read_notes','idea_id':prompt['backlog']['idea_id'],
                    'query':'No original empirical result is available.'}
            else:
                request={'action':'record_note','idea_id':prompt['backlog']['idea_id'],
                    'kind':self.kind,'text':'A reviewed calculation is needed before this untested mechanism can be tested; no alpha rejection or empirical result is claimed.'}
            return {'status':'completed','result':{'request':request,
                'rationale':'Preserve the original conjecture and wait without creating an experiment or financial authority.'}}
        return await super().complete(identity,messages,**kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['source_review','limitation','budget_exhausted','technical_failure'])
async def test_terminal_card_does_not_rearm_paid_work_or_disappear_from_memory(settings,kind):
    settings=await admitted(settings);model=DeferredModel(kind)
    async with make_pool(settings.database_dsn) as pool:
        broker=ToolStub(pool,settings,legacy_context=False)
        async with pool.connection() as conn:
            before=(await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']
        await graph.step(settings,tools=broker,inference=model)
        second=await graph.step(settings,tools=broker,inference=model)
        assert second['reason']=='propose_hypothesis'
        async with pool.connection() as conn:
            original=await (await conn.execute("SELECT id,text FROM research_note WHERE kind='hypothesis_card'")).fetchone()
            assert (await (await conn.execute('SELECT research_hypothesis_pending(%s) AS pending',(original['id'],))).fetchone())['pending']
        if kind=='technical_failure':
            async with singleton(settings.database_dsn) as guard:
                result={'scope':'untrusted_research_task','reason':'operator_disposition_of_original_technical_failure',
                    'trading_authorized':False,'qualification_eligible':False}
                await guard.execute('UPDATE research_graph_task SET owner_pid=pg_backend_pid(),state=%s,result=%s WHERE id=%s',
                    ('failed',Jsonb(result),second['task_id']))
        else:
            for _ in range(10):
                final=await graph.step(settings,tools=broker,inference=model)
                if final['state']=='completed':break
            assert final['state']=='completed'
            assert final['decisions']=={'source_review':3,'limitation':4,'budget_exhausted':8}[kind]
        calls=len(model.calls)
        for _ in range(3):
            quiet=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
            assert quiet['reason']=='unchanged_backlog_already_processed'
        assert len(model.calls)==calls
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']==before
            assert not (await (await conn.execute('SELECT research_hypothesis_pending(%s) AS pending',(original['id'],))).fetchone())['pending']
            assert (await (await conn.execute('SELECT id,text FROM research_note WHERE id=%s',(original['id'],))).fetchone())==original
            assert (await (await conn.execute('SELECT original_hypothesis_card(%s) AS valid',(original['id'],))).fetchone())['valid']
            assert (await context.research_context(conn,settings))['backlog']['unproposed_hypothesis_cards']==[]
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==0
        receipt=uuid.uuid4()
        await tools.call(pool,settings,receipt,{'action':'read_research_memory','query':'retained deferred card','note_id':str(original['id']),'limit':1})
        reread=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_hypothesis_card',
            'memory_call_id':str(receipt),'note_id':str(original['id'])})
        assert reread['data']['note_id']==str(original['id'])


@pytest.mark.asyncio
async def test_external_card_still_rearms_work_and_restore_preserves_quiet_terminal_card(settings,tmp_path):
    from test_experiment_proposals import original_card
    settings=await admitted(settings);model=DeferredModel('limitation')
    async with make_pool(settings.database_dsn) as pool:
        for _ in range(5):
            result=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
            if result['state']=='completed':break
        assert result['state']=='completed'
    dump=tmp_path/'terminal-card.dump'
    done=subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        broker=ToolStub(pool,settings,legacy_context=False)
        assert (await graph.step(settings,tools=broker,inference=model))['reason']=='unchanged_backlog_already_processed'
        prior=len(model.calls)
        external,_=await original_card(pool,settings,title='Externally supplied original conjecture with a material new question')
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT research_hypothesis_pending(%s) AS pending',(external,))).fetchone())['pending']
            assert [str(r['note_id']) for r in (await context.research_context(conn,settings))['backlog']['unproposed_hypothesis_cards']]==[external]
        empty=CreativeModel(empty=True)
        new=await graph.step(settings,tools=broker,inference=empty)
        assert new['task_id']!=result['task_id'] and len(empty.calls)==1 and len(model.calls)==prior
        assert (await graph.step(settings,tools=broker,inference=empty))['state']=='completed'
        assert (await graph.step(settings,tools=broker,inference=empty))['reason']=='unchanged_backlog_already_processed'
    with psycopg.connect(settings.database_dsn) as conn:
        source=Path('deploy/restore-check.sh').read_text()
        section=source.split('-- research_hypothesis_backlog_restore_v1_begin',1)[1].split('-- research_hypothesis_backlog_restore_v1_end',1)[0]
        conn.execute('DO $$ BEGIN '+section+' END $$;')
        assert conn.execute('SELECT execution_mode,authorized_capital FROM control').fetchone()==('disabled',0)
