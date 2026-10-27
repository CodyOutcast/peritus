"""Authenticated bounded discovery status, permissions and safe polling."""
from pathlib import Path
import json
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.operations.research_control import identities
from peritus.research import tools
from peritus.research.files import canonical
from test_auth import login
from test_capture_boundary import ROLE,install_grants
from test_experiment_proposals import original_card,request
from test_private_evaluation import local_settings
from test_research_controls import approve,health,form


@pytest.mark.asyncio
async def test_authenticated_status_has_bounded_original_dispositions_without_raw_cards_or_private_results(client,settings):
    assert client.get('/api/status').status_code==401
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings,title='Private raw card text must never enter the status projection')
        await tools.call(pool,settings,uuid.uuid4(),request(note,memory))
        note,memory=await original_card(pool,settings,required_inputs=[{'name':'Uncaptured wallet identities',
            'available_before_decision':'Requires unavailable individual wallets before each decision.'}])
        await tools.call(pool,settings,uuid.uuid4(),request(note,memory,
            parameters={'feature':'price_reversal','lookback_minutes':30,'horizon_minutes':15,'top_n':3}))
    assert login(client).status_code==303
    value=client.get('/api/status').json()['research_discovery']
    assert value['pending']==1 and value['blocked']==1 and value['exploration_pending']==1 and value['improvement_pending']==0
    assert value['preferred_purpose']=='exploration' and value['maximum_pending']==16
    assert {item['state'] for item in value['recent']}=={'waiting_data','blocked'}
    assert not value['trading_authorized'] and not value['qualification_eligible'] and not value['enabled']
    encoded=json.dumps(value)
    assert 'Private raw card text' not in encoded and 'Uncaptured wallet identities' not in encoded
    assert 'hypothesis' not in encoded and 'configuration' not in encoded and len(canonical(value))<16384
    page=client.get('/research');assert page.status_code==200
    assert 'id="discovery-opportunities"' in page.text and 'Momentum is the initial reference' in page.text
    assert 'First research program' not in page.text


def test_missing_discovery_guard_denies_deliberate_enablement_at_sql_boundary(client,database):
    source,auditor=identities(Path.cwd());approve(database,source,auditor);health(database,auditor)
    assert login(client).status_code==303
    fields=form(client)
    try:
        with psycopg.connect(database) as conn:conn.execute('ALTER TABLE research_tool_call DISABLE TRIGGER research_grounded_experiment_guard')
        status=client.get('/api/status').json()
        assert 'research_discovery_guards_unavailable' in status['research_control']['blockers']
        assert not status['research_control']['can_enable'] and not status['research_discovery']['guards_intact']
        assert client.post('/research-control',data=fields).status_code==409
        with psycopg.connect(database) as conn:assert conn.execute('SELECT research_running FROM control').fetchone()==(False,)
    finally:
        with psycopg.connect(database) as conn:conn.execute('ALTER TABLE research_tool_call ENABLE TRIGGER research_grounded_experiment_guard')


@pytest.mark.parametrize('identity',['peritus_evaluator','peritus_lab','peritus_agent','peritus_model','peritus_collector','peritus_check','peritus_research'])
def test_actual_upgrade_grants_only_bounded_status_without_raw_or_ordering_access(database,identity):
    source,auditor=identities(Path.cwd())
    with psycopg.connect(database,row_factory=dict_row) as conn:
        try:
            conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
            conn.execute('GRANT EXECUTE ON FUNCTION research_discovery_order(),research_discovery_status(text,text) TO '+ROLE)
            install_grants(conn,identity);conn.execute('SET LOCAL ROLE '+ROLE)
            if identity in ('peritus_evaluator','peritus_lab','peritus_agent'):
                value=conn.execute('SELECT research_discovery_status(%s,%s) AS value',(source,auditor)).fetchone()['value']
                assert value['recent']==[] and not value['trading_authorized']
            else:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute('SELECT research_discovery_status(%s,%s)',(source,auditor))
            if identity=='peritus_evaluator':assert conn.execute('SELECT research_discovery_order() AS value').fetchone()['value']['new_candidate_opportunities']==0
            else:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute('SELECT research_discovery_order()')
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute('SELECT * FROM research_tool_call')
        finally:conn.rollback()


def test_polling_clears_unavailable_queue_and_renders_recorded_values_as_text():
    from test_execution_journal import node_runtime
    source=Path('src/peritus/web/static/app.js').read_text()
    script=r"""
      import vm from 'node:vm';import assert from 'node:assert/strict';
      class Node {
        constructor(){this.children=[];this.textContent='';this.dateTime='2026-10-25T00:00:00Z';}
        append(...nodes){this.children.push(...nodes);}
        replaceChildren(){this.children=[];this.textContent='';}
        set innerHTML(value){throw Error('HTML interpolation is forbidden');}
      }
      const nodes=new Map(['connection','updated','discovery-summary','discovery-opportunities','discovery-state','discovery-blockers'].map(id=>['#'+id,new Node()]));
      const ctx={document:{querySelector:key=>nodes.get(key)??null,querySelectorAll:()=>[],createElement:()=>new Node()},window:{setTimeout:()=>{}},Date};
      vm.runInNewContext(process.argv[1],ctx);
      const attack='<img src=x onerror="throw Error()">';
      const discovery={guards_intact:true,enabled:false,readiness_blockers:[],worker_waiting_reason:null,
        exploration_pending:1,improvement_pending:0,blocked:0,preferred_purpose:'exploration',original_jobs:0,
        recent:[{feature:attack,purpose:'exploration',state:'pending',reason:attack,proposal_id:'original',job_id:null,run_id:attack}]};
      const flatten=node=>[node.textContent,...node.children.flatMap(flatten)];
      ctx.renderDiscovery({research_discovery:discovery});
      assert.ok(flatten(nodes.get('#discovery-opportunities')).some(value=>value.includes(attack)));
      const row=nodes.get('#discovery-opportunities').children[0];
      assert.ok(row.children[0].children.at(-1).href.startsWith('/research/%3Cimg'));
      ctx.renderDiscovery({research_discovery:{...discovery,recent:[],exploration_pending:0}});
      assert.ok(!flatten(nodes.get('#discovery-opportunities')).some(value=>value.includes(attack)));
      ctx.renderDiscovery({});assert.equal(nodes.get('#discovery-opportunities').children.length,0);
      assert.equal(nodes.get('#discovery-state').textContent,'UNAVAILABLE');
    """
    done=subprocess.run([node_runtime(),'--input-type=module','-e',script,source],capture_output=True,text=True,timeout=15)
    assert done.returncode==0,done.stdout+done.stderr


@pytest.mark.parametrize('fault',['malformed_start','shifted_start','malformed_end','shifted_end'])
def test_bad_scope_clocks_block_source_enablement_without_breaking_status_or_work_revision(client,database,fault):
    source,auditor=identities(Path.cwd());approve(database,source,auditor);data=health(database,auditor)
    if fault=='malformed_start':data['development_begins_at']='not-a-date'
    elif fault=='shifted_start':data['development_begins_at']=data['development_ends_at']
    elif fault=='malformed_end':data['development_ends_at']='not-a-date'
    else:data['development_ends_at']=data['development_begins_at']
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
        assert conn.execute('SELECT research_next_development_scope()').fetchone()==(None,)
        assert len(conn.execute('SELECT research_graph_revision()').fetchone()[0])==64
    assert login(client).status_code==303
    status=client.get('/api/status');assert status.status_code==200
    assert 'fourteen_audited_days_unavailable' in status.json()['research_control']['blockers']
    assert client.post('/research-control',data=form(client)).status_code==409
