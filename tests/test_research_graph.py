"""Labeled graph fixtures: PostgreSQL checkpoints, fake models, no paid calls."""
import asyncio
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import graph,graph_spec,tools,registry
from peritus.research.files import canonical
from peritus.operations.integrity import auditor_hash
from test_private_evaluation import local_settings
from test_capture_boundary import ROLE,install_grants


class ToolStub:
    def __init__(self,pool,settings,*,legacy_context=True):
        self.pool,self.settings=pool,settings;self.calls=[];self.legacy_context=legacy_context
    async def call(self,identity,payload,*,cycle_id=None):
        self.calls.append((identity,payload,cycle_id))
        result=await tools.call(self.pool,self.settings,identity,payload,cycle_id=cycle_id)
        if self.legacy_context and payload['action']=='read_research_context':
            # Retain coverage of checkpoints admitted before mechanism-first
            # creation. New-workflow cases use legacy_context=False.
            result={**result,'data':{k:v for k,v in result['data'].items() if k!='idea_generation'}}
        return {'status':'completed','result':result}


class ModelStub:
    def __init__(self,requests):self.requests=requests;self.calls=[];self.saved={}
    async def complete(self,identity,messages,**kwargs):
        self.calls.append((identity,messages,kwargs))
        if identity not in self.saved:
            self.saved[identity]={'status':'completed','result':{'request':self.requests.pop(0),
                'rationale':'Labeled test proposal; no financial authority.'}}
        return self.saved[identity]


def test_large_memory_projection_retains_original_receipt_for_card_reads():
    receipt=str(uuid.uuid4())
    large={'action':'read_research_memory','data':{'memory_call_id':receipt,'notes':['untrusted evidence '*1000]}}
    bounded=graph.compact(large)
    assert bounded['omitted_large_projection'] and bounded['action']=='read_research_memory'
    assert bounded['data']=={'memory_call_id':receipt,'ideas':[],'notes':[],'development_evidence':[],'sources':[]} and len(canonical(bounded))<8000
    assert 'untrusted evidence' not in canonical(bounded).decode()


def test_compact_memory_keeps_actual_card_membership_and_published_run_ids():
    receipt,note,run=map(str,(uuid.uuid4(),uuid.uuid4(),uuid.uuid4()))
    value={'action':'read_research_memory','data':{'memory_call_id':receipt,
        'notes':[{'note_id':note,'kind':'hypothesis_card','text':'x'*12000}],
        'development_evidence':[{'run_id':run,'outcome':'insufficient_evidence'}]}}
    data=graph.compact(value)['data']
    assert data['notes']==[{'note_id':note,'kind':'hypothesis_card'}]
    assert data['development_evidence']==value['data']['development_evidence']
    assert len(canonical(graph.compact(value,300)))<=300


@pytest.mark.asyncio
async def test_memory_reference_types_survive_pruning_and_intervening_reads():
    receipt,idea,note,run,source=map(str,(uuid.uuid4() for _ in range(5)))
    memory={'action':'read_research_memory','data':{'memory_call_id':receipt,
        'ideas':[{'idea_id':idea,'mechanism':'untrusted '*2000}],
        'notes':[{'note_id':note,'kind':'hypothesis_card','text':'untrusted '*2000}],
        'development_evidence':[{'run_id':run,'outcome':'insufficient_evidence'}],
        'sources':[{'source_id':source,'claim':'untrusted '*2000}]}}
    bounded=graph.compact(memory)
    assert bounded['data']=={'memory_call_id':receipt,'ideas':[{'idea_id':idea}],
        'notes':[{'note_id':note,'kind':'hypothesis_card'}],
        'development_evidence':[{'run_id':run,'outcome':'insufficient_evidence'}],
        'sources':[{'source_id':source}]}
    runtime=graph.Runtime(None,None,None,None)
    state=await runtime.evaluate({'status':'acted','step':1,'reply':memory,'recent':[]})
    assert state['memory_receipts']==[{'action':'read_research_memory','data':bounded['data']}]
    state=await runtime.evaluate({**state,'status':'acted','reply':{'action':'read_notes','data':{}},'step':2})
    assert state['memory_receipts'][0]['data']==bounded['data']


@pytest.mark.asyncio
@pytest.mark.parametrize('field',['closest_ideas','source_ids','development_run_ids'])
async def test_wrong_hypothesis_reference_type_gets_bounded_feedback_without_broker_or_auto_correction(field):
    from test_research_memory import card
    receipt,idea,note=map(str,(uuid.uuid4() for _ in range(3)))
    class Guard:
        async def check(self):pass
    class Broker:
        def __init__(self):self.calls=[]
        async def call(self,*args,**kwargs):self.calls.append(args);return {'status':'rejected','code':'policy_rejected'}
    broker=Broker();runtime=graph.Runtime(broker,None,Guard(),None)
    request={'action':'propose_hypothesis','memory_call_id':receipt,'card':card(idea)}
    request['card'][field]=[note]
    state={'status':'validated','task_id':str(uuid.uuid4()),'step':2,'request':request,
        'memory_receipts':[{'action':'read_research_memory','data':{
            'memory_call_id':receipt,'ideas':[{'idea_id':idea}],'notes':[{'note_id':note,'kind':'finding'}],
            'development_evidence':[],'sources':[]}}]}
    feedback=await runtime.act(state);data=feedback['reply']['data']
    assert not broker.calls and data['code']=='hypothesis_reference_type_mismatch'
    assert data['invalid_fields']==[field] and data['allowed_references']['closest_ideas']==[idea]
    assert request['card'][field]==[note] and not data['evidence_accepted']
    request['card'][field]=[idea] if field=='closest_ideas' else []
    await runtime.act(state)
    assert len(broker.calls)==1  # Corrected proposals still require trusted admission.


@pytest.mark.asyncio
async def test_unchanged_rejected_request_stops_without_dispatching_it_again():
    request={'action':'read_research_memory','query':'momentum','limit':5}
    runtime=graph.Runtime(None,None,None,None)
    result=await runtime.validate({'status':'proposed','proposal':{'request':request},
        'recent':[{'action':'tool_rejected','data':{'request_hash':graph.digest(request)}}]})
    assert result=={'status':'record','reason':'unchanged_tool_policy_rejection'}


@pytest.mark.asyncio
async def test_blocked_follow_up_keeps_exact_required_run_and_correction_after_compaction():
    from test_experiment_proposals import request as experiment
    request=experiment(str(uuid.uuid4()),str(uuid.uuid4()))
    original={'run_id':str(uuid.uuid4()),'report_sha256':'a'*64,
        'configuration':{'feature':'rank_blend','lookback_minutes':60}}
    runtime=graph.Runtime(None,None,None,None)
    result=await runtime.evaluate({'status':'acted','step':6,'request':request,'reply':{
        'action':'propose_experiment','data':{'state':'blocked_evidence',
            'blockers':['nearby_follow_up_requires_original_run_reference'],
            'research_plan':{'follow_up_review':{'relevant_originals':[original|{'large_optional_body':'x'*12000}]}}}}})
    feedback=result['recent'][-1]
    assert feedback['data']['required_originals']==[original]
    bounded=graph.compact(feedback|{'large_optional_body':'x'*12000},2000)
    assert bounded['data']['required_originals']==[original]
    assert 'new card preserving the original draft' in bounded['data']['correction']
    assert not bounded['data']['evidence_accepted'] and len(canonical(bounded))<=2000


@pytest.mark.asyncio
@pytest.mark.parametrize('report_matches',[True,False])
async def test_follow_up_reads_exact_evidence_without_spending_decisions_on_retrieval(report_matches):
    from test_experiment_proposals import request as experiment

    task,card,run=map(str,(uuid.uuid4(),uuid.uuid4(),uuid.uuid4()))
    original={'run_id':run,'report_sha256':'a'*64,'disposition':'insufficient_evidence'}

    class Guard:
        async def check(self): pass

    class Broker:
        def __init__(self): self.calls=[]

        async def call(self,identity,payload,*,cycle_id):
            assert str(cycle_id)==task
            self.calls.append((identity,payload))
            if payload['action']=='read_research_memory':
                data={'memory_call_id':str(identity),'development_evidence':[original]}
            else:
                data=original if report_matches else {**original,'report_sha256':'b'*64}
            return {'status':'completed','result':{'data':data}}

    broker=Broker()
    runtime=graph.Runtime(broker,None,Guard(),None)
    request=experiment(card,str(uuid.uuid4()))
    state={'task_id':task,'status':'acted','step':3,'request':request,'reply':{
        'action':'propose_experiment','data':{'state':'blocked_evidence',
            'blockers':['nearby_follow_up_requires_original_run_reference'],
            'research_plan':{'follow_up_review':{'relevant_originals':[original]}}}}}
    result=await runtime.evaluate(state)
    assert result['step']==4 and result['status']=='continue'
    memory_id,evidence_id=[identity for identity,_ in broker.calls]
    assert memory_id==uuid.uuid5(uuid.UUID(task),'follow-up/memory/3')
    assert evidence_id==uuid.uuid5(uuid.UUID(task),'follow-up/evidence/3')
    assert broker.calls[0][1]=={'action':'read_research_memory','query':run,'note_id':card,'limit':4}
    assert broker.calls[1][1]=={'action':'read_memory_evidence','memory_call_id':str(memory_id),'run_id':run}
    refusal=result['follow_up_refusals'][0]
    assert (refusal['receipt'] is not None)==report_matches
    if report_matches:
        assert refusal['receipt']['memory_call_id']==str(memory_id)
        assert result['completed_reads']==[broker.calls[1][1]]
    else:
        assert result['completed_reads']==[]

    # Two intervening reads would previously displace the refusal. A new
    # memory receipt and rewritten argument still cannot fix an immutable card.
    intervening=[{'action':'read_notes','data':{}},{'action':'read_research_memory','data':{}}]
    reworded={**request,'memory_call_id':str(uuid.uuid4()),
        'incremental_prediction':'Rewording the same request leaves the mandatory reference absent from the original card.'}
    proposal={**result,'status':'proposed','proposal':{'request':reworded},'recent':intervening}
    assert await runtime.validate(proposal)=={'status':'record','reason':'unchanged_experiment_evidence_rejection'}
    proposal['proposal']['request']={**reworded,'hypothesis_card_id':str(uuid.uuid4())}
    assert (await runtime.validate(proposal))['status']=='validated'


@pytest.mark.asyncio
async def test_refreshing_memory_or_rewording_question_cannot_repeat_same_blocked_card_test():
    from test_experiment_proposals import request as experiment
    request=experiment(str(uuid.uuid4()),str(uuid.uuid4()))
    feedback={'action':'tool_rejected','data':{'experiment_request_key':graph.experiment_request_key(request)}}
    runtime=graph.Runtime(None,None,None,None)
    refreshed=request|{'memory_call_id':str(uuid.uuid4()),'unresolved_question':'The same question reworded after refreshing a memory receipt.'}
    state={'status':'proposed','proposal':{'request':refreshed},'recent':[feedback]}
    assert await runtime.validate(state)=={'status':'record','reason':'unchanged_experiment_evidence_rejection'}
    # An amended immutable card or substantive new-information argument still
    # reaches the ordinary broker; this check grants no compute or approval.
    for corrected in (refreshed|{'hypothesis_card_id':str(uuid.uuid4())},
        refreshed|{'incremental_prediction':'A distinct bounded contrast addresses the original limitation without changing the preserved thesis.'}):
        result=await runtime.validate(state|{'proposal':{'request':corrected}})
        assert result['status']=='validated'


@pytest.mark.asyncio
@pytest.mark.parametrize('action',['read_hypothesis_card','propose_experiment'])
@pytest.mark.parametrize('projection',['memory','card','saved'])
async def test_card_receipt_binding_uses_exact_current_reply_membership_not_embedded_history(action,projection):
    from test_experiment_proposals import request as experiment
    note,current,historical=map(str,(uuid.uuid4(),uuid.uuid4(),uuid.uuid4()))
    request=({'action':action,'note_id':note,'memory_call_id':historical} if action=='read_hypothesis_card'
        else experiment(note,historical))
    reply=({'action':'read_research_memory','data':{'memory_call_id':current,
        'notes':[{'note_id':note,'kind':'hypothesis_card'}]}} if projection in ('memory','saved') else
        {'action':'read_hypothesis_card','data':{'note_id':note,'memory_call_id':current,
            'card':{'memory_call_id':historical}}})
    runtime=graph.Runtime(None,None,None,None)
    channel='memory_receipts' if projection=='saved' else 'recent'
    result=await runtime.validate({'status':'proposed','proposal':{'request':request},channel:[reply]})
    assert result['request']['memory_call_id']==current
    assert result['receipt_binding']['proposed_memory_call_id']==historical
    # An unseen target or untrusted nested body cannot supply a receipt.
    reply['data'].pop('memory_call_id')
    result=await runtime.validate({'status':'proposed','proposal':{'request':request},channel:[reply]})
    assert result['request']['memory_call_id']==historical and 'receipt_binding' not in result


def test_card_receipt_binding_does_not_infer_membership_from_other_cards_or_refusals():
    note,other,receipt=map(str,(uuid.uuid4(),uuid.uuid4(),uuid.uuid4()))
    replies=[{'action':'read_research_memory','data':{'memory_call_id':receipt,
        'notes':[{'note_id':other,'kind':'hypothesis_card'},{'note_id':note,'kind':'finding'}]}},
        {'action':'tool_rejected','data':{'note_id':note,'memory_call_id':receipt}},
        {'action':'read_hypothesis_card','data':{'note_id':other,'memory_call_id':receipt,
            'card':{'note_id':note,'memory_call_id':receipt}}}]
    assert graph.card_memory(replies,note) is None


def test_model_schema_excludes_internal_only_projections_but_trusted_tools_retain_them():
    from peritus.research.tool_contracts import ToolDecision,TOOL_REQUEST
    mapping=ToolDecision.model_json_schema()['properties']['request']['discriminator']['mapping']
    for action in ('read_research_context','read_review_packet','retain_web_sources'):
        assert action not in mapping
    assert TOOL_REQUEST.validate_python({'action':'read_research_context'}).action=='read_research_context'
    assert 'read_research_memory' in mapping and 'propose_experiment' in mapping
    assert 'hypothesis' not in ToolDecision.model_json_schema()['$defs']['ModelNote']['properties']['kind']['enum']
    original={'action':'record_note','idea_id':str(uuid.uuid4()),'kind':'hypothesis','text':'Historical untrusted operator hypothesis.'}
    assert TOOL_REQUEST.validate_json(canonical(original)).kind=='hypothesis'
    with pytest.raises(ValueError):ToolDecision.model_validate_json(canonical({'request':original,'rationale':'A model must use the structured hypothesis card.'}))


@pytest.mark.asyncio
@pytest.mark.parametrize('ready',[True,False,None])
async def test_prompt_distinguishes_current_admitted_scope_from_absent_future_scope_without_inventing_readiness(ready):
    class Guard:
        async def check(self):pass
    class Inference:
        async def complete(self,identity,messages,**kwargs):
            self.prompt=json.loads(messages[0]['content']);return {'status':'waiting'}
    inference=Inference();runtime=graph.Runtime(None,inference,Guard(),None)
    data={'development_data_ready':ready,'development_dates':['2026-10-29','2026-11-11'],
        'development_begins_at':'2026-10-29T00:00:00+00:00','development_ends_at':'2026-11-12T00:00:00+00:00',
        'development_data_scope':'exploratory_observed_cohort','accepted_dates':[],
        'history_exception':{'eligible':True,'qualification_eligible':False,'unresolved_discovery_gaps':42}}
    state={'task_id':str(uuid.uuid4()),'step':0,'recent':[],
        'context':{'program':{},'backlog':{'admissible_next_development':None},'health':{'data':data},
            'round_allowance':{'used':4,'remaining':6,'maximum_trials':10}}}
    await runtime.propose(state);prompt=inference.prompt
    assert prompt['current_development']==data|{'historical_data_quality':data.get('historical_data_quality')}
    assert prompt['backlog']['admissible_next_development'] is None
    assert prompt['round_allowance']==state['context']['round_allowance']
    assert 'not that the current window is unavailable' in prompt['specification']['rules']
    assert len(canonical(prompt))<=graph_spec.MAX_CONTEXT


@pytest.mark.asyncio
async def test_prompt_pruning_keeps_required_full_card_after_optional_memory_is_removed():
    class Guard:
        async def check(self):pass
    class Inference:
        messages=None
        async def complete(self,identity,messages,**kwargs):
            self.messages=messages;return {'status':'waiting','code':'labeled_local_stub'}
    inference=Inference();runtime=graph.Runtime(None,inference,Guard(),None)
    card={'action':'read_hypothesis_card','data':{'card':{'hypothesis':{'mechanism':'x'*3200}},
        'memory_call_id':str(uuid.uuid4())}}
    state={'task_id':str(uuid.uuid4()),'step':2,'recent':[card],
        'context':{'program':{},'backlog':{},'shared_memory':{'large_optional_summary':'x'*30000}}}
    await runtime.propose(state)
    prompt=json.loads(inference.messages[0]['content'])
    assert prompt['recent']==[card] and len(canonical(prompt))<=graph_spec.MAX_CONTEXT
    assert prompt['shared_memory']['omitted_large_projection']


@pytest.mark.asyncio
async def test_working_card_and_remaining_allowance_survive_intervening_read_and_prompt_pruning():
    class Guard:
        async def check(self):pass
    class Inference:
        async def complete(self,identity,messages,**kwargs):
            self.prompt=json.loads(messages[0]['content']);return {'status':'waiting'}
    inference=Inference();runtime=graph.Runtime(None,inference,Guard(),None)
    card={'action':'read_hypothesis_card','data':{'note_id':str(uuid.uuid4()),'memory_call_id':str(uuid.uuid4()),
        'card':{'hypothesis':{'mechanism':'x'*6000}}}}
    evaluated=await runtime.evaluate({'status':'acted','reply':card,'step':1,'recent':[]})
    assert evaluated['working_card']==card
    state={'task_id':str(uuid.uuid4()),'step':3,'working_card':card,
        'recent':[card,{'action':'read_run','data':{'large_projection':'y'*16000}}],
        'context':{'program':{},'backlog':{},'shared_memory':{'optional':'z'*30000}}}
    await runtime.propose(state);prompt=inference.prompt
    assert prompt['working_card']==card and prompt['progress']=={'decisions_used':3,'decisions_remaining':5}
    assert all(row.get('action')!='read_hypothesis_card' for row in prompt['recent'])
    assert len(canonical(prompt))<=graph_spec.MAX_CONTEXT


@pytest.mark.asyncio
@pytest.mark.parametrize('action',['read_run','propose_advancement'])
async def test_unavailable_source_packet_allows_exploration_but_never_advancement(action):
    class Guard:
        async def check(self):pass
    class Unavailable:
        async def call(self,*a,**kw):return {'status':'failed','code':'original_source_unavailable'}
    runtime=graph.Runtime(Unavailable(),None,Guard(),None)
    run_id=str(uuid.uuid4())
    state={'task_id':str(uuid.uuid4()),'step':1,'recent':[],'reviews':[],'status':'continue',
        'context':{'source_reviews':[]},'request':{'run_id':run_id},
        'reply':{'action':action,'data':{'source_hash':'a'*64}}}
    result=await runtime.review(state)
    assert result['reason']=='source_review_packet_unavailable'
    if action=='read_run':
        assert result['status']=='continue'
        assert result['recent'][-1]['state']=='unavailable' and not result['recent'][-1]['financial_acceptance']
    else:assert result['status']=='record'


@pytest.mark.asyncio
async def test_current_experiment_menu_excludes_unsupported_historical_screen_without_removing_it(settings):
    from peritus.research.context import research_context
    from test_registry import SPEC,NOW
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            registered=await registry.prepare(conn,settings,SPEC,now=NOW)
            identity=uuid.uuid4()
            await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,outcome,search_family,config_hash,
                source_hash,dataset_hash,relative_path,config,summary,variant_id,batch_id)
                VALUES(%s,%s,'factor_screen','completed','exploratory_only','labeled historical menu fixture',%s,%s,%s,%s,%s,'{}',%s,%s)''',
                (identity,'a'*64,SPEC.digest,'b'*64,'c'*64,'research/runs/'+str(identity),Jsonb(SPEC.model_dump()),registered['variant_id'],registered['batch_id']))
            context=await research_context(conn,settings)
            assert context['backlog']['published_runs']==[]
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run WHERE id=%s',(identity,))).fetchone())['n']==1


@pytest.mark.asyncio
async def test_engineering_change_does_not_reprioritize_already_proposed_cards_as_new(settings,monkeypatch):
    from peritus.research.context import research_context
    from test_experiment_proposals import original_card,request
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        prior,receipt=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(prior,receipt))
        fresh,_=await original_card(pool,settings,title='A distinct unproposed labelled conjecture')
        monkeypatch.setattr(graph_spec,'identity',lambda project:'c'*64)
        async with pool.connection() as conn:
            context=await research_context(conn,settings)
            assert [row['note_id'] for row in context['backlog']['unproposed_hypothesis_cards']]==[fresh]
            # Historical cards remain retrievable; priority grants no fresh trial.
            from peritus.research.memory import retrieve
            assert prior in {str(row['note_id']) for row in (await retrieve(conn,'momentum',10))['notes']}
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0


async def admitted(settings):
    settings=local_settings(settings);now=datetime.now(timezone.utc);end=now.replace(hour=0,minute=0,second=0,microsecond=0)
    dates=[(end-timedelta(days=n)).date().isoformat() for n in range(14,0,-1)]
    data={'development_data_ready':True,'development_dates':dates,'development_begins_at':dates[0]+'T00:00:00+00:00',
        'development_ends_at':end.isoformat(),'auditor_hash':auditor_hash(Path.cwd()),'audit_backlog':0,'integrity_failure_rounds':0}
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('UPDATE control SET research_running=true,research_engineering_hash=%s',(graph_spec.identity(Path.cwd()),))
        for name,state,details in (('snapshot_collector','observing',{}),('collection_monitor','healthy',{}),('collection_integrity','ready',data)):
            conn.execute('INSERT INTO service_status(name,state,summary,details) VALUES(%s,%s,%s,%s)',(name,state,'labeled fixture',Jsonb(details)))
    return settings


@pytest.mark.asyncio
async def test_oversized_cached_context_retries_with_fresh_health_and_original_receipt(settings,monkeypatch):
    """Actual failed-admission shape: oversized JSONB and historical timestamps."""
    from peritus.research import context as context_module
    settings=await admitted(settings)
    original=context_module.research_context
    async def historical(conn,settings):
        value=await original(conn,settings)
        value.pop('idea_generation',None)  # Legacy fixture, no invention model.
        value['notes']=[{'note_id':str(uuid.uuid4()),'kind':'finding','text':''}]
        # Keep the legacy receipt above the graph budget but inside the actual
        # current trusted-tool result limit, including the larger V2 agenda.
        value['notes'][0]['text']='原始 evidence '*max(1,(42000-len(json.dumps(value,default=str,ensure_ascii=False,separators=(',',':')).encode()))//len('原始 evidence '.encode()))
        for key in ('collector_at','monitor_at','integrity_at'):
            value['health'][key]=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        return value
    monkeypatch.setattr(context_module,'research_context',historical)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            revision=(await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']
        input_hash=graph.digest({'version':graph_spec.VERSION,'source_hash':graph_spec.identity(Path.cwd()),'revision':revision})
        receipt=uuid.uuid5(uuid.NAMESPACE_URL,'peritus/context/'+input_hash)
        saved=await tools.call(pool,settings,receipt,{'action':'read_research_context'})
        saved_hash=graph.digest(saved)
        assert graph_spec.ready(saved['data']['health'],saved['data']['source_hash'])
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT octet_length(%s::jsonb::text) AS n',
                (Jsonb(saved['data']),))).fetchone())['n']>32768
        model=ModelStub([{'action':'search_catalog','query':'labeled recovery probe'}])
        result=await graph.step(settings,tools=ToolStub(pool,settings),inference=model)
        assert result['state']=='active' and result['decisions']==1 and len(model.calls)==1
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT manifest,octet_length(manifest::text) AS bytes FROM research_graph_task')).fetchone()
            assert row['bytes']<=32768 and row['manifest']['context']['projection_narrowed']
            assert row['manifest']['context']['notes'][0]['note_id']==saved['data']['notes'][0]['note_id']
            assert 'text' not in row['manifest']['context']['notes'][0]
            assert not graph_spec.ready(row['manifest']['context']['health'],saved['data']['source_hash'])
            assert row['manifest']['context_receipt']=={'tool_call_id':str(receipt),'context_sha256':graph.digest(saved['data'])}
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_tool_call WHERE action=\'read_research_context\'')).fetchone())['n']==1
        assert graph.digest(await tools.call(pool,settings,receipt,{'action':'read_research_context'}))==saved_hash
        assert result['task_id']==str(uuid.uuid5(uuid.UUID(saved['data']['idea_id']),input_hash))


@pytest.mark.asyncio
async def test_health_loss_during_context_read_waits_before_any_model_or_task(settings):
    settings=await admitted(settings)
    class LoseHealth(ToolStub):
        async def call(self,*args,**kwargs):
            result=await super().call(*args,**kwargs)
            with psycopg.connect(settings.database_dsn) as conn:
                conn.execute("UPDATE service_status SET state='degraded' WHERE name='collection_monitor'")
            return result
    model=ModelStub([])
    async with make_pool(settings.database_dsn) as pool:
        result=await graph.step(settings,tools=LoseHealth(pool,settings),inference=model)
    assert result['state']=='waiting' and result['reasons']==['monitor_not_healthy'] and not model.calls
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM research_graph_task').fetchone()==(0,)


@pytest.mark.asyncio
@pytest.mark.parametrize('field',['source_hash','revision'])
async def test_changed_context_identity_waits_without_model_call(settings,field):
    settings=await admitted(settings)
    class Changed(ToolStub):
        async def call(self,*args,**kwargs):
            reply=await super().call(*args,**kwargs)
            return {**reply,'result':{**reply['result'],'data':{**reply['result']['data'],field:'0'*64}}}
    model=ModelStub([])
    async with make_pool(settings.database_dsn) as pool:
        result=await graph.step(settings,tools=Changed(pool,settings),inference=model)
    assert result['reason']=='scoped_context_identity_changed' and not model.calls


def test_admission_projection_preserves_required_facts_and_original_context():
    from copy import deepcopy
    context={'source_hash':'a'*64,'idea_id':str(uuid.uuid4()),'backlog_hash':'b'*64,
        'health':{},'notes':[{'note_id':'original-note','text':'n'*18000}],
        'shared_memory':{'notes':[{'note_id':'memory-note','kind':'hypothesis_card','text':'m'*33000}],
            'technical_failures':[{'job_id':'exhausted','attempt':2}]},
        'backlog':{'recent_development_jobs':[{'job_id':'exhausted','attempt':2}],
            'opportunities':[{'proposal_id':'pending'}]},
        'idea_generation':{'ordinal':12,'mode':'open','brief':{'recent_questions':['original question']}}}
    before=deepcopy(context);health={'expected_auditor_hash':'c'*64,'data':{'development_dates':['original-date']}}
    manifest=graph.admission_manifest(context,health,uuid.uuid4())
    assert manifest and context==before
    projected=manifest['context']
    assert projected['health']==health and projected['idea_generation']==context['idea_generation']
    assert projected['backlog']==context['backlog']
    assert projected['shared_memory']['technical_failures']==context['shared_memory']['technical_failures']
    assert projected['shared_memory']['notes']==[{'note_id':'memory-note','kind':'hypothesis_card'}]
    assert len(json.dumps(manifest,ensure_ascii=True).encode())<=32768
    context['idea_generation']['brief']['required']='x'*40000
    assert graph.admission_manifest(context,health,uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_policy_rejected_card_read_corrects_from_checkpoint_then_proposes_without_new_allowance(settings):
    from test_experiment_proposals import original_card,request
    settings=await admitted(settings)
    class RejectingTools(ToolStub):
        async def call(self,*args,**kwargs):
            try:return await super().call(*args,**kwargs)
            except ValueError:return {'status':'rejected','code':'policy_rejected'}
    async with make_pool(settings.database_dsn) as pool:
        oldest,_=await original_card(pool,settings)
        await original_card(pool,settings,title='A newer labelled hypothesis crowds out the old card')
        model=ModelStub([{'action':'read_research_memory','query':'momentum','limit':1}])
        client=RejectingTools(pool,settings)
        first=await graph.step(settings,tools=client,inference=model);task=uuid.UUID(first['task_id'])
        wrong=str(uuid.uuid5(task,'tool/0'));exact=str(uuid.uuid5(task,'tool/2'))
        rejected={'action':'read_hypothesis_card','memory_call_id':wrong,'note_id':oldest}
        historical=str(uuid.uuid4())
        model.requests.extend([rejected,
            {'action':'read_research_memory','query':'old backlog hypothesis','note_id':oldest,'limit':1},
            {'action':'read_hypothesis_card','memory_call_id':exact,'note_id':oldest},
            {'action':'search_catalog','query':'first intervening read'},
            {'action':'search_catalog','query':'second intervening read'},request(oldest,historical,analysis='edge_screen')])
        second=await graph.step(settings,tools=client,inference=model)
        assert second['state']=='active' and second['decisions']==2 and second['reason']=='tool_rejected'
        for _ in range(6):outcome=await graph.step(settings,tools=client,inference=model)
        assert outcome['state']=='waiting' and outcome['reason']=='serial_admission_pending' and len(model.calls)==7
        corrective_prompt=json.loads(model.calls[2][1][0]['content'])
        feedback=corrective_prompt['recent'][-1]
        assert feedback['action']=='tool_rejected' and feedback['data']['request']==rejected
        assert not feedback['data']['evidence_accepted']
        async with pool.connection() as conn:
            assert not await (await conn.execute('SELECT id FROM research_tool_call WHERE id=%s',(uuid.uuid5(task,'tool/1'),))).fetchone()
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_tool_call WHERE action='propose_experiment'")).fetchone())['n']==1
            proposed=await (await conn.execute("SELECT request FROM research_tool_call WHERE action='propose_experiment'")).fetchone()
            assert proposed['request']['memory_call_id']==exact
            for table in ('strategy_trial','research_run_job','research_round_trial'):
                assert (await (await conn.execute('SELECT count(*) AS n FROM '+table)).fetchone())['n']==0


@pytest.mark.asyncio
async def test_varied_policy_refusals_cannot_extend_the_existing_eight_decision_limit(settings):
    settings=await admitted(settings)
    class RefusingTools(ToolStub):
        async def call(self,identity,payload,**kwargs):
            if payload['action']=='search_catalog':return {'status':'rejected','code':'policy_rejected'}
            return await super().call(identity,payload,**kwargs)
    model=ModelStub([{'action':'search_catalog','query':f'labeled refusal {n}'} for n in range(graph_spec.MAX_DECISIONS)])
    async with make_pool(settings.database_dsn) as pool:
        client=RefusingTools(pool,settings)
        for _ in range(graph_spec.MAX_DECISIONS+2):
            result=await graph.step(settings,tools=client,inference=model)
            if result['state']=='completed':break
    assert result['state']=='completed' and result['reason']=='decision_allowance_exhausted'
    assert len(model.calls)==8 and result['decisions']==8


@pytest.mark.asyncio
async def test_graph_refuses_missing_data_or_enablement_before_any_broker(settings):
    class Forbidden:
        def __getattr__(self,name):raise AssertionError('No calls before admission')
    result=await graph.step(settings,tools=Forbidden(),inference=Forbidden())
    assert result['state']=='waiting' and 'research_not_enabled' in result['reasons']
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM research_graph_task').fetchone()==(0,)


@pytest.mark.asyncio
async def test_real_postgres_checkpoint_restart_deduplicates_tools_and_records_finite_conclusion(settings):
    settings=await admitted(settings)
    idea=registry.load_idea(settings.config_file.parent);idea_id=uuid.uuid5(registry.NAMESPACE,idea.digest)
    model=ModelStub([{'action':'search_catalog','query':'','limit':2},
        {'action':'record_note','idea_id':str(idea_id),'kind':'limitation','text':'Labeled insufficient evidence; no strategy is qualified.'}])
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings)
        first=await graph.step(settings,tools=client,inference=model)
        assert first['decisions']==1 and first['state']=='active'
        second=await graph.step(settings,tools=client,inference=model)
        assert second['decisions']==2
        final=await graph.step(settings,tools=client,inference=model)
        assert final['state']=='completed' and not final['qualification_eligible']
        again=await graph.step(settings,tools=client,inference=model)
        assert again['reason']=='unchanged_backlog_already_processed' and len(model.calls)==2
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM research_note').fetchone()['n']==2
        assert conn.execute('SELECT count(*) AS n FROM checkpoints').fetchone()['n']>2
        assert conn.execute("SELECT count(*) AS n FROM checkpoint_blobs WHERE type NOT IN ('json','empty')").fetchone()['n']==0
        assert conn.execute("SELECT state FROM research_graph_task").fetchone()['state']=='completed'


def test_checkpoint_serde_rejects_arbitrary_constructor_pickle_and_oversize():
    serde=graph_spec.JSONSerializer();value={'request':{'action':'read_notes'},'n':1,'missing':None}
    assert serde.loads_typed(serde.dumps_typed(value))==value
    with pytest.raises(ValueError):serde.loads_typed(('pickle',b'ignored'))
    with pytest.raises(ValueError):serde.dumps_typed({'text':'x'*65536})
    with pytest.raises(TypeError):serde.dumps_typed(Path('/no/file'))
    from peritus.research.tool_contracts import ReadNotes
    assert 'kind' not in ReadNotes(action='read_notes',idea_id=uuid.uuid4()).model_dump(mode='json')


@pytest.mark.asyncio
async def test_committed_tool_reply_loss_replays_original_logical_id_without_second_effect(settings):
    from peritus.research.tool_client import ToolUnavailable
    settings=await admitted(settings)
    idea=registry.load_idea(settings.config_file.parent);idea_id=uuid.uuid5(registry.NAMESPACE,idea.digest)
    model=ModelStub([{'action':'record_note','idea_id':str(idea_id),'kind':'limitation','text':'This labeled negative conclusion must be recorded only once.'}])
    async with make_pool(settings.database_dsn) as pool:
        class Lost(ToolStub):
            lost=False
            async def call(self,identity,payload,**kwargs):
                result=await super().call(identity,payload,**kwargs)
                if payload['action']=='record_note' and not self.lost:
                    self.lost=True;raise ToolUnavailable('fixture lost committed reply')
                return result
        client=Lost(pool,settings)
        with pytest.raises(ToolUnavailable):await graph.step(settings,tools=client,inference=model)
        resumed=await graph.step(settings,tools=client,inference=model)
        assert resumed['decisions']==1
        final=await graph.step(settings,tools=client,inference=model);assert final['state']=='completed'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM research_note').fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM research_tool_call WHERE action='record_note'").fetchone()==(2,)
    assert len(model.calls)==1


@pytest.mark.asyncio
async def test_actual_singleton_backend_loss_cancels_graph_before_any_tool_effect(settings):
    settings=await admitted(settings);started=asyncio.Event();backend={}
    class Blocked(ModelStub):
        async def complete(self,*args,**kwargs):
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                backend['pid']=conn.execute("SELECT owner_pid FROM research_graph_task WHERE state='active'").fetchone()['owner_pid']
            started.set();await asyncio.Event().wait()
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings);task=asyncio.create_task(graph.step(settings,tools=client,inference=Blocked([])))
        await asyncio.wait_for(started.wait(),4)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            assert conn.execute('SELECT pg_terminate_backend(%s)',(backend['pid'],)).fetchone()==(True,)
        with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(task,3)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM research_note').fetchone()==(0,)
        assert conn.execute("SELECT state FROM research_graph_task").fetchone()==('active',)


@pytest.mark.asyncio
async def test_model_and_agent_sql_grants_keep_evaluator_evidence_and_funding_inaccessible(settings):
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_agent')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            assert conn.execute('SELECT * FROM checkpoints').fetchall()==[]
            assert conn.execute('SELECT research_graph_health() AS value').fetchone()['value']['research_running'] is False
            for sql in ('SELECT * FROM artifact','SELECT * FROM research_web_operation','SELECT * FROM llm_request',
                "UPDATE control SET research_running=true",'SELECT * FROM shadow_publication'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_bounded_model_deferral_records_no_new_operation_identity_or_infinite_checkpoint_growth(settings):
    settings=await admitted(settings)
    class Deferred:
        def __init__(self):self.calls=[]
        async def complete(self,identity,*args,**kwargs):
            self.calls.append(identity);return {'status':'waiting','code':'model_deferred','retry_at':None}
    model=Deferred()
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings)
        for _ in range(graph_spec.MAX_DEFERRALS):result=await graph.step(settings,tools=client,inference=model)
        assert result['reason']=='technical_deferrals_exhausted'
        result=await graph.step(settings,tools=client,inference=model)
        assert result['state']=='completed' and len(set(model.calls))==1
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM checkpoints').fetchone()[0]<256


@pytest.mark.asyncio
@pytest.mark.parametrize('defer',[False,True])
async def test_queued_original_job_then_source_review_uses_fresh_context_and_scoped_durable_note(settings,monkeypatch,defer):
    from peritus.research import jobs
    from test_research_jobs import queued
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    job,candidate,_=await queued(settings)
    class Lifecycle(ModelStub):
        async def complete(self,identity,messages,**kwargs):
            self.calls.append((identity,messages,kwargs));self.saved.setdefault(identity,None)
            if kwargs['contract']=='research_review':
                reviews=[c for c in self.calls if c[2]['contract']=='research_review']
                if defer and len(reviews)==1:return {'status':'waiting','code':'model_deferred','retry_at':None}
                if defer:assert len(reviews)==2 and reviews[0]==reviews[1]
                value=json.loads(messages[0]['content']);run_id=value['artifact']['run_id']
                assert set(value)=={'specification','review_instruction','artifact'} and 'recent' not in value
                return {'status':'completed','result':{'recommendation':'wait_for_evidence','referenced_runs':[run_id],
                    'rationale':'Retained source mechanics do not establish financial or future execution acceptance.',
                    'evidence_gaps':['Labeled sparse native history is insufficient for financial qualification.']}}
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                row=conn.execute('SELECT * FROM research_run_job WHERE id=%s',(job,)).fetchone()
            if row['state']!='completed':request={'action':'read_job','job_id':str(job)}
            elif not any(c[2].get('contract')=='research_review' for c in self.calls):request={'action':'read_run','run_id':str(row['run_id'])}
            else:request={'action':'record_note','idea_id':str(candidate['idea_id']),'kind':'limitation','text':'Sparse original evidence remains unqualified; preserve every negative result.'}
            return {'status':'completed','result':{'request':request,'rationale':'Use original durable evidence rather than fabricating financial acceptance.'}}
    # Complete the real native worker before graph admission: it uses its own
    # singleton and the same historical fixture, with no claimed accepted days.
    result=await jobs.work(settings,job);assert result['state']=='completed'
    model=Lifecycle([])
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings)
        for _ in range(6):
            before=len(model.calls)
            outcome=await graph.step(settings,tools=client,inference=model)
            assert len(model.calls)-before<=1
            if outcome['state']=='completed':break
        assert outcome['state']=='completed'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        review=conn.execute("SELECT text FROM research_note WHERE kind='source_review'").fetchone()
        assert review and json.loads(review['text'])['review']['referenced_runs']==[result['run_id']]


@pytest.mark.asyncio
async def test_graph_grounded_opportunity_yields_serial_owner_to_real_scheduled_worker(settings,monkeypatch):
    from peritus.research import jobs
    from test_experiment_proposals import original_card,request
    from test_private_evaluation import add_native
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    async with make_pool(settings.database_dsn) as pool:
        note,_=await original_card(pool,settings)
        begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
        await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
        model=ModelStub([{'action':'read_research_memory','query':'momentum'}])
        client=ToolStub(pool,settings)
        first=await graph.step(settings,tools=client,inference=model)
        memory=uuid.uuid5(uuid.UUID(first['task_id']),'tool/0')
        model.requests.append(request(note,memory,analysis='edge_screen'))
        proposed=await graph.step(settings,tools=client,inference=model)
        assert proposed['state']=='waiting' and len(model.calls)==2
        pending=await graph.step(settings,tools=client,inference=model)
        assert pending['state']=='waiting' and pending['reason']=='serial_admission_pending' and len(model.calls)==2
        completed=await jobs.work(settings,scheduled=True)
        assert completed['state']=='completed' and completed['outcome']=='insufficient_evidence'
        acknowledged=await graph.step(settings,tools=client,inference=model)
        assert acknowledged['reason']=='proposal_admitted' and len(model.calls)==2
        concluded=await graph.step(settings,tools=client,inference=model)
        assert concluded['state']=='completed' and concluded['task_id']==first['task_id'] and len(model.calls)==2
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        job=conn.execute('SELECT * FROM research_run_job').fetchone()
        assert job['attempt']==1 and job['engineering_hash']==graph_spec.identity(Path.cwd())
        assert conn.execute('SELECT count(*) AS n FROM research_job_result').fetchone()['n']==1


@pytest.mark.asyncio
async def test_prepares_one_following_experiment_during_the_original_serial_compute(settings,monkeypatch):
    from peritus.research import jobs
    from peritus.research.job_fence import singleton
    from test_experiment_proposals import original_card,request
    from test_private_evaluation import add_native

    settings=await admitted(settings)
    monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    reached_compute=asyncio.Event()
    resume_compute=asyncio.Event()
    isolated=jobs.run.isolated

    async def pause_first_compute(*args,**kwargs):
        if kwargs.get('kind')=='factor_screen' and not reached_compute.is_set():
            reached_compute.set()
            await asyncio.wait_for(resume_compute.wait(),30)
        return await isolated(*args,**kwargs)

    monkeypatch.setattr(jobs.run,'isolated',pause_first_compute)
    async with make_pool(settings.database_dsn) as pool:
        first_card,_=await original_card(pool,settings)
        next_card,_=await original_card(pool,settings,title='A distinct reversal conjecture on a causal price decline',
            prediction='A sampled price decline followed by recovery predicts different next-horizon returns.')
        client=ToolStub(pool,settings)
        model=ModelStub([{'action':'read_research_memory','query':'momentum'}])
        first=await graph.step(settings,tools=client,inference=model)
        model.requests.append(request(first_card,uuid.uuid5(uuid.UUID(first['task_id']),'tool/0'),analysis='edge_screen'))
        assert (await graph.step(settings,tools=client,inference=model))['state']=='waiting'
        async with singleton(settings.database_dsn) as worker_guard:
            assert worker_guard is not None
            assert (await graph.step(settings,tools=client,inference=model))['reason']=='research_or_retention_active'
        worker=asyncio.create_task(jobs.work(settings,scheduled=True))
        try:
            await asyncio.wait_for(reached_compute.wait(),30)
            assert (await graph.step(settings,tools=client,inference=model))['reason']=='proposal_admitted'
            assert (await graph.step(settings,tools=client,inference=model))['state']=='completed'
            next_model=ModelStub([{'action':'read_research_memory','query':'momentum'}])
            following=await graph.step(settings,tools=client,inference=next_model)
            assert following['task_id']!=first['task_id']
            next_model.requests.append(request(next_card,uuid.uuid5(uuid.UUID(following['task_id']),'tool/0'),
                analysis='edge_screen',parameters={'feature':'price_reversal','lookback_minutes':15,'horizon_minutes':15,'top_n':3}))
            assert (await graph.step(settings,tools=client,inference=next_model))['state']=='waiting'
            for _ in range(graph_spec.MAX_DEFERRALS+1):
                pending=await graph.step(settings,tools=client,inference=next_model)
                assert pending['reason']=='queued_behind_original_job'
            assert len(next_model.calls)==2
            assert (await jobs.work(settings,scheduled=True))['reason']=='research_or_retention_active'
            async with pool.connection() as conn:
                assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==1
        finally:
            resume_compute.set()
            original=await worker
        assert original['state']=='completed'
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        assert (await graph.step(settings,tools=client,inference=next_model))['reason']=='proposal_admitted'
        assert (await graph.step(settings,tools=client,inference=next_model))['state']=='completed'
        async with pool.connection() as conn:
            ledger=await (await conn.execute('SELECT state,attempt FROM research_run_job ORDER BY created_at')).fetchall()
            assert ledger==[{'state':'completed','attempt':1}]*2


@pytest.mark.asyncio
async def test_blocked_exhausted_proposal_returns_to_same_graph_and_corrects_with_original_remaining_budget(settings,monkeypatch):
    from peritus.research import jobs
    from test_experiment_proposals import original_card,request
    from test_private_evaluation import add_native
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        note,receipt=await original_card(pool,settings)
        await tools.call(pool,settings,uuid.uuid4(),request(note,receipt,analysis='edge_screen'))
        async def failed(*args,**kwargs):raise RuntimeError('Labeled exhausted original calculation')
        with monkeypatch.context() as patch:
            patch.setattr(jobs.run,'compute',failed)
            for _ in range(2):
                with pytest.raises(RuntimeError):await jobs.work(settings,scheduled=True)
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            old=conn.execute('SELECT * FROM research_run_job').fetchone()
            assert old['attempt']==2 and old['state']=='technical_failure'
        model=ModelStub([{'action':'read_research_memory','query':'momentum'}]);client=ToolStub(pool,settings)
        first=await graph.step(settings,tools=client,inference=model)
        memory=uuid.uuid5(uuid.UUID(first['task_id']),'tool/0')
        model.requests.append(request(note,memory,analysis='edge_screen'))
        rejected=await graph.step(settings,tools=client,inference=model)
        assert rejected['state']=='active' and rejected['decisions']==2 and len(model.calls)==2
        corrected=request(note,memory,analysis='edge_screen',parameters={'feature':'steady_return_fraction','lookback_minutes':30,'horizon_minutes':15,'top_n':3})
        model.requests.append(corrected)
        retry=await graph.step(settings,tools=client,inference=model)
        assert retry['state']=='waiting' and retry['decisions']==3 and retry['task_id']==first['task_id']
        prompt=json.loads(model.calls[-1][1][0]['content'])
        feedback=prompt['recent'][-1]
        assert feedback['action']=='tool_rejected' and 'original_technical_attempts_exhausted' in feedback['data']['blockers']
        assert 'cannot reopen' in feedback['data']['correction']
        assert prompt['exhausted_calculations'][0]['original_job_id']==str(old['id'])
        assert not feedback['data']['evidence_accepted']
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        assert (await graph.step(settings,tools=client,inference=model))['reason']=='proposal_admitted'
        final=await graph.step(settings,tools=client,inference=model)
        assert final['state']=='completed' and final['decisions']==3 and len(model.calls)==3
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert conn.execute('SELECT * FROM research_run_job WHERE id=%s',(old['id'],)).fetchone()==old
            assert conn.execute('SELECT count(*) AS n FROM research_round_trial').fetchone()['n']==2
            assert conn.execute('SELECT count(*) AS n FROM research_job_result').fetchone()['n']==1


@pytest.mark.asyncio
async def test_pending_serial_admission_waits_boundedly_without_another_model_call_or_new_trial(settings):
    from test_experiment_proposals import original_card,request
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,_=await original_card(pool,settings)
        model=ModelStub([{'action':'read_research_memory','query':'momentum'}]);client=ToolStub(pool,settings)
        first=await graph.step(settings,tools=client,inference=model)
        memory=uuid.uuid5(uuid.UUID(first['task_id']),'tool/0');model.requests.append(request(note,memory,analysis='edge_screen'))
        assert (await graph.step(settings,tools=client,inference=model))['state']=='waiting'
        for _ in range(graph_spec.MAX_DEFERRALS):last=await graph.step(settings,tools=client,inference=model)
        assert last['reason']=='serial_admission_unavailable' and len(model.calls)==2
        final=await graph.step(settings,tools=client,inference=model)
        assert final['state']=='completed' and final['decisions']==2
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM research_run_job').fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM research_round_trial').fetchone()==(0,)


@pytest.mark.asyncio
async def test_same_rejected_serial_proposal_stops_without_dispatch_or_allowance_extension():
    from test_experiment_proposals import request as experiment
    request=experiment(str(uuid.uuid4()),str(uuid.uuid4()))
    request=graph.TOOL_REQUEST.validate_json(canonical(request),strict=True).model_dump(mode='json')
    runtime=graph.Runtime(None,None,None,None)
    result=await runtime.validate({'status':'proposed','proposal':{'request':request},
        'recent':[{'action':'tool_rejected','data':{'request_hash':graph.digest(request)}}]})
    assert result=={'status':'record','reason':'unchanged_tool_policy_rejection'}


@pytest.mark.asyncio
async def test_database_dump_and_checkpoint_restore_resume_same_model_operation_and_prune_only_terminal_context(settings,tmp_path):
    import subprocess
    from peritus.operations.maintenance import prune_graph_context
    settings=await admitted(settings)
    idea=registry.load_idea(settings.config_file.parent);idea_id=uuid.uuid5(registry.NAMESPACE,idea.digest)
    model=ModelStub([{'action':'search_catalog','limit':2},
        {'action':'record_note','idea_id':str(idea_id),'kind':'limitation','text':'DB restore reuses the original task, paid identity and durable conclusion.'}])
    async with make_pool(settings.database_dsn) as pool:
        first=await graph.step(settings,tools=ToolStub(pool,settings),inference=model)
    dump=tmp_path/'graph.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        await graph.step(settings,tools=ToolStub(pool,settings),inference=model)
        final=await graph.step(settings,tools=ToolStub(pool,settings),inference=model)
        assert final['state']=='completed' and final['task_id']==first['task_id'] and len(model.calls)==2
    source=Path('deploy/restore-check.sh').read_text()
    start=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='063_graph_model_admission.sql')")
    end=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='022_model_operations.sql')",start)
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert await prune_graph_context(conn,datetime.now(timezone.utc)+timedelta(days=2))==1
            assert not await (await conn.execute('SELECT 1 FROM checkpoints')).fetchone()
    with psycopg.connect(settings.database_dsn) as conn:
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():conn.execute('DELETE FROM research_graph_task')


@pytest.mark.asyncio
async def test_actual_agent_grant_recipe_can_persist_library_checkpoint_without_schema_or_evidence_authority(settings):
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.checkpoint.base import empty_checkpoint
    from peritus.research.job_fence import singleton
    from test_web_sources import start_task
    settings=await admitted(settings)
    async with singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings)
        conn=guard.connection
        async with conn.transaction(force_rollback=True):
            await conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            # Reuse the actual recipe, including its column revocations.
            # The pure sync parser emits the same SQL on a sync DB connection;
            # prepare grants there in a rollback-only transaction, then verify
            # metadata and agent SQL separately in this async owner transaction.
            import re
            source=re.sub(r'--[^\n]*','',Path('deploy/permissions.sql').read_text())
            for statement in source.split(';'):
                match=re.fullmatch(r'(GRANT .* TO|REVOKE .* FROM) ([A-Za-z_,]+)',statement.strip(),re.S)
                if match and 'peritus_agent' in match[2].split(','):await conn.execute(match[1]+' '+ROLE)
            await conn.execute(f'SET LOCAL ROLE {ROLE}')
            saver=AsyncPostgresSaver(conn,serde=graph_spec.JSONSerializer())
            checkpoint=empty_checkpoint();checkpoint['channel_values']={'task_id':str(task),'compact':{'n':1}}
            checkpoint['channel_versions']={'task_id':'1','compact':'1'}
            config=await saver.aput({'configurable':{'thread_id':str(task),'checkpoint_ns':''}},checkpoint,
                {'source':'input','step':-1,'parents':{}},checkpoint['channel_versions'])
            recovered=await saver.aget_tuple(config)
            assert recovered.checkpoint['channel_values']['compact']=={'n':1}
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                async with conn.transaction():await conn.execute('CREATE TABLE forbidden_graph_ddl(id int)')


@pytest.mark.asyncio
@pytest.mark.parametrize('interrupted',[False,True])
async def test_idle_planner_releases_worker_lock_before_connection_teardown(settings,monkeypatch,interrupted):
    from contextlib import asynccontextmanager
    from peritus.research import job_fence
    singleton=job_fence.singleton
    checked=[]
    @asynccontextmanager
    async def delay_close(dsn,**options):
        async with singleton(dsn,**options) as planner:
            try:yield planner
            finally:
                # Delay the session disconnect. The next worker must not need
                # to wait for PostgreSQL to observe a closed client socket.
                async with singleton(dsn) as worker:
                    checked.append(worker is not None)
    monkeypatch.setattr(job_fence,'singleton',delay_close)
    try:
        async with job_fence.planning_fence(settings.database_dsn) as (guard,overlap):
            assert guard is not None and not overlap
            async with singleton(settings.database_dsn) as worker:assert worker is None
            if interrupted:raise asyncio.CancelledError
    except asyncio.CancelledError:
        assert interrupted
    assert checked==[True]
