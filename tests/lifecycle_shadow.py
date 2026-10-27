"""Labelled native-input adapter around the unchanged forward/shadow machinery."""
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import uuid
from functools import lru_cache

from solders.pubkey import Pubkey
from peritus.engine.screen import index_round
from peritus.execution.jupiter import canonical_pool
from peritus.operations.integrity import auditor_hash
from peritus.research.files import canonical,checksum
from lifecycle_fixture import rounds


@lru_cache(maxsize=1)
def native_packet(root,begin,end):
    begin=begin.astimezone(timezone.utc);end=end.astimezone(timezone.utc)
    directory=root/'fixture-native';directory.mkdir(exist_ok=True)
    base=begin-timedelta(days=1);warmup=begin-timedelta(minutes=40)
    records=[];snapshots=[]
    for row in rounds(base,4,active_minutes=700,selection_minutes=650):
        due=datetime.fromisoformat(row['due_at'])
        if not warmup<=due<end:continue
        for point in row['observations']:
            mint=str(Pubkey.from_bytes(hashlib.sha256(point['mint'].encode()).digest()))
            point['mint']=mint;point['pool']=canonical_pool(mint)
        row['selected_pools']=[p['pool'] for p in row['observations'] if p['selected']]
        row['fixture_label']='Synthetic feature/audit input boundary; never live native acceptance'
        identity=uuid.uuid5(uuid.NAMESPACE_URL,'peritus-lifecycle:'+due.isoformat());path=directory/(str(identity)+'.json')
        path.write_bytes(canonical(row)+b'\n');sha=checksum(path);available=datetime.fromisoformat(row['available_at'])
        records.append((identity,'labeled native-input fixture',str(path.relative_to(root)),sha,path.stat().st_size,
            len(row['observations']),available,available,None))
        snapshots.append((identity,due,available,'0'*64,row['selected_pools'],len(row['observations']),len(row['observations'])))
    return records,snapshots


async def native_fixture(pool,settings,begin,end):
    """Capture only available synthetic inputs; audit only closed originals."""
    records,snapshots=native_packet(settings.data_dir,begin,end)
    version=auditor_hash(settings.config_file.parent.parent)
    async with pool.connection() as conn:
        at=(await (await conn.execute('SELECT clock_timestamp() AS at')).fetchone())['at']
        last=(await (await conn.execute('SELECT max(due_at) AS due FROM snapshot_round')).fetchone())['due']
        selected=[(record,snapshot) for record,snapshot in zip(records,snapshots,strict=True)
            if (last is None or snapshot[1]>last) and record[6]<=at]
        markets={}
        for record,_ in selected:
            row=json.loads((settings.data_dir/record[2]).read_text())
            for point in row['observations']:
                markets.setdefault(point['mint'],(point['mint'],record[6],record[6],point['graduated_at'],point['pool']))
        async with conn.cursor() as cursor:
            await cursor.executemany("""INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'labeled native-input fixture',%s,%s,
                'verified',%s,1,%s,'So11111111111111111111111111111111111111112') ON CONFLICT DO NOTHING""",list(markets.values()))
            await cursor.executemany('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,
                first_received,created_at,verified_remote_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',[pair[0] for pair in selected])
            await cursor.executemany('''INSERT INTO snapshot_round(id,due_at,decided_at,policy_version,selected_pools,candidate_count,refreshed_count)
                VALUES(%s,%s,%s,%s,%s,%s,%s)''',[pair[1] for pair in selected])
        await conn.execute('''INSERT INTO collection_audit(round_id,auditor_hash,input_hash,checked_at,outcome,observations,
            selected_observations,invalid_selected,unreviewed_selected,missing_mark)
            SELECT s.id,%s,collection_round_identity(s.id),s.decided_at+interval '1 second','passed',s.candidate_count,
              cardinality(s.selected_pools),0,0,false FROM snapshot_round s
            WHERE s.due_at>=%s AND s.due_at<%s AND s.due_at<=clock_timestamp()-interval '2 minutes'
              AND NOT EXISTS(SELECT FROM collection_audit a WHERE a.round_id=s.id AND a.auditor_hash=%s)''',
              (version,begin-timedelta(minutes=40),end,version))
    await archive_native_fixture(pool,settings)
    return len(selected)


def fixture_feature_history(settings,records,deadline=None):
    """Only the raw-native input adapter is stubbed; causal features are real."""
    history=[]
    for record in records:
        original=record['raw'];path=settings.data_dir/original['relative_path']
        if path.stat().st_size!=original['byte_size'] or checksum(path)!=original['sha256']:raise ValueError('Synthetic input changed')
        row=json.loads(path.read_text())
        assert row['fixture_label']=='Synthetic feature/audit input boundary; never live native acceptance'
        history.append(index_round(row))
    return history


async def technical_fixture_quote(settings,clock,facts,order):
    """Mock provider only; real original probes/effects/program/acceptance path."""
    from peritus.engine.amm import Reserves,Fees,FeeTier,FeeSchedule,buy_exact_base,sell_exact_base
    from test_whole_execution import durable
    from peritus.execution import technical
    clock.refresh()
    base=10**13;quote=235*10**9 if order.side=='buy' else 300*10**9
    reserves=Reserves(base,quote);fees=FeeSchedule((FeeTier(0,Fees(30,20,10)),),10**15,True)
    if order.side=='buy':
        output=base*order.amount//(quote+order.amount)*98//100
        trade=buy_exact_base(reserves,fees,output,maximum_quote=order.amount)
        pool_quote=trade.curve_quote+trade.lp_fee;quoted=trade.base_amount
    else:
        trade=sell_exact_base(reserves,fees,order.amount)
        pool_quote=trade.curve_quote-trade.lp_fee;quoted=trade.user_quote
    movements={'amount':order.amount,'base':trade.base_amount,'pool_quote':pool_quote,
        'protocol':trade.protocol_fee,'creator':trade.creator_fee,'user_quote':trade.user_quote}
    if clock.now()<order.not_before+timedelta(milliseconds=10):clock.move_to(order.not_before+timedelta(milliseconds=10))
    with native_accounts_for(order):
        result=await durable(settings,spec=facts['spec'],facts=facts,request=order,method=order.side,via_shadow=True,
        preserve_order_clock=True,quoted_output=quoted,movements=movements,
        event_amounts=(trade.base_amount,trade.lp_fee,trade.creator_fee,30,10),
        fee_market_cap=reserves.effective_quote*10**15//reserves.base,mint_supply=10**15,
        pool_base_reserve=base,pool_quote_reserve=quote,wallet_base_units=0 if order.side=='buy' else order.amount,
        wallet_quote_units=10**11,wallet_native_lamports=10**11,network_fee_lamports=44000)
    return result[0],result[4]


def native_accounts_for(order):
    """Extend the existing synthetic account bank with another canonical mint.

    Only public fixture bytes are cloned. Real pool/address/owner/effect checks
    still validate every remapped bank and raw instruction independently.
    """
    import base64
    from contextlib import contextmanager
    from copy import deepcopy
    import pytest
    import test_account_evidence as fixtures
    from peritus.data.execution import ExecutionDecoder
    from peritus.data.solana import PUMP,TOKEN
    from peritus.execution.instructions import associated,pda
    native=fixtures.native_accounts()
    template=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())['markets'][0]
    original=ExecutionDecoder().account(native[template['pool']],ExecutionDecoder().amm,'Pool',11)
    mapping={template['mint']:order.mint,template['pool']:order.pool,
        original['creator']:pda(PUMP,b'pool-authority',bytes(Pubkey.from_string(order.mint))),
        original['pool_base_token_account']:associated(order.pool,order.mint,native[template['mint']]['owner']),
        original['pool_quote_token_account']:associated(order.pool,original['quote_mint'],TOKEN)}
    values=deepcopy(native)
    for key,value in native.items():
        clone=deepcopy(value)
        if clone is not None:
            raw=base64.b64decode(clone['data'][0])
            for old,new in mapping.items():raw=raw.replace(bytes(Pubkey.from_string(old)),bytes(Pubkey.from_string(new)))
            clone['data'][0]=base64.b64encode(raw).decode()
        values[mapping.get(key,key)]=clone
    @contextmanager
    def patched():
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(fixtures,'native_accounts',lambda:deepcopy(values))
            yield
    return patched()


async def positive_period(pool,settings,clock,facts,finalist,monkeypatch):
    """Full future clock, original decisions/quotes/ledger; no gate overrides."""
    from peritus.execution import shadow_forward as forward,shadow_operations as ops,shadow,shadow_runtime as runtime
    from peritus.execution import entry_limits,acceptance
    from peritus.execution.shadow_acceptance import quote_assessment
    from peritus.execution.jupiter import BuildOrder
    from peritus.operations.records import status
    from test_whole_execution import full_fixture
    clock.refresh()
    wallet=(await full_fixture('buy',source_hash=facts['source_hash'],config_hash=facts['spec'].digest))['order'].wallet
    settings=settings.model_copy(update={'trading_wallet_address':wallet})
    book=await forward.arm(pool,settings,finalist['id']);identity=uuid.UUID(book['id'])
    assert book['authorized_capital_lamports']=='0'
    monkeypatch.setattr(forward,'feature_history',fixture_feature_history)
    def native_input(root,record,decoder):
        path=root/record['raw']['relative_path'];assert checksum(path)==record['raw']['sha256']
        return json.loads(path.read_text()),None,None
    monkeypatch.setattr(entry_limits,'extract_round',native_input)
    when=finalist['begins_at'].astimezone(timezone.utc)
    begin=when;end=finalist['ends_at'].astimezone(timezone.utc)
    while when<end:
        clock.move_to(when+timedelta(seconds=3))
        await native_fixture(pool,settings,begin,end)
        await status(pool,'snapshot_collector','observing','Labelled synthetic capture')
        await status(pool,'collection_monitor','healthy','Labelled synthetic supervision')
        decision=await forward.decide(pool,settings,identity,when)
        async with pool.connection() as conn:_,current=await ops.recover(conn,identity)
        # Only these predeclared fixture opportunities trade; the full decision
        # schedule still records every prospective five-minute observation.
        minute=when.hour*60+when.minute
        if 35<=minute<=315 and (minute-35)%40==0:
            assert not current['state']['positions'] and not current['state']['entries']
            assert decision['evidence']['decision']['status']=='formed'
            allocations=current['state']['target']['allocations']
            offset=((minute-35)//40)%len(allocations)
            ordered=allocations[offset:]+allocations[:offset]
            eligible=[item for item in ordered if item['mint'] not in current['state']['cooldowns']
                or datetime.fromisoformat(current['state']['cooldowns'][item['mint']])<=clock.now()]
            assert eligible
            for allocation in eligible[:1]:
                at=clock.now();preliminary=shadow.reserve_command(book,current['state'],allocation['mint'],1,now=at)
                async with pool.connection() as conn:minimum=await runtime.entry_limit(conn,settings,book,preliminary,at)
                reserved=await ops.reserve(pool,settings,identity,decision['id'],allocation['mint'],minimum)
                order=BuildOrder.model_validate_json(json.dumps(reserved['reservation']['quote_order']))
                settings,technical=await technical_fixture_quote(settings,clock,facts,order)
                async with pool.connection() as conn:
                    q=await ops.quote_observation(conn,order.operation_id)
                    assert await acceptance.current(conn,uuid.UUID(technical['final_id']),now=clock.now())
                    assert (await quote_assessment(conn,q.model_dump(mode='json'),clock.now(),facts['spec']))['state']=='verified_quote_execution'
                    assert q.minimum_output>=await runtime.entry_limit(conn,settings,book,{'reservation':reserved['reservation']},clock.now())
                current=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'shadow_buy',
                    'reservation_id':reserved['reservation']['id'],'quote':q.model_dump(mode='json')})
        for position in list(current['state']['positions']):
            if datetime.fromisoformat(position['exit_due_at'])>clock.now():continue
            sale=await ops.admit_position_quote(pool,settings,identity,uuid.UUID(position['id']),uuid.uuid4(),1)
            settings,technical=await technical_fixture_quote(settings,clock,facts,sale)
            async with pool.connection() as conn:
                q=await ops.quote_observation(conn,sale.operation_id)
                assert (await quote_assessment(conn,q.model_dump(mode='json'),clock.now(),facts['spec']))['state']=='verified_quote_execution'
            current=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'shadow_sell',
                'position_id':position['id'],'quote':q.model_dump(mode='json'),'rent_refund_lamports':'0'})
        when+=timedelta(minutes=facts['spec'].decision_minutes)
    clock.move_to(end+timedelta(minutes=3))
    await native_fixture(pool,settings,finalist['begins_at'].astimezone(timezone.utc),end)
    async with pool.connection() as conn:report=await forward.coverage(conn,settings,identity)
    assert report['coverage_complete'] and report['numeric_gate']['numeric_pass'],report['numeric_gate']
    assert report['summary']['trade_statistics']['n']==24 and report['summary']['trade_statistics']['mints']>=10
    assert report['recorded_decisions']==864 and not report['summary']['positions']
    return settings,book,report


async def archive_native_fixture(pool,settings):
    """Actual checksum/readback path against an explicitly local object stub."""
    import asyncio
    import pytest
    from peritus.operations import cos
    from test_job_archive import Store
    storage=Store()
    async with pool.connection() as conn:
        pending=await (await conn.execute("""SELECT id,relative_path,sha256 FROM artifact
            WHERE kind='labeled native-input fixture' AND (verified_remote_at IS NULL OR remote_key IS DISTINCT FROM 'peritus/'||relative_path)
            ORDER BY first_received""")).fetchall()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cos,'client',lambda _:storage)
        for row in pending:
            path=settings.data_dir/row['relative_path'];key='peritus/'+row['relative_path']
            await asyncio.to_thread(cos.put_file_verified,settings,key,path,row['sha256'])
            async with pool.connection() as conn:
                await conn.execute('UPDATE artifact SET remote_key=%s,verified_remote_at=clock_timestamp() WHERE id=%s',(key,row['id']))
    return len(pending)
