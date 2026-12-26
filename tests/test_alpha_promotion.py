"""Synthetic boundary fixtures prove evidence gates, never alpha."""
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

from peritus.research import screening,tools
from peritus.research.spec import EdgeScreenSpec,ScreenSpec,StudySpec


def configs():
    base=StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text())
    study=StudySpec.model_validate(base.model_dump()|{'opportunity_policy':{}})
    screen=EdgeScreenSpec.model_validate(study.model_dump(include=set(ScreenSpec.model_fields))|
        {'minimum_complete_decisions':100})
    return screen,study


class Row:
    def __init__(self,value):self.value=value
    async def fetchone(self):return self.value


class Connection:
    def __init__(self,program):self.program=program
    async def execute(self,sql,args):
        if 'research_graph_task' in sql:return Row({'version':'bounded_research_agenda_v2'})
        assert 'research_batch' in sql
        return Row({'program_id':self.program})


def positive_example(screen):
    from peritus.engine.edge import Diagnostic,ROLES
    metrics=Diagnostic(screen)
    for day in range(1,4):
        for n in range(34):
            metrics.observe({'decision_at':f'2026-01-{day:02d}T00:{n:02d}:00+00:00',
                'opportunity':{'abstained':False},'cohort':[{'mint':role+str(n),
                'gross_reference_return':0.03,'edge':{'roles':[role],'state':'observed',
                    'entry_notional_lamports':90_000_000,'modeled_cost_lamports':100_000,
                    'net_pnl_lamports':profit}} for role,profit in zip(ROLES,(2_000_000,100_000,-1_000_000),strict=True)]})
    return metrics.summary()|{'original_coverage_complete':True}


@pytest.mark.asyncio
async def test_matching_original_positive_screen_only_allows_development_study(monkeypatch):
    screen,study=configs();program=uuid.uuid4();run_id=uuid.uuid4()
    row={'kind':'factor_screen','id':run_id,'config':screen.model_dump(),'config_hash':screen.digest,
        'source_hash':'a'*64,'dataset_hash':'b'*64,'batch_id':uuid.uuid4(),
        'summary':{'data':{'integrity':'passed','native_sol_seven_day_gate':True,'span_hours':336}}}
    diagnostic=positive_example(screen)
    original={'qualification_eligible':False,'scope':'development_independent_edge_diagnostic',
        'summary':{'edge_diagnostic':diagnostic}}
    async def report(conn,settings,identity):
        assert identity==run_id
        return row,original,'c'*64
    monkeypatch.setattr(tools,'report',report)
    conn=Connection(program);settings=SimpleNamespace(config_file=Path('config/application.toml'))
    request=SimpleNamespace(screen_run_id=run_id)
    health={'data':{'program_id':str(program)}}
    proof=await screening.evidence(conn,settings,request,study,health,None,source_hash='a'*64)
    assert proof['run_id']==str(run_id) and proof['qualification_eligible'] is False
    with pytest.raises(ValueError,match='same verified source'):
        await screening.evidence(conn,settings,request,study,health,None,source_hash='d'*64)
    with pytest.raises(ValueError,match='current sealed'):
        await screening.evidence(conn,settings,request,study,{'data':{'program_id':str(uuid.uuid4())}},None)
    wrong=StudySpec.model_validate(study.model_dump()|{'horizon_minutes':30})
    with pytest.raises(ValueError,match='changes the original'):
        await screening.evidence(conn,settings,request,wrong,health,None)
    diagnostic['roles']['candidate']['complete_net_return']=None
    with pytest.raises(ValueError,match='positive complete'):
        await screening.evidence(conn,settings,request,study,health,None)
    with pytest.raises(ValueError,match='counted edge_screen'):
        await screening.evidence(conn,settings,SimpleNamespace(screen_run_id=None),study,health,None)


@pytest.mark.asyncio
async def test_fresh_graph_cannot_use_legacy_direct_replay_to_bypass_screen():
    from peritus.research.spec import ReplaySpec
    legacy=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    conn=Connection(uuid.uuid4())
    assert not await screening.required(conn,None,legacy)
    assert await screening.required(conn,'new-v2-task',legacy)
    with pytest.raises(ValueError,match='counted edge_screen'):
        await screening.evidence(conn,None,SimpleNamespace(screen_run_id=None),legacy,{},'new-v2-task')


@pytest.mark.asyncio
@pytest.mark.parametrize('health',[None,{}, {'data':None},{'data':[]},{'data':{}}])
async def test_no_study_without_current_program(health):
    _,study=configs()
    with pytest.raises(ValueError,match='sealed development program'):
        await screening.evidence(Connection(uuid.uuid4()),None,SimpleNamespace(screen_run_id=uuid.uuid4()),study,health,None)


@pytest.mark.parametrize('role',['candidate','simple_momentum','uniform_top_n'])
@pytest.mark.parametrize('change',['daily','days','pnl','net','mints','unknown','censored','missing','denominator'])
def test_gate_reconciles_all_original_roles(role,change):
    screen,_=configs()
    diag=positive_example(screen)
    assert screening.checked_support(diag,screen,{})
    book=diag['roles'][role];daily=book['daily']['2026-01-01']
    if change=='daily':book['daily'].pop('2026-01-01')
    if change=='days':book['positive_observed_days']=2
    if change=='pnl':book['counts']['net_pnl_lamports']+=1
    if change=='net':book['complete_net_return']=0.2
    if change=='mints':book['distinct_observed_mints']=103
    if change=='denominator':book['net_per_reserved_lamport']*=2
    if change=='missing':book.pop('daily')
    if change in ('unknown','censored'):
        for counts in (daily,book['counts']):
            counts['selected_opportunities']+=1
            counts['exit_unavailable' if change=='unknown' else 'right_censored']=1
            if change=='unknown':counts['unrecovered_entry_cost_lamports']=1000
    with pytest.raises(ValueError,match='Inconsistent edge'):
        screening.checked_support(diag,screen,{})


def test_equal_comparator_fails_even_with_complete_coverage():
    screen,_=configs()
    diag=positive_example(screen)
    diag['roles']['uniform_top_n']=diag['roles']['candidate']
    assert not screening.checked_support(diag,screen,{})
