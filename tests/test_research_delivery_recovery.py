"""Lost delivery resumes real checkpoints, serial compute and a durable conclusion.

Fake model replies exercise delivery recovery without a provider request. This
regression has no dependency on a dated operator script or ignored local files.
"""
import copy
import hashlib

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
import pytest

from peritus.db import make_pool
from peritus.research import graph,graph_spec
from peritus.research.files import canonical
from peritus.research.job_fence import singleton
from peritus.research.inference_client import InferenceUnavailable
from peritus.research.tool_contracts import ToolDecision
from test_research_graph import admitted,ToolStub
from test_strategy_creation import CreativeModel


@pytest.mark.asyncio
async def test_original_lost_decision_delivery_resumes_real_graph_then_serial_worker_and_durable_conclusion(settings,monkeypatch):
    from peritus.research import jobs
    from test_private_evaluation import add_native
    from datetime import datetime,timedelta,timezone
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    model=CreativeModel();saved={}
    class LostDelivery:
        async def complete(self,*args,**kwargs):
            reply=await model.complete(*args,**kwargs)
            if kwargs['decision']==1:
                reply={**reply,'result':ToolDecision.model_validate_json(canonical(reply['result']),strict=True).model_dump(mode='json')}
                saved['reply']=reply;saved['operation']=args[0]
                raise InferenceUnavailable('Labeled committed response with an unavailable delivery')
            return reply
    async with make_pool(settings.database_dsn) as pool:
        tool=ToolStub(pool,settings,legacy_context=False)
        first=await graph.step(settings,tools=tool,inference=LostDelivery());task=first['task_id']
        with pytest.raises(InferenceUnavailable):await graph.step(settings,tools=tool,inference=LostDelivery())
        assert len(model.calls)==2
        original=copy.deepcopy(saved['reply']['result'])
        original_hash=hashlib.sha256(canonical(original)).hexdigest()
        reviewed=ToolDecision.model_validate_json(canonical(original),strict=True).model_dump(mode='json')
        assert reviewed==original and reviewed['request']['action']=='propose_hypothesis'
        async with singleton(settings.database_dsn) as guard:
            await guard.execute('UPDATE research_graph_task SET owner_pid=pg_backend_pid() WHERE id=%s',(task,))
            saver=AsyncPostgresSaver(pool,serde=graph_spec.JSONSerializer());workflow=graph.build(graph.Runtime(tool,None,guard,settings),saver)
            config={'configurable':{'thread_id':task}}
            before=await workflow.aget_state(config)
            assert before.next==('propose',) and before.values['step']==1 and before.values['status']=='continue'
            await workflow.aupdate_state(config,{'proposal':reviewed,'status':'proposed',
                'reason':'reviewed_original_contract_delivery','retry_at':None},as_node='propose')
            after=await workflow.aget_state(config);assert after.next==('validate',) and after.values['step']==1
            assert before.config['configurable']['checkpoint_id']!=after.config['configurable']['checkpoint_id']
        assert saved['reply']['result']==original and hashlib.sha256(canonical(original)).hexdigest()==original_hash
        second=await graph.step(settings,tools=tool,inference=model)
        assert second['decisions']==2 and second['reason']=='propose_hypothesis' and len(model.calls)==2
        third=await graph.step(settings,tools=tool,inference=model)
        assert third['state']=='waiting' and third['decisions']==3
        await graph.step(settings,tools=tool,inference=model)
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        await graph.step(settings,tools=tool,inference=model)
        final=await graph.step(settings,tools=tool,inference=model)
        assert final['state']=='completed' and final['reason']=='proposal_admitted' and len(model.calls)==3
