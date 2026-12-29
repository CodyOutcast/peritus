"""Scoped original-result feedback and admission before paid trials; no provider I/O."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest
from psycopg.types.json import Jsonb

from peritus.db import make_pool
from peritus.research import admission, learning, tools
from peritus.research.files import canonical
from peritus.research.tool_contracts import TOOL_REQUEST
from test_experiment_proposals import original_card, request
from test_private_evaluation import local_settings
from test_research_similarity import original


def digest():
    return {'run_id':str(uuid.uuid4()),'calculation_hash':'a'*64,'dataset_hash':'b'*64,
        'report_sha256':'c'*64,'disposition':'insufficient_evidence','numeric_outcome':'insufficient_evidence',
        'configuration':{'feature':'momentum','lookback_minutes':60},'insufficient_reasons':['coverage'],
        'books':{'candidate':{'variant_id':'candidate','config_hash':'own','metrics':{
            'account_currency':'SOL','modeled_net_pnl_account':'-4.059717480',
            'maximum_drawdown_fraction':{'loss_units':4066,'peak_units':10000},
            'counts':{'round_trips':351},'trade_statistics':{'sqn':-7.9684,'mints':23,'utc_trade_days':8}}},
            'reference':{'variant_id':'reference','metrics':{'modeled_net_pnl_account':'100'}}}}


def test_compaction_preserves_loss_sample_and_exact_book_identity_without_overriding_insufficiency():
    source=digest();before=deepcopy(source)
    agenda=learning.agenda({'data':{}},{'remaining':1},[source],learning.QUESTIONS)
    for value in (agenda,learning.prompt_agenda(agenda),learning.prompt_agenda(agenda,minimal=True)):
        row=value['lessons'][0];book=row['observed_diagnostics']['books']['candidate']
        assert row['disposition']=='insufficient_evidence' and row['insufficient_reasons']==['coverage']
        assert book['modeled_net_pnl_account']=='-4.059717480' and book['negative_observed_sqn']
        assert book['utc_trade_days']==8 and book['drawdown_at_least_40_percent']
        assert book['config_hash']=='own' and book['variant_id']=='candidate'
        assert 'entry_drawdown_latched' not in book
        assert row['observed_diagnostics']['books']['reference']['modeled_net_pnl_account']=='100'
    assert source==before and 'books' not in agenda['sample_profile']


@pytest.mark.parametrize('invalid',[None,True,'NaN','Infinity','not measured'])
def test_unknown_or_invalid_metrics_do_not_become_negative_or_passing(invalid):
    value=digest();metrics=value['books']['candidate']['metrics']
    metrics['modeled_net_pnl_account']=invalid;metrics['trade_statistics']['sqn']=invalid
    metrics['maximum_drawdown_fraction']['peak_units']=invalid
    row=learning.diagnostics(value)['books']['candidate']
    assert row['negative_observed_pnl'] is None and row['negative_observed_sqn'] is None
    assert row['drawdown_at_least_40_percent'] is None


def test_follow_up_requires_original_reference_and_new_information_and_allows_exact_reuse():
    value=digest();body={'hypothesis':{'development_run_ids':[]}}
    request=SimpleNamespace(incremental_prediction='')
    result=learning.follow_up([value],body,request,'different')
    assert len(result['blockers'])==2 and result['trials_reserved']==0
    body['hypothesis']['development_run_ids']=[value['run_id']]
    assert len(learning.follow_up([value],body,request,'different')['blockers'])==1
    request.incremental_prediction='Compare the frozen shorter path to distinguish transient repricing from sustained persistence, retaining costs and original coverage limitations.'
    result=learning.follow_up([value],body,request,'different')
    assert not result['blockers'] and result['cited_run_ids']==[value['run_id']]
    assert result['scientific_approval'] is False
    assert not learning.follow_up([value],{'hypothesis':{}},SimpleNamespace(incremental_prediction=''),value['calculation_hash'])['required']
    assert not learning.follow_up([],body,request,'new')['required']


def test_actual_negative_edge_screen_requires_nearby_reference_but_preserves_exact_reuse():
    # Actual published development digest, not synthetic alpha or a provider call.
    original_edge=json.loads((Path(__file__).parent/'fixtures/research_activity_imbalance_learning_digest.json').read_text())
    before=deepcopy(original_edge);edge=original_edge['edge_diagnostic']
    assert original_edge['disposition']=='exploratory_result'
    assert edge['roles']['candidate']['observed_gross_reference_return']>0
    assert edge['roles']['candidate']['complete_net_return']<0
    assert edge['screen_supports_portfolio_study'] is False
    body={'hypothesis':{'development_run_ids':[]}}
    request=SimpleNamespace(incremental_prediction='This labelled nearby change has a long proposal but no reference to the actual prior result.')
    review=learning.follow_up([original_edge],body,request,'different-calculation')
    assert review['required'] and review['blockers']==['nearby_follow_up_requires_original_run_reference']
    assert review['relevant_originals'][0]['run_id']==original_edge['run_id']
    assert review['relevant_originals'][0]['edge_evidence']['roles']['candidate']['complete_net_return']==edge['roles']['candidate']['complete_net_return']
    assert review['trials_reserved']==0 and review['scientific_approval'] is False
    body['hypothesis']['development_run_ids']=[original_edge['run_id']]
    assert not learning.follow_up([original_edge],body,request,'different-calculation')['blockers']
    assert not learning.follow_up([original_edge],{'hypothesis':{}},SimpleNamespace(incremental_prediction=''),
        original_edge['calculation_hash'])['required']
    assert original_edge==before


@pytest.mark.parametrize('support,net,required',[
    (False,None,True),(False,0.02,True),(True,0.02,False),(True,0,True),(True,-0.02,True),
])
def test_edge_insufficiency_and_nonpositive_cost_return_are_distinct_from_positive_support(support,net,required):
    # Labelled contract variants: unknown exits/support never turn into returns.
    value=json.loads((Path(__file__).parent/'fixtures/research_activity_imbalance_learning_digest.json').read_text())
    value['edge_diagnostic']['screen_supports_portfolio_study']=support
    value['edge_diagnostic']['roles']['candidate']['complete_net_return']=net
    result=learning.follow_up([value],{'hypothesis':{}},SimpleNamespace(incremental_prediction=''),'different')
    assert result['required'] is required
    assert result['scientific_approval'] is False and result['trials_reserved']==0


@pytest.mark.asyncio
async def test_targeted_original_lessons_block_unjustified_nearby_proposal_without_new_trials(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,_=await original(conn,settings,summary={'modeled_net_pnl_account':'-1'})
        note,retrieval=await original_card(pool,settings)
        payload=request(note,retrieval,parameters={'feature':'residual_momentum','lookback_minutes':30,'horizon_minutes':15,'top_n':3})
        async with pool.connection() as conn:
            before=(await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']
            spec=tools.configuration(settings,TOOL_REQUEST.validate_json(canonical(payload),strict=True))
            relevant=await learning.related(conn,spec)
            assert [row['run_id'] for row in relevant]==[str(identity)]
            unrelated=spec.model_copy(update={'feature':'price_reversal'})
            assert not await learning.related(conn,unrelated)
        result=(await tools.call(pool,settings,uuid.uuid4(),payload))['data']
        assert result['state']=='blocked_evidence' and len(result['research_plan']['follow_up_review']['blockers'])==2
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==before
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==0
        # The existing original retrieval/report validation grounds the citation.
        note,retrieval=await original_card(pool,settings,development_run_ids=[str(identity)])
        payload=request(note,retrieval,parameters=payload['parameters'],incremental_prediction=
            'Compare the shorter causal path against the original long lookback to distinguish transient repricing from persistent movement; retain all original cost and coverage limits.')
        good=(await tools.call(pool,settings,uuid.uuid4(),payload))['data']
        assert good['state']=='waiting_data' and not good['research_plan']['follow_up_review']['blockers']
        assert good['proposal_id']!=result['proposal_id']


@pytest.mark.asyncio
async def test_serial_admission_rechecks_a_publication_arriving_after_proposal(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        payload=request(note,retrieval,parameters={'feature':'residual_momentum','lookback_minutes':30,'horizon_minutes':15,'top_n':3})
        proposed=(await tools.call(pool,settings,uuid.uuid4(),payload))['data']
        assert not proposed['research_plan']['follow_up_review']['required']
        async with pool.connection() as conn:
            await original(conn,settings,summary={'modeled_net_pnl_account':'-1'})
        async with pool.connection() as conn:
            saved=await (await conn.execute('SELECT * FROM research_tool_call WHERE id=%s',(uuid.UUID(proposed['proposal_id']),))).fetchone()
            before=(await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']
            with pytest.raises(ValueError,match='nearby_follow_up_requires_original_run_reference'):
                await admission.review(conn,settings,saved)
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==before
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_exact_original_memory_lookup_survives_result_churn_and_retains_role_boundaries(settings):
    from peritus.research import memory
    from test_capture_boundary import ROLE,install_grants
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            oldest,_,_=await original(conn,settings,top_n=1)
            for _ in range(11):await original(conn,settings,top_n=2)
        async with pool.connection() as conn:
            ordinary=await memory.retrieve(conn,'momentum',5)
            assert str(oldest) not in [str(row['run_id']) for row in ordinary['development_evidence']]
            exact=await memory.retrieve(conn,str(oldest),5)
            assert [row['run_id'] for row in exact['development_evidence']]==[oldest]
            assert exact['ideas'] and exact['development_evidence'][0]['report_sha256']
            # Use the actual deployed evaluator permissions, not the owner role.
            try:
                class Grants:
                    def __init__(self):self.statements=[]
                    def execute(self,statement):self.statements.append(statement)
                grants=Grants();install_grants(grants,'peritus_evaluator')
                for statement in grants.statements:await conn.execute(statement)
                await conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
                await conn.execute(f'SET LOCAL ROLE {ROLE}')
                spec=tools.configuration(settings,TOOL_REQUEST.validate_json(canonical(request(uuid.uuid4(),uuid.uuid4(),
                    parameters={'feature':'residual_momentum','lookback_minutes':30,'horizon_minutes':15,'top_n':3})),strict=True))
                assert len(await learning.related(conn,spec))==3
                assert [row['run_id'] for row in (await memory.retrieve(conn,str(oldest),5))['development_evidence']]==[oldest]
            finally:await conn.rollback()


def test_accumulated_context_keeps_new_diagnostics_inside_the_original_tool_bound():
    from peritus.research.context import bounded_context
    from test_research_context_bound import actual
    value=actual()
    value['research_plan']['lessons']=[learning.lesson(digest()) for _ in range(3)]
    result=bounded_context(value)
    assert len(canonical(result))<48000
    assert result['research_plan']['lessons']==value['research_plan']['lessons']


@pytest.mark.asyncio
async def test_prompt_with_large_original_card_keeps_financial_diagnostics_inside_existing_bound():
    import json
    from peritus.research import graph,graph_spec
    class Guard:
        async def check(self):pass
    class Inference:
        async def complete(self,identity,messages,**kwargs):
            self.prompt=json.loads(messages[0]['content']);return {'status':'waiting'}
    inference=Inference();runtime=graph.Runtime(None,inference,Guard(),None)
    card={'action':'read_hypothesis_card','data':{'note_id':str(uuid.uuid4()),'memory_call_id':str(uuid.uuid4()),
        'card':{'hypothesis':{'mechanism':'x'*6000}}}}
    plan=learning.agenda({'data':{}},{'remaining':1},[digest() for _ in range(3)],learning.QUESTIONS)
    state={'task_id':str(uuid.uuid4()),'step':3,'working_card':card,
        'recent':[card,{'action':'read_run','data':{'large_projection':'y'*16000}}],
        'context':{'program':{},'backlog':{},'research_plan':plan,'shared_memory':{'optional':'z'*30000}}}
    await runtime.propose(state)
    prompt=inference.prompt
    assert len(canonical(prompt))<=graph_spec.MAX_CONTEXT and prompt['working_card']==card
    lessons=prompt['research_plan']['lessons']
    if isinstance(lessons,dict):
        lessons=[dict(zip(lessons['columns'],row)) for row in lessons['rows']]
    assert all(row['observed_diagnostics']['books']['candidate']['negative_observed_pnl'] is True for row in lessons)


def test_all_stability_books_and_observed_day_support_survive_lessons():
    from peritus.engine.study import ROLES,NEIGHBORS
    books={role:{'metrics':{'account_currency':'SOL'}} for role in (*ROLES,*NEIGHBORS)}
    assert learning.diagnostics({'books':books})['books'].keys()==books.keys()
    value=json.loads((Path(__file__).parent/'fixtures/research_activity_imbalance_learning_digest.json').read_text())
    assert learning.lesson(value)['edge_evidence']['roles']['candidate']['positive_observed_days']==0


@pytest.mark.asyncio
@pytest.mark.parametrize('measurement',['residual_momentum',['steady_return_fraction','momentum']])
async def test_frozen_draft_retrieves_matching_original_in_one_scoped_receipt(settings,measurement):
    from peritus.research import memory,ideation
    from test_strategy_creation import draft
    settings=local_settings(settings);task=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool, pool.connection() as conn:
        blend=isinstance(measurement,list)
        run,_,_=await original(conn,settings,summary={'modeled_net_pnl_account':'-1'},
            components=list(reversed(measurement)) if blend else None)
        if blend:
            for _ in range(4):
                await original(conn,settings,components=['price_reversal','price_path_efficiency'])
        await conn.commit()  # The immutable learning digest is published after commit.
        anchor=(await (await conn.execute("SELECT idea_id FROM strategy_variant LIMIT 1")).fetchone())['idea_id']
        async def retain(name,body):
            result=await tools.call(pool,settings,uuid.uuid5(task,name),{'action':'record_note',
                'idea_id':str(anchor),'kind':'finding','text':canonical(body).decode()})
            return str(result['data']['note_id'])
        source=await tools.cache_reference(conn,'https://example.org/zzz','Unrelated external reference',
            'Unverified third party account of order clustering.',b'External account of order clustering.')
        chosen=ideation.StrategyDraft.model_validate(draft(measurement=measurement,source_ids=[str(source)]))
        identity=await retain('draft/1',{'draft':chosen.model_dump()})
        await retain('draft/manifest',{'selected_index':1,'draft_note_ids':[str(uuid.uuid4()),identity]})
        scoped=await memory.retrieve(conn,'Why does this price path change?',5,draft_baseline=anchor,draft_task=task)
        assert [r['source_id'] for r in scoped['sources']]==[source]
        item=scoped['development_evidence'][0]
        assert item['run_id']==run and item['matching_measurement']==measurement
        assert item['report_sha256'] and len({r['run_id'] for r in scoped['development_evidence']})==len(scoped['development_evidence'])
        assert scoped['experiment_admission'] is False
        ordinary=await memory.retrieve(conn,'[residual_momentum] Why does this price path change?',5)
        assert source not in [r['source_id'] for r in ordinary['sources']]
        assert all('matching_measurement' not in r for r in ordinary['development_evidence'])


@pytest.mark.parametrize('measurement',['rank_blend',['momentum','momentum'],['momentum','rank_blend']])
def test_draft_requires_explicit_distinct_simple_blend_terms(measurement):
    from peritus.research import ideation
    from test_strategy_creation import draft
    with pytest.raises(ValueError):ideation.StrategyDraft.model_validate(draft(measurement=measurement))


def test_measured_questions_break_tie_without_erasing_technical_debits():
    coverage={'price_reversal':(1,0,1,1),'momentum':(1,0,1,0)}
    plan=learning.agenda({'data':{'development_data_ready':True}},{'remaining':1},[],list(coverage),coverage)
    assert [q['feature'] for q in plan['questions']]==['momentum','price_reversal']
    assert plan['breadth_coverage']['rows']==[['momentum',1,0,1,0],['price_reversal',1,0,1,1]]


def test_nonexclusive_screen_failures_keep_unknowns_and_comparisons_separate():
    from peritus.engine.edge import support_failures
    value=json.loads((Path(__file__).parent/'fixtures/research_activity_imbalance_learning_digest.json').read_text())
    roles=value['edge_diagnostic']['roles']
    reasons=support_failures(roles,'observed_activity_imbalance')
    assert {'nonpositive_complete_net','positive_days_below_60_percent'}<=set(reasons)
    roles['candidate'].update(complete_net_return=None,net_per_reserved_lamport=None)
    roles['uniform_top_n']['net_per_reserved_lamport']=None
    reasons=support_failures(roles,'observed_activity_imbalance')
    assert {'unknown_complete_net','uniform_top_n_incomplete','positive_days_below_60_percent'}<=set(reasons)
    assert not any('did_not_beat' in r for r in reasons)
