"""Mechanical modeled shadow evidence only; no profitability or wallet fills."""
import asyncio
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.pubkey import Pubkey

from peritus.db import make_pool
from peritus.execution import shadow,shadow_accounting as bookkeeper,shadow_operations as ops,quote_operations
from peritus.execution.jupiter import BuildOrder,canonical_pool
from test_shadow_reservations import fixture,NOW,record
from test_finalists import evidence
from test_capture_boundary import ROLE,install_grants


def fixture_book(**changes):
    old,target=fixture(**changes);manifest={k:v for k,v in old.items() if k!='book_hash'}
    manifest.update(version='shadow_book_native_sol_v2',scope='conservative_shadow_simulation')
    book=manifest|{'book_hash':shadow.digest(manifest)}
    return book,target.model_copy(update={'book_hash':book['book_hash']})


def buy(book,target,events,state=None,at=NOW):
    state=record(book,state or shadow.initial(book),events,{'kind':'target','target':shadow.target_manifest(book,target,now=at,state=state)},at)
    state=record(book,state,events,shadow.reserve_command(book,state,target.ranked[0].mint,90,now=at),at)
    e=state['entries'][0];order=BuildOrder.model_validate_json(json.dumps(e['quote_order']))
    when=order.not_before
    q=bookkeeper.Quote(id=uuid.uuid4(),order=order,build_hash='c'*64,available_at=when,
        valid_until=when+timedelta(seconds=9),minimum_output=100,origin='fixture')
    state=record(book,state,events,{'kind':'shadow_buy','reservation_id':e['id'],'quote':q.model_dump(mode='json')},when)
    return state,when


def sell_quote(book,p,at,output):
    identity=uuid.uuid4()
    order=BuildOrder(operation_id=identity,order_id=uuid.uuid5(identity,'quote'),source_hash=book['source_hash'],
        config_hash=book['config_hash'],wallet=book['wallet'],mint=p['mint'],pool=p['pool'],side='sell',
        amount=int(p['base_units']),minimum_output=1,slippage_bps=100,decision_at=at,not_before=at,expires_at=at+timedelta(seconds=120))
    return bookkeeper.Quote(id=uuid.uuid4(),order=order,build_hash='d'*64,available_at=at,
        valid_until=at+timedelta(seconds=9),minimum_output=output,origin='fixture').model_dump(mode='json')


def assert_balanced(state):
    totals={}
    for row in state['balances']:totals[row['asset']]=totals.get(row['asset'],0)+int(row['units'])
    assert all(n==0 for n in totals.values())
    assert int(state['cash_lamports'])==int(state['available_lamports'])+int(state['reserved_lamports'])
    assert state['fill_authorized'] is False and state['trading_authorized'] is False and state['quote_shadow_accepted'] is False


def test_modeled_buy_hold_mark_full_exit_balanced_pnl_rent_and_recovery():
    book,target=fixture_book();events=[];state,opened=buy(book,target,events)
    p=state['positions'][0];basis=int(p['entry_cost_lamports']);cost=int(p['entry_notional_lamports'])
    assert p['base_units']=='100' and p['opened_at']==opened.isoformat()
    assert p['planned_exit_at']==(opened+timedelta(minutes=book['spec']['horizon_minutes'])).isoformat()
    assert state['nav_lamports']==state['cash_lamports'] and p['mark_state']=='unavailable'
    q=sell_quote(book,p,opened+timedelta(seconds=1),cost+20_000_000)
    state=record(book,state,events,{'kind':'mark','quotes':[{'mint':p['mint'],'quote':q}]},opened+timedelta(seconds=1))
    assert state['positions'][0]['mark_state']=='fresh' and int(state['nav_lamports'])>int(state['cash_lamports'])
    at=opened+timedelta(minutes=book['spec']['horizon_minutes'])
    q=sell_quote(book,p,at,cost+20_000_000)
    state=record(book,state,events,{'kind':'shadow_sell','position_id':p['id'],'quote':q,'rent_refund_lamports':p['rent_lamports']},at)
    expected=q['minimum_output']-book['spec']['network_fee_lamports']-(q['minimum_output']*book['spec']['uncertain_friction_bps']+9999)//10000+int(p['rent_lamports'])-basis
    assert state['closed_trades']==1 and state['realized_pnl_lamports']==str(expected)
    assert int(state['cash_lamports'])==book['spec']['initial_cash_units']+expected
    assert not state['positions'] and not state['entries']
    assert shadow.replay(book,events)['state']==state;assert_balanced(state)
    summary=bookkeeper.report(book,events,at)
    assert summary['trade_statistics']['n']==1 and summary['modeled_net_pnl_account']==str(__import__('decimal').Decimal(expected)/10**9)
    assert summary['quote_origin_counts']=={'fixture':2} and not summary['qualification_eligible']
    with pytest.raises(ValueError,match='shadow_report_clock'):bookkeeper.report(book,events,at-timedelta(seconds=1))


def test_retained_quote_cannot_backdate_position_opening_or_shorten_hold():
    book,target=fixture_book();events=[];state,opened=buy(book,target,events)
    before=events[-2]['projection'];command=events[-1]['command'];at=opened+timedelta(seconds=2)
    state=shadow.apply(book,before,command,at=at)
    assert state['positions'][0]['opened_at']==at.isoformat()
    assert state['positions'][0]['planned_exit_at']==(at+timedelta(minutes=book['spec']['horizon_minutes'])).isoformat()


def test_stale_or_unavailable_marks_never_invent_cash_and_failed_exit_retains_slot_basis_and_clock():
    book,target=fixture_book();events=[];state,opened=buy(book,target,events);p=deepcopy(state['positions'][0])
    q=sell_quote(book,p,opened+timedelta(seconds=1),int(p['entry_cost_lamports']))
    state=record(book,state,events,{'kind':'mark','quotes':[{'mint':p['mint'],'quote':q}]},opened+timedelta(seconds=1))
    state=record(book,state,events,{'kind':'clock'},opened+timedelta(seconds=12))
    assert state['positions'][0]['mark_lamports']=='0' and state['nav_lamports']==state['cash_lamports']
    at=opened+timedelta(minutes=book['spec']['horizon_minutes'])
    state=record(book,state,events,{'kind':'exit_unavailable','position_id':p['id'],'reason':'quote_unavailable'},at)
    retained=state['positions'][0]
    for key in ('id','base_units','entry_cost_lamports','opened_at','planned_exit_at'):assert retained[key]==p[key]
    assert retained['exit_attempts']==1
    with pytest.raises(ValueError,match='backoff'):
        shadow.apply(book,state,{'kind':'exit_unavailable','position_id':p['id'],'reason':'quote_unavailable'},at=at+timedelta(seconds=1))
    assert_balanced(state)


def test_flow_adjusted_peak_and_exact_drawdown_latch_cancel_pending_and_persist():
    book,target=fixture_book(maximum_drawdown_bps=1000);events=[]
    state,opened=buy(book,target,events)
    # This top-five first slot costs less than 10%; preserve it when a flow
    # changes account size without manufacturing a return or clearing a latch.
    oldpeak=int(state['adjusted_peak_lamports'])
    state=record(book,state,events,{'kind':'cash_flow','direction':'deposit','lamports':'1000000000'},opened)
    assert int(state['adjusted_peak_lamports'])==oldpeak+1_000_000_000
    assert state['realized_pnl_lamports']=='0' and not state['entry_latched']
    # Zero mark on a 20% top-one investment crosses a strict 10% bound.
    book,target=fixture_book(top_n=1,maximum_drawdown_bps=1000);events=[];state,opened=buy(book,target,events)
    assert state['entry_latched'] and state['positions'][0]['exit_reason']=='drawdown_reduction'
    assert not state['entries']
    later=record(book,state,events,{'kind':'cash_flow','direction':'deposit','lamports':'10000000000'},opened)
    assert later['entry_latched'] and shadow.replay(book,events)['state']==later


@pytest.mark.parametrize('offset,latched',[(-1,False),(0,True),(1,True)])
def test_shadow_latch_uses_exact_fraction_at_forty_percent_even_if_display_rounds_up(offset,latched):
    book,target=fixture_book(top_n=1);events=[];state,opened=buy(book,target,events)
    remainder=(-int(state['cash_lamports']))%3
    if remainder:state=record(book,state,events,{'kind':'cash_flow','direction':'deposit','lamports':str(remainder)},opened)
    cash=int(state['cash_lamports']);desired_peak=cash*5//3+offset
    wanted=desired_peak-cash;fee=book['spec']['network_fee_lamports'];bps=book['spec']['uncertain_friction_bps']
    output=(wanted+fee)*10000//(10000-bps)
    while output-fee-(output*bps+9999)//10000<wanted:output+=1
    p=state['positions'][0];at=opened+timedelta(seconds=1)
    state=record(book,state,events,{'kind':'mark','quotes':[{'mint':p['mint'],'quote':sell_quote(book,p,at,output)}]},at)
    assert int(state['nav_lamports'])==desired_peak
    state=record(book,state,events,{'kind':'mark','quotes':[{'mint':p['mint'],'quote':None}]},at+timedelta(seconds=1))
    assert state['entry_latched'] is latched
    frac=state['maximum_drawdown_fraction']
    assert (int(frac['loss_units'])*10000>=int(frac['peak_units'])*4000) is latched


def test_labeled_landed_failures_cost_gas_but_readonly_exit_unavailability_does_not():
    book,target=fixture_book(top_n=1);events=[];state,opened=buy(book,target,events);p=state['positions'][0]
    at=accounts_time(p['exit_due_at']);old=int(state['cash_lamports'])
    state=record(book,state,events,{'kind':'modeled_failure','position_id':p['id'],'reservation_id':None,'origin':'fixture'},at)
    assert int(state['cash_lamports'])==old-book['spec']['network_fee_lamports']
    assert state['positions'][0]['base_units']==p['base_units']
    at+=timedelta(seconds=book['spec']['exit_retry_seconds'])
    state=record(book,state,events,{'kind':'exit_unavailable','position_id':p['id'],'reason':'provider_unavailable'},at)
    assert int(state['cash_lamports'])==old-book['spec']['network_fee_lamports']
    assert_balanced(state)


@pytest.mark.asyncio
async def setup_book(settings):
    wallet=str(Pubkey.new_unique());settings=settings.model_copy(update={'trading_wallet_address':wallet})
    from peritus.research.spec import ReplaySpec
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    spec=spec.model_copy(update={'entry_delay_seconds':1,'exit_delay_seconds':1,'exit_retry_seconds':1,'top_n':3})
    mint=str(Pubkey.new_unique())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings,spec)
            await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,verified_graduation_at,
                verified_slot,pool,quote_mint) VALUES(%s,'labeled fixture',now(),now(),'verified',now(),1,%s,%s)''',
                (mint,canonical_pool(mint),shadow.SOL))
        book=await ops.open_book(pool,settings,facts['run_id'],facts['variant_id'])
    return settings,book,mint


@pytest.mark.asyncio
async def test_persistent_sql_book_replays_modeled_inventory_marks_and_exit_after_real_dump_restore(settings,tmp_path):
    settings,book,mint=await setup_book(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        now=datetime.now(timezone.utc)
        target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='a'*64,
            decision_at=now,available_at=now,ranked=[shadow.Ranked(mint=mint,pool=canonical_pool(mint),score='1')])
        await ops.record_target(pool,settings,identity,target)
        pending=await ops.reserve(pool,settings,identity,target.id,mint,90)
        entry=pending['reservation'];order=BuildOrder.model_validate_json(json.dumps(entry['quote_order']))
        await asyncio.sleep(max(0,(order.not_before-datetime.now(timezone.utc)).total_seconds()))
        at=datetime.now(timezone.utc)
        q=bookkeeper.Quote(id=uuid.uuid4(),order=order,build_hash='b'*64,available_at=at,
            valid_until=at+timedelta(seconds=9),minimum_output=100,origin='fixture')
        command={'kind':'shadow_buy','reservation_id':entry['id'],'quote':q.model_dump(mode='json')};event=uuid.uuid4()
        async with pool.connection() as conn:
            delayed=at+timedelta(seconds=2)
            projected=(await (await conn.execute('SELECT shadow_v2_transition(%s,%s,%s,%s) AS state',
                (Jsonb(book),Jsonb(pending['state']),Jsonb(command),delayed))).fetchone())['state']
            assert projected==shadow.apply(book,pending['state'],command,at=delayed)
            assert accounts_time(projected['positions'][0]['opened_at'])==delayed
        bought=await ops.record_accounting(pool,settings,identity,event,command,at=at)
        assert (await ops.record_accounting(pool,settings,identity,event,command))['deduplicated']
        p=bought['state']['positions'][0]
        async with pool.connection() as conn:
            for command,when in [({'kind':'cash_flow','direction':'deposit','lamports':'1000000'},at),
                ({'kind':'cash_flow','direction':'withdrawal','lamports':'1000000'},at),
                ({'kind':'modeled_failure','position_id':p['id'],'reservation_id':None,'origin':'fixture'},accounts_time(p['exit_due_at'])),
                ({'kind':'exit_unavailable','position_id':p['id'],'reason':'provider_unavailable'},accounts_time(p['exit_due_at']))]:
                expected=shadow.apply(book,bought['state'],command,at=when)
                observed=(await (await conn.execute('SELECT shadow_v2_transition(%s,%s,%s,%s) AS state',
                    (Jsonb(book),Jsonb(bought['state']),Jsonb(command),when))).fetchone())['state']
                assert observed==expected
        opid=uuid.uuid4();order=await ops.admit_position_quote(pool,settings,identity,uuid.UUID(p['id']),opid,1)
        assert await ops.admit_position_quote(pool,settings,identity,uuid.UUID(p['id']),opid,1)==order
        with pytest.raises(ValueError,match='identity_immutable'):
            await ops.admit_position_quote(pool,settings,identity,uuid.UUID(p['id']),opid,2)
        at=datetime.now(timezone.utc)
        q=bookkeeper.Quote(id=uuid.uuid4(),order=order,build_hash='d'*64,available_at=at,
            valid_until=at+timedelta(seconds=9),minimum_output=int(p['entry_notional_lamports'])+20_000_000,origin='fixture')
        marked=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'mark','quotes':[{'mint':mint,'quote':q.model_dump(mode='json')}]},at=at)
        assert marked['state']['positions'][0]['mark_state']=='fresh'
        # Bypass Python deliberately: independent SQL equations must refuse
        # projections with internally recomputed hashes but invented economics.
        async with pool.connection() as conn:
            at=datetime.now(timezone.utc);command={'kind':'clock'}
            legitimate=shadow.apply(book,marked['state'],command,at=at)
            for path,value in [(('cash_lamports',),'99999999999'),(('positions',0,'base_units'),'101'),
                (('positions',0,'entry_cost_lamports'),'1'),(('positions',0,'mark_lamports'),'99999999999'),
                (('costs_lamports','network'),'0'),(('fill_authorized',),True),(('entry_latched',),True),
                (('maximum_drawdown_fraction','loss_units'),'99999999999')]:
                forged=deepcopy(legitimate);node=forged
                for key in path[:-1]:node=node[key]
                node[path[-1]]=value;eid=uuid.uuid4()
                with pytest.raises(psycopg.errors.RaiseException,match='projection'):
                    async with conn.transaction():
                        await conn.execute('''INSERT INTO shadow_event(id,book_id,sequence,previous_hash,command,command_hash,
                            projection,projection_hash,event_hash,at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                            (eid,identity,marked['sequence']+1,marked['head_hash'],Jsonb(command),shadow.digest(command),
                                Jsonb(forged),shadow.digest(forged),shadow.event_identity(book,marked['sequence']+1,
                                    eid,marked['head_hash'],command,forged,at),at))
        # A ranking change schedules a bounded exit without resetting opening
        # time or silently changing inventory. No real transaction is sent.
        empty=target.model_copy(update={'id':uuid.uuid4(),'decision_at':datetime.now(timezone.utc),'ranked':[]})
        reduced=await ops.record_target(pool,settings,identity,empty)
        assert reduced['state']['positions'][0]['exit_reason']=='universe_reduction'
        async with pool.connection() as conn:expected=await ops.recover(conn,identity)
    dump=tmp_path/'shadow-accounting.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],check=True,capture_output=True,timeout=20)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await ops.recover(conn,identity)==expected
        await asyncio.sleep(max(0,(accounts_time(expected[1]['state']['positions'][0]['exit_due_at'])-datetime.now(timezone.utc)).total_seconds()))
        order=await ops.admit_position_quote(pool,settings,identity,uuid.UUID(p['id']),uuid.uuid4(),1)
        at=datetime.now(timezone.utc)
        q=bookkeeper.Quote(id=uuid.uuid4(),order=order,build_hash='e'*64,available_at=at,
            valid_until=at+timedelta(seconds=9),minimum_output=int(p['entry_notional_lamports'])+20_000_000,origin='fixture')
        command={'kind':'shadow_sell','position_id':p['id'],'quote':q.model_dump(mode='json'),'rent_refund_lamports':p['rent_lamports']}
        sold=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),command,at=at)
        assert sold['state']['closed_trades']==1 and not sold['state']['positions'];assert_balanced(sold['state'])
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(sql)


def accounts_time(value):return datetime.fromisoformat(value)


@pytest.mark.asyncio
async def test_retained_mock_provider_quote_preserves_original_clock_and_sql_evidence_binding(settings):
    from test_jupiter_operations import candidate
    from test_jupiter_build import payload
    settings,order,_=await candidate(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200,json=payload(order)))) as client:
            receipt=await quote_operations.run(pool,settings,order.operation_id,client)
        async with pool.connection() as conn:
            q=await ops.quote_observation(conn,order.operation_id)
            assert q.available_at==receipt['evidence'].received_at
            assert q.valid_until==receipt['evidence'].request_started_at+timedelta(seconds=10)
            book={'source_hash':order.source_hash,'config_hash':order.config_hash,'wallet':order.wallet,
                'source_run_id':str((await (await conn.execute('SELECT source_run_id FROM jupiter_build_operation WHERE id=%s',
                    (order.operation_id,))).fetchone())['source_run_id'])}
            book['variant_id']=str((await (await conn.execute('SELECT variant_id FROM jupiter_build_operation WHERE id=%s',
                (order.operation_id,))).fetchone())['variant_id'])
            await conn.execute('SELECT shadow_v2_quote(%s,%s,%s,%s)',(Jsonb(book),Jsonb(q.model_dump(mode='json')),q.available_at,'buy'))
            for update in ({'id':str(uuid.uuid4())},{'valid_until':(q.valid_until+timedelta(microseconds=1)).isoformat()},
                {'build_hash':'f'*64},{'minimum_output':100}):
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():
                        await conn.execute('SELECT shadow_v2_quote(%s,%s,%s,%s)',
                            (Jsonb(book),Jsonb(q.model_dump(mode='json')|update),q.available_at,'buy'))


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_private_shadow_equations_are_denied_after_stale_execute_grant(settings,identity):
    from peritus.operations.boundary import database_checks
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT EXECUTE ON FUNCTION shadow_v2_initial(jsonb) TO {ROLE}')
            install_grants(conn,identity)
            if identity in ('peritus_agent','peritus_research','peritus_lab'):
                assert database_checks(conn,{identity:ROLE})[identity]['passed']
                conn.execute(f'GRANT EXECUTE ON FUNCTION shadow_v2_initial(jsonb) TO {ROLE}')
                assert database_checks(conn,{identity:ROLE})[identity]['provider_tools_callable']
                install_grants(conn,identity)
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute("SELECT shadow_v2_initial('{}')")
        finally:conn.rollback()


def test_sql_posting_matches_binary_python_order_for_mixed_case_base58_accounts(database):
    from peritus.data.solana import SOL
    book,_=fixture_book();before=shadow.initial(book)
    accounts=['rent:AYY8xuLRrse9w2kxYFt7shgWALTNoDJKpCSyYwvkExW4',
        'rent:ArNmaABhEcMgmbbE6ETmAiZ7cvyQKbrtq7NSf5Qj4SnR']
    transfers=[(SOL,'wallet:cash',account,1) for account in reversed(accounts)]
    transfers.extend((account.split(':',1)[1],'external:fixture','inventory:fixture',1) for account in reversed(accounts))
    expected=deepcopy(before);bookkeeper.post(expected,NOW,'labeled collation regression',transfers)
    with psycopg.connect(database,row_factory=dict_row) as conn:
        actual=conn.execute('SELECT shadow_v2_post(%s,%s) AS value',(Jsonb(before),Jsonb(transfers))).fetchone()['value']
        assert actual==expected
        keys=[(row['asset'],row['account']) for row in actual['balances']]
        assert keys==sorted(keys) and [r['account'] for r in actual['balances'] if r['account'].startswith('rent:')]==accounts
        source=Path('deploy/restore-check.sh').read_text()
        block=source.split('-- shadow_balance_binary_order_restore_v1_begin')[1].split('-- shadow_balance_binary_order_restore_v1_end')[0]
        check='DO $$ BEGIN\n'+block+'END $$;'
        conn.execute(check)
        # A restore lacking the canonical fix must be visibly refused.
        with pytest.raises(psycopg.errors.RaiseException,match='locale independent'):
            with conn.transaction():
                original=conn.execute("SELECT pg_get_functiondef('shadow_v2_post(jsonb,jsonb)'::regprocedure) AS value").fetchone()['value']
                legacy=original.replace('ORDER BY asset COLLATE "C",account COLLATE "C"','ORDER BY asset,account')
                conn.execute(legacy);conn.execute(check)
        conn.execute(check)
    assert before==shadow.initial(book)
