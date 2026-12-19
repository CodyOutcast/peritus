"""Grounded memory mechanics; labeled synthetic development, no research I/O."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.research import tools,registry,memory
from peritus.research.files import canonical
from peritus.research.tool_contracts import HypothesisCard,TOOL_REQUEST
from test_capture_boundary import ROLE,install_grants
from test_research_tool_broker import address


def card(idea,**changes):
    return {'title':'Persistent demand versus a single price jump','origin':'model_conjecture',
        'mechanism':'Sustained demand may transfer information differently from one isolated repricing event.',
        'prediction':'At a fixed trailing return and horizon, a more persistent path predicts a different net outcome.',
        'direction':'conditional','horizon_minutes':15,
        'required_inputs':[{'name':'causal price path','available_before_decision':'Use only observations available before the original ranking decision.'}],
        'falsifier':'Reject the explanation if comparable development evidence does not distinguish it after mandatory costs and stresses.',
        'closest_ideas':[str(idea)],'relationship':'Compare against the original price momentum mechanism, without assuming incremental predictiveness.',
        'source_ids':[],'development_run_ids':[],'operator_idea_id':None,
        'limitations':'Unmeasured conjecture; a reviewed primitive and trusted experiment admission are still required.',**changes}


async def originals(settings):
    from test_research_tools import completed
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts,path,value=await completed(conn,settings)
            flow=await registry.register_idea(conn,registry.IdeaSpec(title='Persistent order flow demand',mechanism_key='persistent_order_flow_demand',
                feature_family='order_flow',universe='canonical_pump_sol',
                mechanism='Persistent demand may arise from serial informed order flow rather than trailing price momentum.',
                falsifier='No causal development evidence distinguishes the explanation after mandatory costs and registered stresses.'))
            source=await tools.cache_reference(conn,'https://example.org/demand','Original demand research',
                'An external demand claim; relevance and source authenticity are not established by retaining it.',b'An unverified external demand claim, not measured Peritus performance.')
    return facts,flow,source,path


async def related_report(settings,idea):
    """Another owner-seeded hypothetical family report; no real computation."""
    from test_research_tools import completed
    from peritus.research.policy import ResearchPolicy
    from peritus.research.spec import ReplaySpec
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM alpha_idea WHERE id=%s',(idea,))).fetchone()
            spec={key:row[key] for key in ('title','mechanism_key','feature_family','universe','mechanism','falsifier')}
            path=settings.data_dir/'related-idea.json';path.write_bytes(canonical(spec))
            # Another family joins the same declared development round; a
            # renamed identical calculation is not a second paid experiment.
            batch=await (await conn.execute('SELECT * FROM research_batch ORDER BY created_at,id LIMIT 1')).fetchone()
            await registry.create_batch(conn,idea,batch['starts_at'].date(),ResearchPolicy.model_validate(batch['policy']),calendar_version=batch['calendar_version'])
            configuration=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text()).model_copy(update={'top_n':2})
            result,_,_=await completed(conn,settings,idea_file=path,spec=configuration)
            return result


def test_hypothesis_schema_requires_evidence_falsifier_and_causal_prediction_without_code_or_authority():
    value=card(uuid.uuid4());assert HypothesisCard.model_validate_json(canonical(value)).origin=='model_conjecture'
    for changed in ({'origin':'external_claim'},{'origin':'development_result'},{'origin':'operator_conjecture'},
        {'horizon_minutes':True},{'required_inputs':[]},{'falsifier':'weak'},{'capital':'100'},
        {'closest_ideas':[]},{'source_ids':[str(uuid.UUID(int=1))]*2}):
        with pytest.raises(ValueError):HypothesisCard.model_validate_json(canonical(value|changed))
    with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical({'action':'read_research_memory','query':'demand','sql':'SELECT *'}))


@pytest.mark.asyncio
async def test_initial_draft_memory_supplies_registry_baseline_when_query_matches_no_idea(settings):
    task=uuid.uuid4();initial=uuid.uuid5(task,'draft/memory')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            anchor=await registry.register_idea(conn,registry.load_idea(settings.config_file.parent))
            request=TOOL_REQUEST.validate_python({'action':'read_research_memory','query':'unmatchedfixtureterms'})
            empty=await tools.execute(conn,settings,uuid.uuid4(),request,idea_scope=anchor,graph_task_id=task)
            result=await tools.execute(conn,settings,initial,request,idea_scope=anchor,graph_task_id=task)
            matched=await tools.execute(conn,settings,initial,request.model_copy(update={'query':'momentum'}),
                idea_scope=anchor,graph_task_id=task)
    assert empty['ideas']==[] and result['notes']==empty['notes']
    assert result['development_evidence']==empty['development_evidence']
    assert [(row['idea_id'],row['retrieval_role']) for row in result['ideas']]==[
        (anchor,'registry_baseline_when_no_query_match')]
    assert matched['ideas'][0]['idea_id']==anchor and 'retrieval_role' not in matched['ideas'][0]


@pytest.mark.asyncio
async def test_exact_card_retrieval_survives_note_and_card_churn_without_borrowing_receipts(settings):
    from test_experiment_proposals import original_card
    from test_private_evaluation import local_settings
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        oldest,receipt=await original_card(pool,settings)
        # Legacy normalized requests retain exactly their original shape/hash.
        async with pool.connection() as conn:
            original=await (await conn.execute('SELECT request FROM research_tool_call WHERE id=%s',(receipt,))).fetchone()
        assert original['request']=={'action':'read_research_memory','query':'momentum','limit':5}
        assert await tools.call(pool,settings,receipt,{'action':'read_research_memory','query':'momentum'})
        for n in range(11):
            newest,_=await original_card(pool,settings,title=f'Labeled alternative causal explanation {n}')
        async with pool.connection() as conn:
            idea=(await (await conn.execute('SELECT idea_id FROM research_note WHERE id=%s',(oldest,))).fetchone())['idea_id']
        for n in range(12):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(idea),'kind':'finding',
                'text':f'Labeled recent finding {n}; no empirical acceptance or authority.'})
        broad=uuid.uuid4();value=await tools.call(pool,settings,broad,{'action':'read_research_memory','query':'momentum','limit':10})
        assert len(value['data']['notes'])==10
        assert {row['kind'] for row in value['data']['notes']}=={'finding','hypothesis_card'}
        assert str(oldest) not in {row['note_id'] for row in value['data']['notes']}
        with pytest.raises(ValueError,match='must be retrieved'):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'read_hypothesis_card','memory_call_id':str(broad),'note_id':oldest})
        exact=uuid.uuid4();value=await tools.call(pool,settings,exact,
            {'action':'read_research_memory','query':'older backlog card','note_id':oldest,'limit':1})
        assert [row['note_id'] for row in value['data']['notes']]==[oldest]
        full=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_hypothesis_card','memory_call_id':str(exact),'note_id':oldest})
        assert full['data']['note_id']==oldest and not full['qualification_eligible']
        with pytest.raises(ValueError,match='must be retrieved'):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'read_hypothesis_card','memory_call_id':str(exact),'note_id':newest})
        missing=await tools.call(pool,settings,uuid.uuid4(),
            {'action':'read_research_memory','query':'missing backlog card','note_id':str(uuid.uuid4())})
        assert missing['data']['notes']==[]


@pytest.mark.asyncio
async def test_graph_requires_structured_grounded_hypothesis_instead_of_old_free_text_proposal():
    from peritus.research.graph import Runtime
    idea=str(uuid.uuid4());runtime=Runtime(None,None,None,None)
    state={'status':'proposed','idea_id':idea,'proposal':{'request':{'action':'record_note','idea_id':idea,
        'kind':'hypothesis','text':'A free-text assertion cannot replace an evidence-grounded card.'}}}
    assert (await runtime.validate(state))['reason']=='hypothesis_requires_grounded_card_and_original_memory'


@pytest.mark.asyncio
async def test_cross_family_retrieval_and_grounded_card_reuse_create_no_trials_or_empirical_acceptance(settings):
    facts,flow,source,path=await originals(settings)
    async with make_pool(settings.database_dsn) as pool:
        read_id=uuid.uuid4();retrieved=await tools.call(pool,settings,read_id,{'action':'read_research_memory','query':'demand'})
        data=retrieved['data'];assert {r['idea_id'] for r in data['ideas']}=={str(facts['idea_id']),str(flow)}
        assert data['development_evidence'][0]['run_id']==str(facts['run_id'])
        assert data['sources'][0]['source_id']==str(source) and not data['experiment_admission']
        request={'action':'propose_hypothesis','memory_call_id':str(read_id),'card':card(flow,origin='external_claim',source_ids=[str(source)])}
        identity=uuid.uuid4();first=await tools.call(pool,settings,identity,request)
        assert await tools.call(pool,settings,identity,request)==first
        second=await tools.call(pool,settings,uuid.uuid4(),request)
        assert second['data']['note_id']==first['data']['note_id'] and second['data']['deduplicated']
        assert not first['data']['experiment_admission'] and not first['qualification_eligible']
        async with pool.connection() as conn:
            note=await (await conn.execute('SELECT * FROM research_note WHERE id=%s',(first['data']['note_id'],))).fetchone()
            body=json.loads(note['text']);assert body['hypothesis']['origin']=='external_claim'
            assert body['evidence']['sources'][0]['id']==str(source) and not body['empirical_claims_accepted']
            assert body['memory_result_hash']==tools.digest(retrieved)
            assert (await (await conn.execute('SELECT original_hypothesis_card(%s) AS intact',(note['id'],))).fetchone())['intact']
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_note WHERE kind='hypothesis_card'")).fetchone())['n']==1
        across=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_research_memory','query':'persistent demand'})
        assert across['data']['notes'][0]['kind']=='hypothesis_card'
        assert across['data']['notes_and_sources_are_claims'] and not across['data']['private_periods_disclosed']
        operator=await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(read_id),
            'card':card(facts['idea_id'],origin='operator_conjecture',operator_idea_id=str(facts['idea_id']))})
        async with pool.connection() as conn:
            body=json.loads((await (await conn.execute('SELECT text FROM research_note WHERE id=%s',(operator['data']['note_id'],))).fetchone())['text'])
            assert body['evidence']['operator_idea']['declared_source_hash']==memory.digest(registry.load_idea(settings.config_file.parent).model_dump())
            assert not body['empirical_claims_accepted']


@pytest.mark.asyncio
async def test_concurrent_original_cards_deduplicate_under_one_existing_note_journal(settings):
    facts,flow,source,path=await originals(settings)
    async with make_pool(settings.database_dsn) as pool:
        identity=uuid.uuid4();await tools.call(pool,settings,identity,{'action':'read_research_memory','query':'demand'})
        payload={'action':'propose_hypothesis','memory_call_id':str(identity),'card':card(flow)}
        results=await asyncio.gather(*(tools.call(pool,settings,uuid.uuid4(),payload) for _ in range(3)))
        assert len({r['data']['note_id'] for r in results})==1
        assert sorted(r['data']['deduplicated'] for r in results)==[False,True,True]


@pytest.mark.asyncio
async def test_actual_evaluator_permission_recipe_and_local_socket_can_retrieve_and_store_grounded_card(settings,address):
    from psycopg_pool import AsyncConnectionPool
    from peritus.research.tool_client import ToolClient
    from peritus.research.tool_broker import endpoint
    facts,flow,source,path=await originals(settings)
    related=await related_report(settings,flow)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
    async def configure(conn):
        await conn.execute(f'SET ROLE {ROLE}');await conn.commit()
    async with AsyncConnectionPool(settings.database_dsn,open=False,min_size=1,max_size=3,
        kwargs={'row_factory':dict_row},configure=configure) as pool,endpoint(pool,settings,address,os.getuid()):
        client=ToolClient(address,os.getuid());identity=uuid.uuid4()
        read=await client.call(identity,{'action':'read_research_memory','query':'demand'})
        assert read['status']=='completed'
        original=await client.call(uuid.uuid4(),{'action':'read_memory_evidence','memory_call_id':str(identity),'run_id':str(related['run_id'])})
        assert original['status']=='completed' and original['result']['data']['scope']=='original_shared_development_evidence'
        assert original['result']['data']['evidence']['modeled_net_pnl_account']=='0.01'
        original_card=card(flow,origin='external_claim',source_ids=[str(source)])
        result=await client.call(uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(identity),'card':original_card})
        assert result['status']=='completed' and not result['result']['data']['experiment_admission']
        note_id=result['result']['data']['note_id']
        run_id=str(related['run_id'])
        correction=uuid.uuid4()
        exact=await client.call(correction,{'action':'read_research_memory','query':run_id,'note_id':note_id,'limit':4})
        assert exact['status']=='completed'
        data=exact['result']['data']
        assert [row['run_id'] for row in data['development_evidence']]==[run_id]
        assert [row['source_id'] for row in data['sources']]==[str(source)]
        assert [row['note_id'] for row in data['notes']]==[note_id]
        corrected=await client.call(uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(correction),
            'card':{**original_card,'development_run_ids':[run_id]}})
        assert corrected['status']=='completed' and corrected['result']['data']['note_id']!=note_id
        assert not corrected['result']['data']['experiment_admission']


@pytest.mark.asyncio
async def test_graph_uses_original_cross_family_memory_and_continues_with_the_new_grounded_card(settings):
    from test_research_graph import admitted,ToolStub
    from peritus.research import graph
    facts,flow,source,path=await originals(settings);settings=await admitted(settings)
    class DiscoveryModel:
        async def complete(self,identity,messages,**kwargs):
            prompt=json.loads(messages[0]['content'])
            assert 'shared_memory' in prompt and 'first program' not in prompt['specification']['rules']
            original=next((r['data'] for r in prompt['recent'] if r.get('action')=='read_research_memory'),None)
            payload=({'action':'propose_hypothesis','memory_call_id':original['memory_call_id'],'card':card(flow)} if original
                else {'action':'read_research_memory','query':'demand'})
            if prompt.get('working_card'):
                payload={'action':'record_note','idea_id':prompt['backlog']['idea_id'],'kind':'limitation',
                    'text':'The new original card is available in this cycle; this fixture chooses no experiment.'}
            return {'status':'completed','result':{'request':payload,'rationale':'Retrieve actual related memory before a labeled, untested alternative explanation.'}}
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings);model=DiscoveryModel()
        for _ in range(4):
            result=await graph.step(settings,tools=client,inference=model)
            if result['state']=='completed':break
        assert result['state']=='completed' and result['decisions']==3
        async with pool.connection() as conn:
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_note WHERE kind='hypothesis_card'")).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==0
            note=await (await conn.execute("SELECT id FROM research_note WHERE kind='hypothesis_card'")).fetchone()
            assert (await (await conn.execute('SELECT original_hypothesis_card(%s) AS intact',(note['id'],))).fetchone())['intact']


@pytest.mark.asyncio
async def test_live_task_cannot_borrow_a_manual_memory_receipt_even_for_its_original_family(settings):
    from peritus.research.job_fence import singleton
    from test_research_graph import admitted
    from test_web_sources import start_task
    facts,flow,source,path=await originals(settings);settings=await admitted(settings)
    related=await related_report(settings,flow)
    async with make_pool(settings.database_dsn) as pool:
        identity=uuid.uuid4();await tools.call(pool,settings,identity,{'action':'read_research_memory','query':'demand'})
        async with singleton(settings.database_dsn) as guard:
            task=await start_task(guard,settings)
            with pytest.raises(ValueError,match='another task'):
                await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(identity),
                    'card':card(facts['idea_id'])},cycle_id=task)
            scoped=uuid.uuid4();await tools.call(pool,settings,scoped,{'action':'read_research_memory','query':'demand'},cycle_id=task)
            with pytest.raises(ValueError,match='outside task scope'):
                await tools.call(pool,settings,uuid.uuid4(),{'action':'read_run','run_id':str(related['run_id'])},cycle_id=task)
            original=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_memory_evidence','memory_call_id':str(scoped),
                'run_id':str(related['run_id'])},cycle_id=task)
            assert original['data']['report_sha256'] and original['data']['scope']=='original_shared_development_evidence'
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_note')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_memory_preserves_technical_failures_as_failures_instead_of_empirical_rejection(settings):
    from test_finalists import evidence
    facts,flow,source,path=await originals(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            failed=await evidence(conn,settings,facts['spec'],state='technical_failure')
        got=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_research_memory','query':'demand'})
        assert got['data']['technical_failures'][0]['run_id']==str(failed['run_id'])
        assert got['data']['technical_failures'][0]['state']=='technical_failure'
        assert got['data']['technical_failure_is_not_a_predictiveness_verdict']
        assert got['data']['development_evidence'][0]['run_id']==str(facts['run_id'])


@pytest.mark.asyncio
async def test_development_card_links_actual_original_report_and_insufficient_evidence_without_promoting_it(settings):
    facts,flow,source,path=await originals(settings)
    async with make_pool(settings.database_dsn) as pool:
        identity=uuid.uuid4();await tools.call(pool,settings,identity,{'action':'read_research_memory','query':'demand'})
        projection={'action':'read_memory_evidence','memory_call_id':str(identity),'run_id':str(facts['run_id'])}
        original=await tools.call(pool,settings,uuid.uuid4(),projection)
        assert original['data']['evidence']['counts']['round_trips']==2
        assert original['data']['evidence']['numeric_gate']['outcome']=='insufficient_evidence'
        with pytest.raises(ValueError,match='retrieved published'):
            await tools.call(pool,settings,uuid.uuid4(),projection|{'run_id':str(uuid.uuid4())})
        payload={'action':'propose_hypothesis','memory_call_id':str(identity),
            'card':card(facts['idea_id'],origin='development_result',development_run_ids=[str(facts['run_id'])])}
        result=await tools.call(pool,settings,uuid.uuid4(),payload)
        async with pool.connection() as conn:
            note=await (await conn.execute('SELECT text FROM research_note WHERE id=%s',(result['data']['note_id'],))).fetchone()
            evidence=json.loads(note['text'])['evidence']['development'][0]
            assert evidence['source_hash']==facts['source_hash'] and evidence['outcome']=='insufficient_evidence'
        path.write_text('{}')
        with pytest.raises(ValueError,match='checksum'):await tools.call(pool,settings,uuid.uuid4(),payload)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['memory','unseen_idea','unseen_run','unseen_source','operator'])
async def test_unseen_or_fabricated_originals_refuse_a_hypothesis_without_note_or_trial(settings,fault):
    facts,flow,source,path=await originals(settings)
    async with make_pool(settings.database_dsn) as pool:
        identity=uuid.uuid4();await tools.call(pool,settings,identity,{'action':'read_research_memory','query':'demand'})
        value=card(flow);memory_id=identity
        if fault=='memory':memory_id=uuid.uuid4()
        if fault=='unseen_idea':value['closest_ideas']=[str(uuid.uuid4())]
        if fault=='unseen_run':value.update(origin='development_result',development_run_ids=[str(uuid.uuid4())])
        if fault=='unseen_source':value.update(origin='external_claim',source_ids=[str(uuid.uuid4())])
        if fault=='operator':value.update(origin='operator_conjecture',operator_idea_id=str(flow))
        with pytest.raises(ValueError):await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(memory_id),'card':value})
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_note')).fetchone())['n']==0
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_original_hypothesis_receipt_and_restore_preserve_linkage_and_legacy_notes(settings,tmp_path):
    facts,flow,source,path=await originals(settings)
    async with make_pool(settings.database_dsn) as pool:
        identity=uuid.uuid4();await tools.call(pool,settings,identity,{'action':'read_research_memory','query':'demand'})
        payload={'action':'propose_hypothesis','memory_call_id':str(identity),'card':card(flow)}
        call_id=uuid.uuid4();original=await tools.call(pool,settings,call_id,payload)
        await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(flow),'kind':'limitation',
            'text':'Legacy free-text interpretations retain their original exact receipt and scope.'})
    dump=tmp_path/'memory.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:assert await tools.call(pool,settings,call_id,payload)==original
    recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- shared_research_memory_restore_v1_begin');end=recipe.index('  -- shared_research_memory_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        conn.execute('ALTER TABLE research_note DISABLE TRIGGER research_note_receipt')
        with pytest.raises(psycopg.errors.RaiseException,match='Original shared-memory'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        conn.rollback()


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_model','peritus_collector','peritus_check'])
def test_untrusted_runtime_cannot_read_card_text_or_call_its_private_integrity_function(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT EXECUTE ON FUNCTION original_hypothesis_card(uuid) TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for query in ('SELECT text FROM research_note','SELECT original_hypothesis_card(gen_random_uuid())'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(query)
