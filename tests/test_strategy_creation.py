"""Adversarial and integration checks for bounded invention; all models are fake."""
from datetime import datetime,timedelta,timezone
import json
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.research import graph,graph_spec,ideation,discovery,tools
from peritus.research.files import canonical
from peritus.research.inference_wire import Envelope
from peritus.research.tool_contracts import HypothesisCard
from test_research_graph import ToolStub,admitted
from test_research_memory import card


def draft(**changes):
    return {'question':'Does momentum persistence distinguish sustained repricing from a single causal price jump?',
        'mechanism':'Persistent demand may leave a steadier minute price path than isolated repricing with the same trailing return.',
        'prediction':'A steadier causal path should behave differently from a single jump after the same costs and horizon.',
        'reference':'The causal minute price path before each decision.',
        'essential_setup':'A complete observed price path with positive changes.',
        'trigger':'Relative persistence of positive versus negative minute changes.',
        'directional_behavior':'Long-only ranking by sustained positive price changes.',
        'temporal_structure':'Observed persistence precedes delayed entry and a fixed planned exit.',
        'required_inputs':['causal_prices'],'horizon_minutes':15,
        'falsifier':'Reject this implementation if complete comparable paths do not distinguish net outcomes after the required costs.',
        'competing_explanation':'A single repricing jump, rather than sustained demand, explains the same trailing return.',
        'discriminating_test':'Compare persistence and trailing return on the same complete causal cohort before interpreting any net result.',
        'source_ids':[],**changes}


def batch(*drafts):
    return {'hypotheses':list(drafts),'selected_index':0 if drafts else None,
        'selection_reason':'The observable path permits a direct discriminating test of the competing explanation.' if drafts else '',
        'no_idea_reason':'' if drafts else 'No coherent new causal hypothesis can be stated on the available observations.'}


def generation(**changes):
    return {'version':ideation.VERSION,'ordinal':0,'mode':'open','brief':{
        'market':'Supported long-only SOL cohort.','observations':['causal_prices'],
        'constraints':['No generated code or risk changes.'],'recent_questions':['An unranked prior question.'],
        'source_observations':[{'source_id':str(uuid.uuid4()),'claim':'An unverified external observation.',
            'url':'https://example.org/observation','pnl_leaderboard':'SECRET_WINNER'}]},**changes}


def test_invention_is_an_explicit_projection_without_recipe_or_outcome_priming():
    value=generation(program='SECRET_BASELINE',scoped_notes='SECRET_LOSER',backlog={'winner':'SECRET_WINNER'})
    value['brief']['performance']='SECRET_PNL'
    open_prompt=ideation.invention_prompt(value)
    assert open_prompt['context']['source_observations']==[]
    seeded=ideation.invention_prompt(value|{'mode':'research_seeded'})
    assert seeded['context']['source_observations'][0]['claim']=='An unverified external observation.'
    for prompt in (open_prompt,seeded):
        assert 'SECRET_' not in canonical(prompt).decode()
        assert set(prompt['context'])=={'market','observations','constraints','recent_questions','mode','source_observations'}
        assert len(canonical(prompt))<graph_spec.MAX_CONTEXT
        for name in discovery.input_review({'required_inputs':[]})['canonical_names']:
            assert name in prompt['instruction']


def test_shortlist_is_bounded_empty_is_honest_and_parameter_changes_are_not_core_novelty():
    assert ideation.StrategyDrafts.model_validate(batch()).hypotheses==[]
    one=ideation.StrategyDrafts.model_validate(batch(draft())).hypotheses[0]
    assert ideation.core_hash(one.model_dump())==ideation.core_hash(draft(question='A renamed question cannot establish a new core.',horizon_minutes=30))
    for changed in (batch(*[draft()]*4),batch(draft(),draft(question='A different question with the identical essential core.')),
        batch()|{'no_idea_reason':''},batch(draft())|{'selected_index':2},batch(draft())|{'capital':1}):
        with pytest.raises(ValueError):ideation.StrategyDrafts.model_validate(changed)


@pytest.mark.parametrize('change',[{'profile':'routine'},{'decision':1},{'decision':8},{'profile':'review'}])
def test_invention_cannot_use_extra_decisions_or_change_the_provider_profile(change):
    payload={'operation_id':str(uuid.uuid4()),'contract':'strategy_drafts','profile':'research',
        'messages':[{'role':'user','content':'A labeled bounded invention fixture.'}],
        'cycle_id':str(uuid.uuid4()),'decision':0}
    assert Envelope.model_validate_json(canonical(payload)).decision==0
    with pytest.raises(ValueError):Envelope.model_validate_json(canonical(payload|change))


def test_diverse_retrieval_fills_capacity_without_lineage_bans_or_winner_ranking():
    rows=[{'owner':'a','i':i} for i in range(8)]+[{'owner':'b','i':9}]
    assert [r['owner'] for r in ideation.diverse(rows,5,lambda r:r['owner'])]==['a','b','a','a','a']
    assert len(ideation.diverse(rows[:8],5,lambda r:r['owner']))==5


@pytest.mark.asyncio
async def test_immediate_input_rejection_does_not_wait_for_a_nonexistent_worker_receipt():
    from test_experiment_proposals import request as experiment_request
    runtime=graph.Runtime(None,None,None,None)
    request=experiment_request(uuid.uuid4(),uuid.uuid4())
    reply={'action':'propose_experiment','data':{'state':'blocked_evidence','proposal_id':str(uuid.uuid4()),
        'blockers':['required_inputs_not_bound_to_reviewed_capture']}}
    result=await runtime.evaluate({'status':'acted','reply':reply,'request':request,'step':3,'recent':[]})
    assert result['status']=='continue' and result['step']==4 and 'pending_proposal_id' not in result
    assert result['recent'][-1]['data']['blockers']==reply['data']['blockers']
    review=discovery.input_review({'required_inputs':[{'name':'causal_prices'},{'name':'independent buyers'}]})
    assert review['bindings']==['causal_prices',None] and review['unbound_inputs']==['independent buyers']
    assert not review['data_availability_accepted']


@pytest.mark.asyncio
async def test_repeated_immutable_reads_are_rejected_without_rpc_and_stop_if_repeated_again():
    from peritus.research.tool_contracts import TOOL_REQUEST
    request=TOOL_REQUEST.validate_json(canonical({'action':'read_run','run_id':str(uuid.uuid4())})).model_dump(mode='json')
    runtime=graph.Runtime(None,None,None,None)
    result=await runtime.act({'status':'validated','request':request,'completed_reads':[request]})
    assert result['reply']['data']['code']=='unchanged_read_already_processed'
    assert not result['reply']['data']['evidence_accepted']
    stopped=await runtime.validate({'status':'proposed','proposal':{'request':request},'recent':[result['reply']]})
    assert stopped['reason']=='unchanged_tool_policy_rejection'


class CreativeModel:
    def __init__(self,*,empty=False,corrupt=None):self.calls=[];self.saved={};self.empty=empty;self.corrupt=corrupt
    async def complete(self,identity,messages,**kwargs):
        prompt=json.loads(messages[0]['content']);self.calls.append((identity,prompt,kwargs))
        if identity not in self.saved:
            if kwargs['contract']=='strategy_drafts':
                assert 'program' not in prompt and 'shared_memory' not in prompt and kwargs['decision']==0
                alternative=draft(question='Could a causal price decline reflect temporary pressure rather than continuing demand?',
                    mechanism='Temporary selling pressure may cause short-lived negative repricing before liquidity demand normalizes.',
                    reference='The causal observed price decline before ranking.',
                    trigger='A relative negative price displacement precedes entry.',
                    directional_behavior='Long-only ranking of relative causal price declines.')
                result=batch() if self.empty else batch(draft(),alternative)
            else:
                working=prompt.get('working_card')
                if prompt.get('resolved_experiments'):
                    result={'request':{'action':'record_note','idea_id':prompt['backlog']['idea_id'],'kind':'limitation',
                        'text':'Labelled fixture: the original calculation is resolved and no distinct measurement is justified.'},
                        'rationale':'Reuse is not another trial; this fixture chooses a scoped limitation within the same allowance.'}
                elif working:
                    from test_experiment_proposals import request
                    data=working['data'];experiment=request(data['note_id'],data['memory_call_id'])
                    if prompt.get('research_plan',{}).get('version')=='bounded_research_agenda_v2':experiment['analysis']='edge_screen'
                    result={'request':experiment,
                        'rationale':'Test the grounded original conjecture without claiming novel lineage or financial acceptance.'}
                else:
                    chosen=prompt['invention']['selected_draft'];original=chosen['draft']
                    memory=next(r['data'] for r in [*prompt['recent'],*prompt.get('memory_receipts',[])]
                        if r.get('action')=='read_research_memory')
                    idea=memory['ideas'][0]['idea_id']
                    value=card(idea,mechanism=original['mechanism'],prediction=original['prediction'],
                        falsifier=original['falsifier'],horizon_minutes=original['horizon_minutes'],
                        required_inputs=[{'name':n,'available_before_decision':'Only original observations available before the causal decision.'}
                            for n in original['required_inputs']],
                        invention={'draft_note_id':chosen['note_id'],
                            'selection_reason':'The original causal path admits an observable discriminating test.',
                            'material_difference':'Persistence rather than a single trailing-return jump is the explicit question; no new family is claimed.'})
                    if self.corrupt=='inputs':value['required_inputs'][0]['name']='physical_quote_depth'
                    elif self.corrupt:value[self.corrupt]='A silently rewritten causal claim after seeing the historical result.'
                    result={'request':{'action':'propose_hypothesis','memory_call_id':memory['memory_call_id'],'card':value},
                        'rationale':'Preserve the independent draft and ground its declared causal inputs using original retrieved memory.'}
            self.saved[identity]={'status':'completed','result':result}
        return self.saved[identity]


@pytest.mark.asyncio
@pytest.mark.parametrize('restricted',[False,True])
async def test_new_workflow_restarts_through_invention_card_and_real_serial_worker_in_three_decisions(settings,monkeypatch,restricted):
    from peritus.research import jobs
    from test_private_evaluation import add_native
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    model=CreativeModel()
    pool=make_pool(settings.database_dsn)
    if restricted:
        from test_capture_boundary import ROLE,install_grants
        from psycopg_pool import AsyncConnectionPool
        with psycopg.connect(settings.database_dsn) as conn:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
        async def configure(conn):
            await conn.execute(f'SET ROLE {ROLE}');await conn.commit()
        pool=AsyncConnectionPool(settings.database_dsn,open=False,min_size=1,max_size=3,
            kwargs={'row_factory':dict_row,'options':'-c timezone=UTC -c statement_timeout=5000'},configure=configure)
    async with pool:
        async with pool.connection() as conn:
            initial_revision=(await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']
        first=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        assert first['decisions']==1 and first['reason']=='original_drafts_retained'
        # Each invocation creates a fresh runtime/checkpoint connection.
        second=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        assert second['state']=='active' and second['decisions']==2 and second['reason']=='propose_hypothesis'
        third=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        assert third['state']=='waiting' and third['decisions']==3
        assert len(model.calls)==3 and [r[2]['decision'] for r in model.calls]==[0,1,2]
        await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        assert len(model.calls)==3
        assert (await jobs.work(settings,scheduled=True))['state']=='completed'
        await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        final=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        assert final['state']=='completed' and final['reason']=='proposal_admitted' and final['decisions']==3,final
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT research_graph_revision() AS r')).fetchone())['r']!=initial_revision
        # Actual new development evidence still admits a fresh bounded task.
        next_model=CreativeModel(empty=True)
        following=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=next_model)
        assert 'task_id' in following,following
        assert following['task_id']!=final['task_id'] and len(next_model.calls)==1
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        cards=conn.execute("SELECT id,text FROM research_note WHERE kind='hypothesis_card'").fetchall();assert len(cards)==1
        body=json.loads(cards[0]['text']);assert body['evidence']['invention']['discriminating_test']==draft()['discriminating_test']
        assert body['hypothesis']['mechanism']==draft()['mechanism']
        assert conn.execute('SELECT original_hypothesis_card(%s)',(cards[0]['id'],)).fetchone()['original_hypothesis_card']
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==1
        assert conn.execute('SELECT attempt FROM research_run_job').fetchone()['attempt']==1
        notes=[json.loads(r['text']) for r in conn.execute("SELECT text FROM research_note WHERE kind='finding'").fetchall()]
        assert len([n for n in notes if n.get('version')=='strategy_draft_v1'])==2
        assert conn.execute('SELECT authorized_capital,execution_mode FROM control').fetchone()=={'authorized_capital':0,'execution_mode':'disabled'}


@pytest.mark.asyncio
async def test_note_id_in_closest_ideas_corrects_with_original_memory_and_same_decision_allowance(settings):
    from copy import deepcopy
    settings=await admitted(settings)
    class Correcting(CreativeModel):
        async def complete(self,identity,messages,**kwargs):
            reply=await super().complete(identity,messages,**kwargs)
            if kwargs['decision']==1:
                prompt=json.loads(messages[0]['content']);reply=deepcopy(reply)
                reply['result']['request']['card']['closest_ideas']=[prompt['invention']['selected_draft']['note_id']]
            elif kwargs['decision']==2:
                prompt=json.loads(messages[0]['content']);feedback=prompt['recent'][-1]['data']
                assert feedback['code']=='hypothesis_reference_type_mismatch'
                assert feedback['invalid_fields']==['closest_ideas']
                assert reply['result']['request']['card']['closest_ideas']==feedback['allowed_references']['closest_ideas']
            return reply
    model=Correcting()
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False)
        first=await graph.step(settings,tools=client,inference=model)
        rejected=await graph.step(settings,tools=client,inference=model)
        assert rejected['task_id']==first['task_id'] and rejected['decisions']==2 and rejected['reason']=='tool_rejected'
        corrected=await graph.step(settings,tools=client,inference=model)
        assert corrected['task_id']==first['task_id'] and corrected['decisions']==3 and corrected['reason']=='propose_hypothesis'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM research_tool_call WHERE action='propose_hypothesis'").fetchone()==(1,)
        assert conn.execute('SELECT count(*) FROM research_graph_task').fetchone()==(1,)
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM research_round_trial').fetchone()==(0,)
    assert len(model.calls)==3


@pytest.mark.asyncio
async def test_empty_attempt_is_recorded_once_without_trials_or_an_unchanged_backlog_paid_loop(settings):
    settings=await admitted(settings);model=CreativeModel(empty=True)
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False)
        assert (await graph.step(settings,tools=client,inference=model))['reason']=='no_coherent_hypothesis'
        final=await graph.step(settings,tools=client,inference=model)
        assert final['state']=='completed' and final['decisions']==1
        repeat=await graph.step(settings,tools=client,inference=model)
        assert repeat['reason']=='unchanged_backlog_already_processed' and len(model.calls)==1
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0
            task=await (await conn.execute('SELECT idea_id FROM research_graph_task WHERE id=%s',(final['task_id'],))).fetchone()
            next_generation=await ideation.agenda(conn,task['idea_id'])
            assert next_generation['ordinal']==1 and next_generation['mode']=='research_seeded'


@pytest.mark.asyncio
@pytest.mark.parametrize('advance',[True,False])
async def test_early_limitation_reviews_original_alternate_once_inside_the_same_task(settings,monkeypatch,advance):
    from peritus.research import jobs
    from test_private_evaluation import add_native

    settings=await admitted(settings)
    monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})

    class AlternateModel(CreativeModel):
        def __init__(self):
            super().__init__()
            self.decisions=[]

        async def complete(self,identity,messages,**kwargs):
            decision=kwargs['decision']
            self.decisions.append(decision)
            prompt=json.loads(messages[0]['content'])
            if decision in (1,2):
                request={'action':'record_note','idea_id':prompt['backlog']['idea_id'],'kind':'limitation',
                    'text':f'Labelled fixture limitation at decision {decision}: no faithful test for this original mechanism.'}
                if decision==2:
                    alternate=prompt['alternate_review']
                    assert len(alternate['drafts'])==1
                    assert 'limitation at decision 1' in alternate['limitation_excerpt']
                    assert alternate['drafts'][0]['note_id']!=prompt['invention']['selected_draft']['note_id']
                    self.alternate_id=alternate['drafts'][0]['note_id']
                    if advance:
                        request={'action':'read_notes','idea_id':prompt['backlog']['idea_id'],'kind':'finding',
                            'note_id':self.alternate_id,'limit':1}
                return {'status':'completed','result':{'request':request,
                    'rationale':'Use only a materially distinct original draft and the remaining decisions.'}}
            if decision==3:
                assert 'alternate_review' not in prompt
                assert prompt['working_draft']['note_id']==self.alternate_id
                prompt['invention']['selected_draft']=prompt['working_draft']
                messages=[{'role':'user','content':canonical(prompt).decode()}]
            return await super().complete(identity,messages,**kwargs)

    model=AlternateModel()
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False)
        first=await graph.step(settings,tools=client,inference=model)
        review=await graph.step(settings,tools=client,inference=model)
        assert review['task_id']==first['task_id'] and review['reason']=='review_original_alternate_drafts'
        assert review['decisions']==2
        next_turn=await graph.step(settings,tools=client,inference=model)
        if advance:
            assert next_turn['reason']=='read_notes'
            assert (await graph.step(settings,tools=client,inference=model))['reason']=='propose_hypothesis'
            assert (await graph.step(settings,tools=client,inference=model))['reason']=='propose_experiment'
            assert (await jobs.work(settings,scheduled=True))['state']=='completed'
            assert model.decisions==[0,1,2,3,4]
        final=await graph.step(settings,tools=client,inference=model)
        if advance and final['state']!='completed':
            final=await graph.step(settings,tools=client,inference=model)
        assert final['state']=='completed' and final['task_id']==first['task_id']
        if not advance:
            assert final['decisions']==3 and model.decisions==[0,1,2]
            assert (await graph.step(settings,tools=client,inference=model))['reason']=='unchanged_backlog_already_processed'
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_graph_task')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==int(advance)


@pytest.mark.asyncio
async def test_unknown_delivery_reuses_original_draft_ids_and_first_model_slot(settings):
    settings=await admitted(settings);model=CreativeModel()
    class LostOnce(ToolStub):
        lost=False
        async def call(self,identity,payload,**kwargs):
            result=await super().call(identity,payload,**kwargs)
            if payload['action']=='record_note' and 'strategy_draft_v1' in payload['text'] and not self.lost:
                self.lost=True;return {'status':'unavailable'}
            return result
    async with make_pool(settings.database_dsn) as pool:
        client=LostOnce(pool,settings,legacy_context=False)
        first=await graph.step(settings,tools=client,inference=model)
        assert first['state']=='waiting' and first['decisions']==0
        resumed=await graph.step(settings,tools=client,inference=model)
        assert resumed['decisions']==1 and resumed['task_id']==first['task_id']
        assert len({c[0] for c in model.calls})==1 and {c[2]['decision'] for c in model.calls}=={0}
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM research_note WHERE text LIKE '%\"version\":\"strategy_draft_v1\"%'").fetchone()==(2,)
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(0,)


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['mechanism','prediction','falsifier','inputs'])
async def test_grounding_cannot_rewrite_a_preserved_draft_to_fit_past_results(settings,change):
    settings=await admitted(settings);model=CreativeModel(corrupt=change)
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False)
        await graph.step(settings,tools=client,inference=model)
        with pytest.raises(ValueError,match='cannot silently rewrite'):
            await graph.step(settings,tools=client,inference=model)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM research_note WHERE kind='hypothesis_card'").fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(0,)


@pytest.mark.asyncio
async def test_large_grounding_context_keeps_original_card_inside_the_existing_prompt_budget():
    class Guard:
        async def check(self):pass
    class Inference:
        async def complete(self,identity,messages,**kwargs):
            self.prompt=json.loads(messages[0]['content']);return {'status':'waiting'}
    model=Inference();runtime=graph.Runtime(None,model,Guard(),None)
    working={'action':'read_hypothesis_card','data':{'note_id':str(uuid.uuid4()),'memory_call_id':str(uuid.uuid4()),
        'card':{'hypothesis':{'mechanism':'x'*1000,'prediction':'x'*600,'falsifier':'x'*800},
            'evidence':{'retained_original_evidence':'x'*11000}}}}
    invented={'drafts':[{'note_id':str(uuid.uuid4()),'draft':draft()}],'selected_index':0,
        'selection_reason':'The competing explanation has a directly observable discriminator.'}
    state={'task_id':str(uuid.uuid4()),'step':3,'invention':invented,'working_card':working,'recent':[],
        'context':{'program':{'mechanism':'BASELINE_RECIPE'*100,'reviewed_primitives':{'momentum':'causal return'}},
            'backlog':{},'shared_memory':{'large_optional_summary':'x'*4000},
            'health':{'data':{'development_data_ready':True,'history_exception':{'unresolved_discovery_gaps':42}}},
            'idea_generation':{'unformalized_drafts':[]}}}
    await runtime.propose(state)
    assert model.prompt['working_card']==working
    assert model.prompt['invention']['selected_draft']==invented['drafts'][0]
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT
    assert 'BASELINE_RECIPE' not in canonical(model.prompt['specification']['program']).decode()


@pytest.mark.asyncio
@pytest.mark.parametrize('linked_draft',['selected','different',None])
async def test_related_card_cannot_hide_the_independent_draft_during_grounding(linked_draft):
    class Guard:
        async def check(self):pass
    class Inference:
        async def complete(self,identity,messages,**kwargs):
            self.prompt=json.loads(messages[0]['content']);return {'status':'waiting'}
    selected={'note_id':str(uuid.uuid4()),'draft':draft()}
    hypothesis={'mechanism':'An older, different hypothesis retained as related evidence.'}
    if linked_draft is not None:
        hypothesis['invention']={'draft_note_id':selected['note_id'] if linked_draft=='selected' else str(uuid.uuid4())}
    working={'action':'read_hypothesis_card','data':{'note_id':str(uuid.uuid4()),'card':{'hypothesis':hypothesis}}}
    model=Inference();runtime=graph.Runtime(None,model,Guard(),None)
    await runtime.propose({'task_id':str(uuid.uuid4()),'step':3,'working_card':working,'recent':[],
        'invention':{'drafts':[selected],'selected_index':0,'selection_reason':'Choose the preserved independent causal question.'},
        'context':{'program':{},'backlog':{},'health':{},'idea_generation':{}}})
    assert model.prompt['working_card']==working
    if linked_draft=='selected':assert 'selected_draft' not in model.prompt['invention']
    else:assert model.prompt['invention']['selected_draft']==selected


class Cursor:
    def __init__(self,value):self.value=value
    async def fetchone(self):return self.value
    async def fetchall(self):return self.value


class Connection:
    def __init__(self,values):self.values=iter(values);self.queries=[]
    async def execute(self,query,params=None):self.queries.append((query,params));return Cursor(next(self.values))


@pytest.mark.asyncio
async def test_ordinal_survives_legacy_source_rollback_and_seeding_uses_usage_and_domains_without_yield():
    used,unused,other=map(str,(uuid.uuid4(),uuid.uuid4(),uuid.uuid4()))
    history={'note_id':uuid.uuid4(),'text':canonical({'version':'strategy_draft_v1','draft':draft(source_ids=[used])}).decode(),
        'formalized':False}
    sources=[{'source_id':used,'url':'https://one.example/a','claim':'A retained claim.','excerpt':'An observation.','sha256':'a'*64},
        {'source_id':unused,'url':'https://one.example/b','claim':'Another retained claim.','excerpt':'Another observation.','sha256':'b'*64},
        {'source_id':other,'url':'https://two.example/c','claim':'An independent retained claim.','excerpt':'Independent observation.','sha256':'c'*64}]
    conn=Connection([{'generation':None},{'generation':{'version':ideation.VERSION,'ordinal':48}},[history],sources])
    result=await ideation.agenda(conn,uuid.uuid4())
    assert result['ordinal']==49 and result['mode']=='research_seeded' and result['review_due']
    assert [s['source_id'] for s in result['brief']['source_observations']]==[unused,other,used]
    assert result['unformalized_drafts'][0]['state']=='unformalized_untested'
    assert len(conn.queries)==4 and not any('research_run ' in q for q,p in conn.queries)


@pytest.mark.asyncio
@pytest.mark.parametrize('retrieved',['original','absent','changed_text','corrupt_receipt'])
async def test_an_older_unselected_draft_requires_exact_current_task_retrieval(retrieved):
    task,current,owner=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
    call=uuid.uuid5(task,'draft/1');identity=uuid.uuid5(call,'note')
    body={'version':'strategy_draft_v1','task_id':str(task),'index':1,'draft':draft(),'core_hash':ideation.core_hash(draft())}
    text=canonical(body).decode();result={'data':{'note_id':str(identity)}}
    row={'id':identity,'text':text,'idea_id':owner,'tool_call_id':call,'graph_task_id':str(task),
        'result':result,'result_hash':graph.digest(result)}
    notes=[] if retrieved=='absent' else [{'note_id':str(identity),'text':text if retrieved!='changed_text' else 'rewritten original'}]
    read={'data':{'notes':notes}}
    receipt={'result':read,'result_hash':'0'*64 if retrieved=='corrupt_receipt' else graph.digest(read)}
    value=card(owner,mechanism=draft()['mechanism'],prediction=draft()['prediction'],falsifier=draft()['falsifier'],
        required_inputs=[{'name':'causal_prices','available_before_decision':'Original complete history before the decision.'}],
        invention={'draft_note_id':str(identity),'selection_reason':'The retained original hypothesis has a useful discriminator.',
            'material_difference':'The causal persistence question remains untested, not a new family or allowance.'})
    conn=Connection([row,[receipt]])
    if retrieved=='original':
        selection=await ideation.original_selection(conn,HypothesisCard.model_validate_json(canonical(value)),current,owner)
        assert selection['original_task_id']==str(task) and selection['scope']=='untested_conjecture_not_semantic_novelty'
    else:
        with pytest.raises(ValueError,match='original current-task retrieval'):
            await ideation.original_selection(conn,HypothesisCard.model_validate_json(canonical(value)),current,owner)


@pytest.mark.asyncio
async def test_exact_note_retrieval_survives_ambiguous_sketch_churn_without_widening_owner_scope(settings):
    from peritus.research.tool_contracts import TOOL_REQUEST
    from peritus.research import registry
    payload={'action':'read_notes','idea_id':str(uuid.uuid4())}
    # An omitted new filter preserves old stable request hashes.
    normalized=TOOL_REQUEST.validate_json(canonical(payload)).model_dump(mode='json')
    assert 'note_id' not in normalized and 'kind' not in normalized
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            owner=await registry.register_idea(conn,registry.load_idea(settings.config_file.parent))
        original=await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(owner),
            'kind':'finding','text':'An original untested sketch with an ambiguous repeated question.'})
        note=str(original['data']['note_id'])
        for index in range(12):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(owner),
                'kind':'finding','text':f'An ambiguous repeated question in a newer untested sketch {index}.'})
        exact=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_notes','idea_id':str(owner),
            'note_id':note,'kind':'finding','limit':1})
        assert [row['note_id'] for row in exact['data']['notes']]==[note]
        empty=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_notes','idea_id':str(uuid.uuid4()),
            'note_id':note,'kind':'finding','limit':1})
        assert empty['data']['notes']==[]


@pytest.mark.asyncio
@pytest.mark.parametrize('action',['read_job','read_research_memory','read_notes'])
async def test_mutable_status_and_memory_reads_remain_refreshable_within_the_original_allowance(action):
    class Guard:
        async def check(self):pass
    class Client:
        calls=0
        async def call(self,*args,**kwargs):
            self.calls+=1;return {'status':'completed','result':{'action':action,'data':{'fresh_projection':True}}}
    request={'action':action};client=Client();runtime=graph.Runtime(client,None,Guard(),None)
    result=await runtime.act({'status':'validated','request':request,'completed_reads':[request],
        'task_id':str(uuid.uuid4()),'step':4})
    assert result['status']=='acted' and client.calls==1 and result['reply']['data']['fresh_projection']


def test_invention_and_experiment_share_supported_horizons_without_silent_grounding_changes():
    from peritus.research.tool_contracts import ExperimentParameters
    for horizon in (5,10,15,20,30,60):
        assert ideation.StrategyDraft.model_validate(draft(horizon_minutes=horizon)).horizon_minutes==horizon
        assert ExperimentParameters.model_validate({'feature':'steady_return_fraction','lookback_minutes':15,
            'horizon_minutes':horizon,'top_n':3}).horizon_minutes==horizon
    with pytest.raises(ValueError):ideation.StrategyDraft.model_validate(draft(horizon_minutes=17))


@pytest.mark.asyncio
@pytest.mark.parametrize('unsupported',[False,True])
async def test_full_recent_window_does_not_starve_older_drafts_or_leak_other_ideas(database,unsupported):
    from psycopg.types.json import Jsonb
    idea,other=uuid.uuid4(),uuid.uuid4()
    async with make_pool(database) as pool,pool.connection() as conn:
        assert conn.info.dbname=='peritus_test'
        await conn.execute('''CREATE TEMP TABLE research_note
            (id uuid,tool_call_id uuid,idea_id uuid,kind text,text text,created_at integer);
            CREATE TEMP TABLE research_tool_call(id uuid,graph_task_id text,action text,request jsonb,result jsonb)''')
        old=set()
        for i in range(34):
            note,call=uuid.uuid4(),uuid.uuid4()
            original=draft(question=f'Question {i} about a distinct bounded draft and its prediction.',
                           reference=f'Original observable reference {i}')
            if unsupported and i==33:original.update(measurement='depth_deficit_avoidance',horizon_minutes=30)
            text=canonical({'version':'strategy_draft_v1','draft':original}).decode()
            await conn.execute("INSERT INTO research_note VALUES(%s,%s,%s,'finding',%s,%s)",
                               (note,call,other if i==9 else idea,text,i))
            await conn.execute("INSERT INTO research_tool_call VALUES(%s,%s,'record_note',NULL,%s)",
                               (call,str(uuid.uuid4()),Jsonb({'data':{'note_id':str(note)}})))
            if i>=10 and not (unsupported and i==33):
                await conn.execute("INSERT INTO research_tool_call VALUES(%s,NULL,'propose_hypothesis',%s,NULL)",
                    (uuid.uuid4(),Jsonb({'card':{'invention':{'draft_note_id':str(note)}}})))
            elif i<9:old.add(str(note))
        result=await ideation.agenda(conn,idea)
        choices=result['unformalized_drafts']
        assert len(choices)==3 and {d['note_id'] for d in choices}<=old
        assert len({d['core_hash'] for d in choices})==3
        assert not any(d['question'] in result['brief']['recent_questions'] for d in choices)
        assert len(result['brief']['recent_questions'])==12
        assert all(d['question'] not in str(ideation.invention_prompt(result)) for d in choices)
