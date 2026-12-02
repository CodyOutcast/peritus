"""Duplicate evidence does not strand a bounded creative task; no real providers."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json,uuid

import pytest

from peritus.db import make_pool
from peritus.research import graph,graph_spec,jobs
from peritus.research.files import canonical
from peritus.research.tool_contracts import TOOL_REQUEST
from test_research_graph import ToolStub,admitted
from test_strategy_creation import CreativeModel
from test_private_evaluation import add_native


def reused_state(*,remaining=2,step=3,invention=True):
    card=str(uuid.uuid4())
    request={'action':'propose_experiment','hypothesis_card_id':card,'analysis':'portfolio_replay',
        'parameters':{'feature':'steady_return_fraction','lookback_minutes':15,'horizon_minutes':15,'top_n':3}}
    return {'status':'acted','step':step,'task_id':str(uuid.uuid4()),'request':request,
        'invention':{'drafts':[]} if invention else None,'context':{'round_allowance':{'remaining':remaining}},
        'reply':{'action':'propose_experiment','data':{'state':'evidence_reused','existing_evidence':{
            'run_id':str(uuid.uuid4()),'configuration':request['parameters'],'calculation_hash':'a'*64,
            'dataset_hash':'b'*64,'report_sha256':'c'*64,'disposition':'insufficient_evidence',
            'insufficient_reasons':['incomplete_coverage'],'funnel':{'unneeded':'large'*10000}}}}}


@pytest.mark.asyncio
async def test_duplicate_keeps_small_exact_identity_and_same_remaining_decisions():
    original=reused_state();before=deepcopy(original)
    result=await graph.Runtime(None,None,None,None).evaluate(original)
    assert original==before
    assert result['status']=='continue' and result['step']==4 and result['reason']=='existing_evidence_reused'
    resolved=result['resolved_experiments'][0]
    assert resolved['run_id']==original['reply']['data']['existing_evidence']['run_id']
    assert resolved['configuration']==original['request']['parameters']
    assert 'funnel' not in resolved and len(canonical(resolved))<1500
    assert 'pending_proposal_id' not in result
    assert result['recent'][-1]['data']==resolved


@pytest.mark.asyncio
@pytest.mark.parametrize('changes',[{'remaining':0},{'remaining':None},{'step':7},{'invention':False}])
async def test_reuse_never_reopens_exhausted_unknown_or_legacy_work(changes):
    result=await graph.Runtime(None,None,None,None).evaluate(reused_state(**changes))
    assert result['status']=='record'


@pytest.mark.asyncio
async def test_repeating_same_calculation_is_stopped_before_another_tool_call_even_under_renamed_card():
    from test_experiment_proposals import request
    first=reused_state();runtime=graph.Runtime(None,None,None,None)
    result=await runtime.evaluate(first)
    repeated=request(uuid.uuid4(),uuid.uuid4())
    repeated=TOOL_REQUEST.validate_json(canonical(repeated)).model_dump(mode='json')
    # Use the fully validated request's hash, as all real graph states do.
    result['resolved_experiments'][0]['request_calculation_hash']=graph.digest({
        'analysis':repeated['analysis'],'parameters':repeated['parameters']})
    stopped=await runtime.validate({**result,'status':'proposed','proposal':{'request':repeated}})
    assert stopped=={'status':'record','reason':'unchanged_reused_calculation'}


class AlternateModel(CreativeModel):
    """Read an original alternate, ground it unchanged, then test reversal."""
    def __init__(self, *, retained_only=False):
        super().__init__()
        self.retained_only=retained_only

    async def complete(self,identity,messages,**kwargs):
        prompt=json.loads(messages[0]['content'])
        if self.retained_only and kwargs['contract']=='strategy_drafts':
            reply=deepcopy(await super().complete(identity,messages,**kwargs))
            reply['result']['hypotheses']=reply['result']['hypotheses'][:1]
            return reply
        if kwargs['contract']=='tool_decision' and prompt.get('resolved_experiments'):
            working=prompt.get('working_card',{}).get('data',{})
            grounded_draft=prompt.get('working_draft')
            if working.get('note_id') in {r['hypothesis_card_id'] for r in prompt['resolved_experiments']}:
                assert 'selected_draft' not in prompt['invention']
                if 'working_draft' not in prompt:
                    chosen=next(row for row in prompt['invention']['unselected_untested']
                        if 'temporary pressure' in row['question'])
                    assert chosen['note_id'] not in {r.get('draft_note_id') for r in prompt['resolved_experiments']}
                    self.calls.append((identity,prompt,kwargs))
                    return {'status':'completed','result':{'request':{'action':'read_notes','idea_id':next(r['data']['ideas'][0]['idea_id'] for r in prompt['memory_receipts'] if r.get('action')=='read_research_memory' and r['data'].get('ideas')),'kind':'finding',
                        'note_id':chosen['note_id'],'limit':1},'rationale':'Retrieve the full preserved alternate before grounding a distinct thesis.'}}
                prompt['working_card']=None
                prompt['invention']['selected_draft']=prompt['working_draft']
                prompt.pop('resolved_experiments')
            else:
                assert 'selected_draft' not in prompt['invention'], 'The full alternate card owns its original draft.'
                prompt.pop('resolved_experiments')
            reply=await super().complete(identity,[{'role':'user','content':canonical(prompt).decode()}],**kwargs)
            if self.retained_only and grounded_draft and reply['result']['request']['action']=='propose_hypothesis':
                reply=deepcopy(reply)
                card=reply['result']['request']['card']
                for field in graph.DRAFT_TEXT_FIELDS:
                    card[field]+=' This is an echo of the retained draft.'
            if reply['result']['request']['action']=='propose_experiment':
                reply=deepcopy(reply);reply['result']['request']['parameters']['feature']='price_reversal'
            return reply
        return await super().complete(identity,messages,**kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize('retained_only',[False,True])
async def test_real_cycle_reuses_then_publishes_distinct_alternate_without_new_task_or_budget(settings,monkeypatch,retained_only):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False);initial=CreativeModel()
        for _ in range(5):
            first=await graph.step(settings,tools=client,inference=initial)
            if first.get('decisions')==3:break
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        for _ in range(4):
            first=await graph.step(settings,tools=client,inference=initial)
            if first['state']=='completed':break
        assert first['state']=='completed'
        model=AlternateModel(retained_only=retained_only);task=None;saw_reuse=False
        for _ in range(10):
            following=await graph.step(settings,tools=client,inference=model)
            if task is None:task=following['task_id']
            assert following['task_id']==task and task!=first['task_id']
            if following.get('reason')=='existing_evidence_reused':saw_reuse=True
            if following.get('reason')=='serial_admission_pending':break
        assert saw_reuse and following['state']=='waiting',following
        # One existing trial remains; only the new calculation is admitted.
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
        published=await jobs.work(settings,scheduled=True)
        assert published['state']=='completed'
        for _ in range(4):
            final=await graph.step(settings,tools=client,inference=model)
            if final['state']=='completed':break
        assert final['state']=='completed' and final['reason']=='proposal_admitted',final
        assert final['decisions']==6 and len(model.calls)==6 and final['decisions']<=graph_spec.MAX_DECISIONS==8
        async with pool.connection() as conn:
            rows=await (await conn.execute("SELECT v.config->>'feature' AS feature,j.attempt,j.state FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id ORDER BY j.created_at")).fetchall()
            assert [(r['feature'],r['attempt'],r['state']) for r in rows]==[
                ('steady_return_fraction',1,'completed'),('price_reversal',1,'completed')]
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==2
            if retained_only:
                grounded=(await (await conn.execute("""SELECT request FROM research_tool_call
                    WHERE graph_task_id=%s AND action='propose_hypothesis' ORDER BY created_at DESC LIMIT 1""",(task,))).fetchone())['request']['card']
                draft=(await (await conn.execute('SELECT text FROM research_note WHERE id=%s',
                    (grounded['invention']['draft_note_id'],))).fetchone())['text']
                assert all(grounded[key]==json.loads(draft)['draft'][key] for key in graph.DRAFT_TEXT_FIELDS)
            context=await __import__('peritus.research.context',fromlist=['research_context']).research_context(conn,settings)
            assert all('top_n' in row and 'components' in row for row in context['backlog']['recent_development_jobs'])


def test_actual_post_publication_manifest_keeps_all_ten_configurations_losslessly():
    from pathlib import Path
    value=json.loads((Path(__file__).parent/'fixtures/research_context_continuation.json').read_text())
    original=deepcopy(value)
    manifest=graph.admission_manifest(value,value['health'],str(uuid.uuid4()))
    assert manifest is not None and value==original
    assert len(json.dumps(manifest,ensure_ascii=True).encode())<=32768
    table=manifest['context']['backlog']['recent_development_jobs']
    assert isinstance(table,dict) and set(table)=={'columns','rows'}
    restored=[dict(zip(table['columns'],row)) for row in table['rows']]
    assert restored==value['backlog']['recent_development_jobs'] and len(restored)==10
    assert any(r['run_id']=='8f9d4cf4-4d76-59ef-94b9-4b18967504d8' for r in restored)
    assert manifest['context']['idea_generation']==value['idea_generation']
    assert manifest['context_receipt']['context_sha256']==graph.digest(value)


class FailedInventionModel(CreativeModel):
    async def complete(self,identity,messages,**kwargs):
        prompt=json.loads(messages[0]['content'])
        if kwargs['decision']==0:
            assert kwargs['contract']=='strategy_drafts'
            self.calls.append((identity,prompt,kwargs))
            return {'status':'failed','code':'model_failed'}
        if kwargs['decision']==1:
            self.calls.append((identity,prompt,kwargs))
            assert prompt['progress']=={'decisions_used':1,'decisions_remaining':7}
            original=next(row for row in prompt['invention']['unselected_untested'] if 'temporary pressure' in row['question'])
            request={'action':'read_notes','idea_id':prompt['invention']['draft_idea_id'],
                'kind':'finding','note_id':original['note_id'],'limit':1}
        elif kwargs['decision']==2:
            self.calls.append((identity,prompt,kwargs))
            request={'action':'read_research_memory','query':prompt['working_draft']['draft']['question'],'limit':5}
        else:
            if prompt.get('working_draft'):
                prompt['invention']['selected_draft']=prompt['working_draft']
            reply=deepcopy(await super().complete(identity,[{'role':'user','content':canonical(prompt).decode()}],**kwargs))
            if reply['result']['request']['action']=='propose_experiment':
                reply['result']['request']['parameters']['feature']='price_reversal'
            return reply
        return {'status':'completed','result':{'request':request,
            'rationale':'Use original retained evidence and the remaining decisions after the failed invention.'}}


@pytest.mark.asyncio
async def test_exhausted_invention_continues_to_distinct_backtest_with_same_task_and_remaining_decisions(settings,monkeypatch):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False);initial=CreativeModel()
        for _ in range(3):
            first=await graph.step(settings,tools=client,inference=initial)
        assert first['reason']=='propose_experiment'
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        for _ in range(3):
            first=await graph.step(settings,tools=client,inference=initial)
            if first['state']=='completed':break
        assert first['reason']=='proposal_admitted'

        model=FailedInventionModel()
        stalled=await graph.step(settings,tools=client,inference=model)
        assert (stalled['state'],stalled['reason'],stalled['decisions'])==('active','invention_failed_retained_drafts',1)
        task=stalled['task_id'];assert task!=first['task_id']
        for _ in range(4):
            next_turn=await graph.step(settings,tools=client,inference=model)
            assert next_turn['task_id']==task
        assert next_turn['reason']=='propose_experiment'
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        for _ in range(3):
            final=await graph.step(settings,tools=client,inference=model)
            if final['state']=='completed':break
        assert final['reason']=='proposal_admitted' and final['task_id']==task and final['decisions']==5
        assert [call[0] for call in model.calls]==[uuid.uuid5(uuid.UUID(task),f'model/{i}') for i in range(5)]
        async with pool.connection() as conn:
            rows=await (await conn.execute('''SELECT v.config->>'feature' AS feature,j.attempt,j.state
                FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id ORDER BY j.created_at''')).fetchall()
            assert [(r['feature'],r['attempt'],r['state']) for r in rows]==[
                ('steady_return_fraction',1,'completed'),('price_reversal',1,'completed')]
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==2
            conclusion=await (await conn.execute('SELECT text FROM research_note WHERE id=%s',(final['note_id'],))).fetchone()
            assert json.loads(conclusion['text'])['failed_invention_operation_id']==str(model.calls[0][0])
