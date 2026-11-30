"""Real quality SQL and retained draft regressions; no paid provider work."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import uuid

import pytest

from peritus.db import make_pool
from peritus.operations.integrity_task import day_quality
from peritus.research import graph
from peritus.research.files import canonical
from test_strategy_creation import draft


@pytest.mark.asyncio
async def test_quality_diagnostics_cover_full_horizon_union_overlaps_and_unknown_gaps(database):
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    begin=end-timedelta(days=28)
    days=[dict(date=(begin+timedelta(days=i)).date().isoformat(),rounds=1440,audited=1440,passed=1440,
        missing_minutes=0,integrity_failures=0,unusable_rounds=0,archive_verified=True,
        observations=1,policy_version='fixture',development_blockers=['unrecovered_coverage_gap']) for i in range(28)]
    days[3]['archive_verified']=False;days[3]['development_blockers'].append('archive_unverified')
    report={'as_of':end.isoformat(),'days':days}
    async with make_pool(database) as pool:
        async with pool.connection() as conn:
            for start,stop in [(begin+timedelta(seconds=1),begin+timedelta(seconds=801)),
                               (begin+timedelta(seconds=501),begin+timedelta(seconds=901)),
                               (begin+timedelta(days=27,seconds=10),None)]:
                await conn.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('pumpportal',%s,%s,'fixture')",(start,stop))
            rows=await day_quality(conn,report)
    assert len(rows)==28 and rows[0]['date']==days[0]['date'] and rows[-1]['date']==days[-1]['date']
    assert rows[0]['discovery_gap_seconds']==900 and not rows[0]['eligible']
    assert rows[0]['reasons']==['discovery_loss_exceeds_one_percent']
    assert rows[1]['eligible'] and rows[1]['discovery_gap_seconds']==0
    assert not rows[3]['eligible'] and rows[3]['reasons']==['archive_unverified']
    assert rows[-1]['unknown_or_unsupported_gaps']==1 and not rows[-1]['eligible']
    assert rows[-1]['discovery_gap_seconds']==0 and rows[-1]['reasons']==['unsupported_or_open_gap']


@pytest.mark.asyncio
async def test_retrieved_draft_survives_optional_compaction_and_exact_reads_do_not_repeat():
    note=str(uuid.uuid4());owner=str(uuid.uuid4())
    original=draft();body={'version':'strategy_draft_v1','draft':original,'core_hash':__import__(
        'peritus.research.ideation',fromlist=['core_hash']).core_hash(original)}
    request={'action':'read_notes','idea_id':owner,'note_id':note,'kind':'finding','query':'','limit':1}
    runtime=graph.Runtime(None,None,None,None)
    result=await runtime.evaluate({'status':'acted','step':4,'request':request,'reply':{
        'action':'read_notes','data':{'notes':[dict(note_id=note,kind='finding',text=json.dumps(body))]}}})
    assert result['working_draft']['draft']==original and result['working_draft']['note_id']==note
    assert request in result['completed_reads']
    repeated=await runtime.act({'status':'validated','request':request,'completed_reads':result['completed_reads']})
    assert repeated['reply']['data']['code']=='unchanged_read_already_processed'
    empty=await runtime.evaluate({'status':'acted','step':4,'request':request,'reply':{'action':'read_notes','data':{'notes':[]}}})
    assert not empty['completed_reads'] and 'working_draft' not in empty
    # Use the actual accumulated production context that previously clipped
    # alternate drafts, while keeping inference entirely local.
    state=json.loads(Path('tests/fixtures/research_accumulated_prompt_bound.json').read_text())
    state['working_draft']=result['working_draft']
    from test_research_prompt_budget import Guard,Inference
    from peritus.research import graph_spec
    model=Inference()
    answer=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert answer['reason']=='labelled_no_provider_fixture'
    assert model.prompt['working_draft']==result['working_draft']
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000


@pytest.mark.asyncio
async def test_full_grounded_card_owns_the_retrieved_draft_without_duplicate_prompt_body():
    from test_research_prompt_budget import Guard,Inference
    from peritus.research import graph_spec
    state=json.loads(Path('tests/fixtures/research_program_second_grounded_context.json').read_text())
    note=state['working_card']['data']['card']['hypothesis']['invention']['draft_note_id']
    state['working_draft']={'note_id':note,'draft':state['invention']['drafts'][0]['draft']}
    model=Inference();result=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert result['reason']=='labelled_no_provider_fixture'
    assert 'working_draft' not in model.prompt
    assert model.prompt['working_card']==state['working_card']
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000


