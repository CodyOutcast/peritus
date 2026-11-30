"""Original display/role/recovery mechanics, not accepted financial evidence."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import shadow_publication
from peritus.operations import boundary
from peritus.research import qualification as q
from peritus.web.app import create_app
from peritus.web.evidence import equity_curve,lifecycle,performance
from test_auth import login
from test_capture_boundary import ROLE,install_grants
from test_private_evaluation import private_settings,past_commitment,add_native
from test_qualification import fixture_loader
from test_shadow_publication import finished_fixture


def restore_sql():
    text=Path('deploy/restore-check.sh').read_text()
    return 'DO $$ BEGIN\n'+text.split('-- published_research_summary_restore_v1_begin')[1].split('-- published_research_summary_restore_v1_end')[0]+'END $$;'


def client_for(settings):
    return TestClient(create_app(type(settings).model_validate(settings.model_dump())),base_url='https://testserver')


async def qualified_fixture(settings,monkeypatch):
    settings,book=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:await shadow_publication.publish(pool,settings,book)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE research_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
    monkeypatch.setattr(boundary,'check',lambda _: {'state':'passed'})
    async def collect(*args):
        value=await fixture_loader(*args)
        value['private_input_sentinel']='PRIVATE INPUT MUST NEVER ENTER STATUS OR QUALIFICATION DOWNLOAD'
        return value
    monkeypatch.setattr(q,'collect',collect)
    report=await q.qualify(settings,book)
    return settings,book,report


@pytest.mark.asyncio
async def test_sealed_session_exposes_only_arming_and_original_publication_is_atomic(settings,monkeypatch):
    settings,book=await finished_fixture(settings,monkeypatch)
    with client_for(settings) as client:
        assert login(client).status_code==303
        data=client.get('/api/status').json()
        assert data['pnl']['shadow'] is None and data['published']['records']['shadow']==[]
        assert data['published']['sessions'][0]['book_id']==str(book)
        assert set(data['published']['sessions'][0])=={'book_id','finalist_id','armed_at'}
        assert client.get(f'/published/shadow/{book}/report.json').status_code==404
        assert data['lifecycle'][0]['state']=='shadow_publication_pending'
    async with make_pool(settings.database_dsn) as pool:
        first=await shadow_publication.publish(pool,settings,book)
        assert not first['qualification_eligible']
        assert (await shadow_publication.publish(pool,settings,book))['deduplicated']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute("SELECT count(*) AS n FROM research_publication_summary WHERE kind='shadow'").fetchone()['n']==1
        row=conn.execute("SELECT * FROM research_publication_summary WHERE kind='shadow'").fetchone()
        conn.execute("SET LOCAL TIME ZONE 'Asia/Shanghai'")
        assert row['value']==conn.execute("SELECT research_publication_value('shadow',%s) AS v",(book,)).fetchone()['v']
        conn.execute(restore_sql())
        for statement in ('UPDATE research_publication_summary SET value=\'{}\'',
                          'DELETE FROM research_publication_summary','TRUNCATE research_publication_summary CASCADE'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
        with pytest.raises(psycopg.errors.RaiseException,match='exact original'):
            with conn.transaction():
                conn.execute('''INSERT INTO research_publication_summary(kind,id,shadow_id,recorded_at,value)
                  VALUES('shadow',%s,%s,%s,%s)''',(book,book,row['recorded_at'],Jsonb(row['value']|{'trading_authorized':True})))
    with client_for(settings) as client:
        assert login(client).status_code==303
        data=client.get('/api/status').json();published=data['pnl']['shadow']
        assert data['lifecycle'][0]['state']=='qualification_pending'
        assert published['wallet_sol']['nav']=='10' and published['metrics']['modeled_net_pnl_account']=='0'
        assert not published['coverage']['coverage_complete'] and published['missing_decision_count']>0
        assert not published['financial_acceptance'] and not published['trading_authorized']
        assert len(json.dumps(data))<100000
        assert client.get('/performance').status_code==200
        doc=client.get(f'/published/shadow/{book}/report.json')
        assert doc.status_code==200 and doc.headers['x-evidence-sha256']==published['original_hash']


@pytest.mark.asyncio
async def test_original_negative_assessment_private_inputs_and_cold_restore(settings,monkeypatch,tmp_path):
    settings,book,report=await qualified_fixture(settings,monkeypatch)
    def forbidden(*a,**kw):raise AssertionError('Pages must not collect, audit, replay or republish evidence')
    monkeypatch.setattr(q,'collect',forbidden)
    monkeypatch.setattr(shadow_publication,'publish',forbidden)
    from peritus.execution import shadow_forward,shadow_accounting
    monkeypatch.setattr(shadow_forward,'coverage',forbidden)
    monkeypatch.setattr(shadow_accounting,'report',forbidden)
    with client_for(settings) as client:
        assert login(client).status_code==303
        first=client.get('/api/status').json()
        assert first['strategy_library']['qualified']==0
        assert first['lifecycle'][0]['state']=='qualification_insufficient_evidence'
        item=first['published']['records']['qualification'][0]
        assert item['original_hash'] and item['outcome']==report['outcome']
        for page in ('/research','/performance','/api/status',f'/published/qualification/{book}/report.json'):
            response=client.get(page);assert response.status_code==200
            assert 'PRIVATE INPUT MUST NEVER' not in response.text
        assert 'accepted execution receipt missing' in client.get('/research').text
        doc=client.get(f'/published/qualification/{book}/report.json')
        assert doc.json()=={key:value for key,value in report.items() if key!='deduplicated'}
        assert doc.headers['x-evidence-sha256']==item['original_hash']
        assert client.get(f'/published/release/{uuid.uuid4()}/report.json').status_code==404
        assert client.get(f'/published/native/{book}/report.json').status_code==404
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM research_publication_summary ORDER BY kind,id').fetchall()
        conn.execute(restore_sql())
        # Verify the migration's bounded copy/backfill against existing originals
        # without changing any parent evidence, even temporarily.
        with conn.transaction(force_rollback=True):
            conn.execute('ALTER TABLE research_publication_summary DISABLE TRIGGER research_publication_summary_permanent')
            conn.execute('DELETE FROM research_publication_summary')
            conn.execute('ALTER TABLE research_publication_summary ENABLE TRIGGER research_publication_summary_permanent')
            with pytest.raises(psycopg.errors.RaiseException,match='inconsistent or missing'):
                with conn.transaction():conn.execute(restore_sql())
            source=Path('db/migrations/071_published_research_summary.sql').read_text()
            start=source.index('INSERT INTO research_publication_summary(kind,id,development_id',source.index('-- Existing originals'))
            conn.execute(source[start:source.index('\nCREATE FUNCTION research_published_status',start)])
            assert conn.execute('SELECT * FROM research_publication_summary ORDER BY kind,id').fetchall()==original
    dump=tmp_path/'published.dump'
    subprocess.run(['pg_dump','-Fc','--dbname',settings.database_dsn,'--file',str(dump)],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--no-owner','--exit-on-error','--dbname',settings.database_dsn,str(dump)],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(restore_sql())
        assert conn.execute('SELECT * FROM research_publication_summary ORDER BY kind,id').fetchall()==original
        with pytest.raises(psycopg.errors.RaiseException,match='guards or procedures'):
            with conn.transaction():
                conn.execute('ALTER TABLE strategy_qualification DISABLE TRIGGER zz_qualification_display');conn.execute(restore_sql())
    with client_for(settings) as client:
        assert client.get(f'/published/qualification/{book}/report.json',follow_redirects=False).status_code==303
        assert login(client).status_code==303
        recovered=client.get('/api/status').json()
        assert {k:v for k,v in recovered['published'].items() if k!='daily_activity'}=={
            k:v for k,v in first['published'].items() if k!='daily_activity'}
        assert recovered['published']['daily_activity']['counts']==first['published']['daily_activity']['counts']
        assert recovered['pnl']==first['pnl'] and recovered['lifecycle']==first['lifecycle']
    # Owner-only corruption fixture: downloads/restore must detect a changed
    # original, while page requests never attempt to manufacture a new verdict.
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE strategy_qualification DISABLE TRIGGER strategy_qualification_permanent')
        conn.execute("UPDATE strategy_qualification SET report=jsonb_set(report,'{outcome}','\"rejected\"')")
        conn.execute('ALTER TABLE strategy_qualification ENABLE TRIGGER strategy_qualification_permanent')
    with client_for(settings) as client:
        assert login(client).status_code==303
        assert client.get(f'/published/qualification/{book}/report.json').status_code==503
    with psycopg.connect(settings.database_dsn) as conn:
        with pytest.raises(psycopg.errors.RaiseException,match='inconsistent or missing'):
            conn.execute(restore_sql())


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_projection_and_builders_stay_private_with_only_owner_web_downloads(database,identity):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for sql in ('SELECT * FROM research_publication_summary','INSERT INTO research_publication_summary DEFAULT VALUES',
            "SELECT research_publication_value('shadow',gen_random_uuid())"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)
        for sql in ('SELECT research_published_status()',"SELECT research_published_document('shadow',gen_random_uuid())"):
            if identity=='peritus_lab':conn.execute(sql)
            else:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql)
        conn.rollback()


def test_projection_scalar_array_limits_keep_private_or_oversized_values_out(database):
    from peritus.engine.money import current_report
    metrics={'account_currency':'SOL','modeled_net_pnl_account':'9.000000001','positions':[{}]*6,
        'private_payload':'not for display','daily':[{'utc_date':'2026-10-01','closing_nav_account':'1','private_key':'sentinel'}]*40}
    with psycopg.connect(database,row_factory=dict_row) as conn:
        shown=conn.execute('SELECT research_display_metrics(%s) AS v',(Jsonb(metrics),)).fetchone()['v']
        assert len(shown['daily'])==31 and shown['daily_points_total']==40 and shown['retained_positions']==6
        assert 'sentinel' not in json.dumps(shown) and 'private_payload' not in shown
        reasons=conn.execute('SELECT research_display_reasons(%s) AS v',(Jsonb(['x'*300]*40),)).fetchone()['v']
        assert len(reasons)==32 and len(reasons[0])==160
        assert conn.execute('SELECT research_display_fields(%s,%s) AS v',(Jsonb({'large':'x'*300,'object':{},'small':0}),['large','object','small'])).fetchone()['v']=={'small':0}
        legacy={'modeled_net_pnl_usdc':'1.000001','initial_cash_usdc':'10','ending_cash_usdc':'11.000001',
            'ending_liquidation_nav_usdc':'11.000001','costs_usdc':{'network_reference_micros':'0.000005'},
            'daily':[{'utc_date':'2026-10-01','closing_nav_usdc':'11.000001','change_usdc':'1.000001'}]}
        converted=current_report(conn.execute('SELECT research_display_metrics(%s) AS v',(Jsonb(legacy),)).fetchone()['v'])
        assert converted['account_currency']=='USDC' and converted['ending_cash_account']=='11.000001'
        assert converted['costs_account']['network_reference_units']=='0.000005'
        assert converted['daily'][0]['closing_nav_account']=='11.000001'


def test_performance_keeps_legacy_currency_integer_precision_and_recorded_daily_dates():
    records={key:[] for key in ('development','evaluation','shadow','qualification','release')}
    records['development']=[{'id':'a','recorded_at':'now','source_hash':'s','config_hash':'c','outcome':'exploratory_only','run_kind':'portfolio_replay',
        'summary':{'replay':{'modeled_net_pnl_usdc':'1.000001','daily':[{'utc_date':'2026-10-01','closing_nav_account':'1'},
            {'utc_date':'2026-10-03','closing_nav_account':'3'}]}}}]
    records['shadow']=[{'wallet':{'nav_lamports':'18446744073709551615','net_flows_lamports':'-1'}}]
    result=performance({'records':records})
    assert result['historical']['metrics']['account_currency']=='USDC'
    assert result['historical']['metrics']['modeled_net_pnl_account']=='1.000001'
    assert result['historical']['curve']['points']=='0.00,100.00 600.00,0.00'
    assert result['shadow']['wallet_sol']=={'nav':'18446744073.709551615','net_flows':'-0.000000001'}
    assert result['funded'] is None
    records['development'][0]['run_kind']='factor_screen'
    assert performance({'records':records})['historical'] is None
    for points in ([{'utc_date':'2026-10-01','closing_nav_account':'NaN'}]*2,
        [{'utc_date':'2026-10-01','closing_nav_account':'1'}]*2):
        assert equity_curve({'daily':points}) is None


def test_lifecycle_uses_actual_dates_original_gate_and_does_not_infer_a_live_activation():
    now=datetime(2026,10,24,tzinfo=timezone.utc)
    records={key:[] for key in ('development','evaluation','shadow','qualification','release')}
    published={'records':records};batch={'id':'b','calendar_version':'prospective_v2'}
    validation={'id':'v','batch_id':'b','stage':'validation','begins_at':now+timedelta(days=1),'ends_at':now+timedelta(days=8),'abandoned_at':None}
    def state(items):return lifecycle([batch],items,published,{'development_data_ready':False},False,now)[0]['state']
    assert state([])=='development' and state([validation])=='validation_scheduled'
    validation.update(begins_at=now-timedelta(days=1),ends_at=now+timedelta(days=6));assert state([validation])=='validation_collecting'
    validation['ends_at']=now;assert state([validation])=='validation_publication_pending'
    records['evaluation']=[{'kind':'evaluation','batch_id':'b','stage':'validation','outcome':'exploratory_only','numeric_gate':{'outcome':'rejected'}}]
    assert state([validation])=='validation_not_passed'
    records['evaluation'][0]['numeric_gate'].update(outcome='passed',numeric_pass=True);assert state([validation])=='calibration'
    finalist={**validation,'id':'f','stage':'holdout','begins_at':now+timedelta(days=1),'ends_at':now+timedelta(days=4)}
    assert state([validation,finalist])=='shadow_not_armed'
    finalist['begins_at']=now;assert state([validation,finalist])=='shadow_start_missed'
    finalist['armed_at']=now-timedelta(days=1);assert state([finalist])=='shadow_collecting'
    records['qualification']=[{'kind':'qualification','id':'book','finalist_id':'f','outcome':'insufficient_evidence','missing_reasons':['execution_missing'],'failed_reasons':[]}]
    assert state([finalist])=='qualification_insufficient_evidence'
    records['release']=[{'kind':'release','book_id':'book'}]
    assert state([finalist])=='release_proposed'
    assert not lifecycle([batch],[finalist],published,{},False,now)[0]['trading_authorized']


def test_poll_renders_recorded_evidence_as_text_and_clears_old_results_on_empty_snapshot():
    from test_execution_journal import node_runtime
    source=Path('src/peritus/web/static/app.js').read_text()
    script=r"""
      import vm from 'node:vm';import assert from 'node:assert/strict';
      const nodes=new Map();
      class Node {
        constructor(tag){this.tag=tag;this.children=[];this.dateTime='2026-10-24T00:00:00Z';this.textContent='';}
        append(...children){this.children.push(...children);}
        replaceChildren(){this.children=[];this.textContent='';}
        setAttribute(key,value){this[key]=value;}
        set innerHTML(value){throw Error('HTML interpolation is forbidden');}
      }
      for(const id of ['connection','updated','evidence-stages','qualification-count','qualification-records','release-records',
        'historical-pnl','shadow-pnl','historical-evidence','shadow-evidence'])nodes.set('#'+id,new Node(id));
      const ctx={document:{querySelector:s=>nodes.get(s)??null,querySelectorAll:()=>[],createElement:t=>new Node(t),createElementNS:(ns,t)=>new Node(t)},
        window:{setTimeout:()=>{}},Date};
      vm.runInNewContext(process.argv[1],ctx);
      const attack='<img src=x onerror="throw Error()">';
      const records={qualification:[{id:'book',outcome:'insufficient_evidence',missing_reasons:[attack],failed_reasons:[],missing_reason_count:1,failed_reason_count:0,source_hash:'s',config_hash:'c',original_hash:'h'}],release:[]};
      ctx.renderEvidence({lifecycle:[{state:'shadow_collecting',reason:attack,research_paused:true}],published:{records,qualified:0,release_eligible:0},
        pnl:{historical:{id:'run',as_of:'now',outcome:'exploratory_only',source_hash:'s',metrics:{modeled_net_pnl_account:'1.000000001',account_currency:'SOL',daily:[{utc_date:'2026-10-24',closing_nav_account:'11',change_account:'1'}],daily_points_total:1},
          curve:{points:'0,0 600,100',first_date:'a',last_date:'b',minimum:'1',maximum:'2'}},shadow:null}});
      function flatten(node){return [node.textContent,...node.children.flatMap(flatten)];}
      assert.ok(flatten(nodes.get('#qualification-records')).some(t=>t.includes(attack)));
      assert.ok(flatten(nodes.get('#evidence-stages')).includes(attack));
      assert.equal(nodes.get('#historical-pnl').textContent,'1.000000001 SOL');
      assert.equal(nodes.get('#shadow-pnl').textContent,'—');
      ctx.renderEvidence({published:{records:{qualification:[],release:[]},qualified:0,release_eligible:0},pnl:{historical:null,shadow:null}});
      assert.equal(nodes.get('#historical-pnl').textContent,'—');
      assert.ok(!flatten(nodes.get('#historical-evidence')).some(t=>t.includes('1.000000001')));
      assert.ok(!flatten(nodes.get('#qualification-records')).some(t=>t.includes(attack)));
    """
    done=subprocess.run([node_runtime(),'--input-type=module','-e',script,source],capture_output=True,text=True,timeout=15)
    assert done.returncode==0,done.stdout+done.stderr
