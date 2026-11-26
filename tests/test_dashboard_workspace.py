"""Dashboard-only observations. Synthetic fixtures prove display mechanics only."""
from pathlib import Path
import json
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.web.app import create_app
from peritus.web.workspace import account, percent, sol, strategies
from peritus.web.workspace import strategy_rows
from peritus.db import make_pool
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.wallet_risk_store import RiskStore
from test_auth import login
from test_activation import ready_fixture
from test_capture_boundary import ROLE, install_grants
from test_execution_signature import prepare, raw_signed, public_wire
from test_wallet_ledger import WALLET, BLOCK, MINT, packet


def test_exact_units_missing_account_and_cross_wallet_history():
    assert sol('9007199254740993') == '9007199.254740993'
    assert sol('-1') == '-0.000000001'
    for value in (None, True, 1.5, 'NaN', 'Infinity', '1e9', '１', '', '9'*41):
        assert sol(value) is None
    assert percent({'loss_units':'1','peak_units':'3'}) == '33.33'
    assert percent({'loss_units':'0','peak_units':'0'}) is None
    base={'authority':{'wallet':'one','mode':'disabled','capital_lamports':'0'},'wallet':None,'risk':None}
    value=account(base,{'wallet':'two','equity':[{'nav_lamports':'1000000000','at':'2026-10-30T00:00:00Z'}]})
    assert value['nav_sol'] is None and value['realized_sol'] is None
    assert value['position_count'] is None and value['equity']==[]
    base['wallet']={'projection_present':True,'history_complete':False,'reconciliation_required':True,'realized_pnl_lamports':'99'}
    assert account(base,None)['realized_sol'] is None
    history={'wallet':'one','equity':[
        {'at':'2026-10-30T00:00:00Z','nav_lamports':'1000000000','observation_complete':True,'reconciliation_required':False},
        {'at':'2026-10-30T00:01:00Z','nav_lamports':None,'observation_complete':True,'reconciliation_required':False},
        {'at':'2026-10-30T00:02:00Z','nav_lamports':'2000000000','observation_complete':True,'reconciliation_required':False}]}
    points=account(base,history)['equity']
    assert len(points)==3 and not points[1]['usable'] and points[1]['nav_sol'] is None
    history['equity'][1]['at']='not-a-clock'
    assert account(base,history)['equity']==[]


def test_strategy_stats_never_borrow_raw_private_or_reference_book_summary():
    item={'id':'variant','config_hash':'config','latest_run':'run','title':'Reference','feature_family':'momentum',
          'eligibility':'research_only','config':{},'evidence_role':'reference','summary':{'private':'sentinel'}}
    published={'records':{'development':[{'id':'run','config_hash':'config','source_hash':'source',
      'summary':{'replay':{'account_currency':'SOL','modeled_net_pnl_account':'7','trade_statistics':{'sqn':'3'}}}}],
      'qualification':[],'release':[]}}
    value=strategies([item],published,{})[0]
    assert value['net_pnl'] is None and value['sqn'] is None and 'sentinel' not in json.dumps(value)
    item['evidence_role']='candidate'
    assert strategies([item],published,{})[0]['net_pnl']=='7'
    published['records']['development'][0]['config_hash']='different'
    assert strategies([item],published,{})[0]['net_pnl'] is None
    published['records']['release']=[{'id':'newer','config_hash':'config'}]
    active={'id':'champion','config_hash':'config'}
    row=strategies([item],published,{'authority':{'release_id':'champion'}},active)[0]
    assert row['status']=='active' and row['release_id']=='champion'


@pytest.mark.asyncio
async def test_champion_is_pinned_before_recent_configurations_without_raw_run_summary(database):
    import hashlib
    from peritus.research.registry import load_idea,register_idea,register_variant
    from peritus.research.files import canonical
    async with make_pool(database) as pool:
        async with pool.connection() as conn:
            idea=await register_idea(conn,load_idea(Path('config')))
            for index in range(25):
                config={'direction':'long_only','horizon_minutes':20,'top_n':3,'labelled_test_variant':index}
                digest=hashlib.sha256(canonical(config)).hexdigest()
                variant=await register_variant(conn,idea,config,digest)
                if index==0:champion,champion_hash=variant,digest
            rows=await strategy_rows(conn,{'config_hash':champion_hash})
            assert len(rows)==20 and rows[0]['id']==champion
            assert all('summary' not in row for row in rows)
        from peritus.web.app import snapshot
        value=await snapshot(pool,Path('config'))
        assert value['workspace']['strategy_total']==25
        assert len(value['workspace']['strategies'])==20
        assert value['research_progress']['registered_configurations']==25


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_history_is_owner_display_only_without_raw_books(database,identity):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        if identity=='peritus_lab':
            value=conn.execute('SELECT execution_dashboard_history() AS value').fetchone()['value']
            assert value['equity']==[] and value['trades']==[] and value['wallet'] is None
            assert value['signing_authorized'] is False and value['submission_authorized'] is False
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT execution_dashboard_history()')
        for table in ('execution_risk_event','execution_wallet_event','execution_wallet_receipt','execution_intent'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT * FROM '+table)
        conn.rollback()


@pytest.mark.asyncio
async def test_bounded_original_curve_and_actual_pending_failed_reverted_effects(settings,monkeypatch,tmp_path):
    settings,authority,_,_,release,ledger,risk,_,_=await ready_fixture(settings,monkeypatch)
    # Approved, disabled owner wallet; this test never activates funded execution.
    with risk.transaction(WALLET) as conn:
        row,state=risk.load(conn,WALLET)
        for _ in range(242):
            value=risk.write(conn,row,state,uuid.uuid4(),{'kind':'valuation'})
            row={**row,'sequence':row['sequence']+1,'head_hash':value['head_hash']};state=value['state']
    intent=prepare(settings.database_dsn,WALLET,mint=MINT)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        raw_signed(conn,intent,public_wire())
    observed=packet(slot=1000000,wallet_before=1000000000,wallet_after=999999893)
    receipt=ledger.retain(WALLET,observed,BLOCK,0)
    applied=ledger.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':receipt})
    assert applied['result']['applied'], applied['state']['issues']
    def history():
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            return conn.execute('SELECT execution_dashboard_history() AS value').fetchone()['value']
    value=history()
    assert len(value['equity'])==240 and len(value['trades'])==1
    assert int(value['equity'][0]['sequence'])<int(value['equity'][-1]['sequence'])
    trade=value['trades'][0]
    assert trade['accounting_status']=='pending_finality'
    assert trade['token_delta_raw']=='50' and trade['native_delta_lamports']=='-107' and trade['fee_lamports']=='5'
    assert 'raw_result' not in json.dumps(value) and 'canonical_event' not in json.dumps(value)
    ledger.append(WALLET,uuid.uuid4(),{'kind':'rollback','receipt_id':receipt})
    assert history()['trades'][0]['accounting_status']=='reverted'
    # Page/status reads must not load/replay either journal or execute an action.
    def forbidden(*args,**kwargs):raise AssertionError('Dashboard reads cannot replay journals')
    monkeypatch.setattr(LedgerStore,'load',forbidden);monkeypatch.setattr(RiskStore,'load',forbidden)
    with TestClient(create_app(type(settings).model_validate(settings.model_dump())),base_url='https://testserver') as client:
        assert login(client).status_code==303
        for route in ('/','/research','/performance','/api/status'):
            response=client.get(route);assert response.status_code==200
        display=client.get('/api/status').json()['workspace']['account']
        assert len(display['equity'])==240 and display['trades'][0]['accounting_status']=='reverted'
        assert display['realized_sol'] is None and display['mode']=='disabled'
    # The new reader and its indexes survive a real isolated dump/restore.
    import subprocess
    dump=tmp_path/'dashboard.dump'
    subprocess.run(['pg_dump','-Fc','--no-owner','--no-privileges','-f',str(dump),settings.database_dsn],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','-d',settings.database_dsn,str(dump)],check=True,capture_output=True)
    assert history()['trades'][0]['accounting_status']=='reverted'
    with psycopg.connect(settings.database_dsn) as conn:
        source=Path('deploy/restore-check.sh').read_text()
        check=source.split('-- dashboard_history_restore_v1_begin')[1].split('-- dashboard_history_restore_v1_end')[0]
        conn.execute('DO $$ BEGIN\n'+check+'END $$;')
