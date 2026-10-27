import asyncio
import base64
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import struct

import httpx
from pydantic import SecretStr
import pytest
from solders.pubkey import Pubkey
from solders.address_lookup_table_account import AddressLookupTable

from peritus.data.execution import ExecutionDecoder
from peritus.data.rpc import ReadOnlyRPC,RPCError,RPCBudgetExceeded
from peritus.data.solana import AMM,SOL,TOKEN,TOKEN_2022,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM
from peritus.db import make_pool
from peritus.execution import accounts
from peritus.execution.accounts import AccountError,gather,verify,lookup,normalized,digest
from peritus.execution.instructions import SYSTEM,JUPITER,associated,pda
from test_execution import global_account,fee_account
from test_instruction_analysis import bundle,evidence,LIMITS
from test_jupiter_build import Chunks


def envelope(raw,owner=TOKEN,*,lamports=10_000_000,executable=False):
    return {'owner':owner,'lamports':lamports,'executable':executable,'space':len(raw),
        'data':[base64.b64encode(raw).decode(),'base64']}


def wallet_token(mint,wallet,amount,*,native=False,program=TOKEN):
    raw=bytearray(165);raw[:32]=bytes(Pubkey.from_string(mint));raw[32:64]=bytes(Pubkey.from_string(wallet))
    raw[64:72]=amount.to_bytes(8,'little');raw[108]=1
    if native:raw[109:113]=(1).to_bytes(4,'little');raw[113:121]=(2039280).to_bytes(8,'little')
    return envelope(bytes(raw),program,lamports=2039280+amount if native else 2039280)


def native_accounts():
    fixture=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    batch=fixture['batches'][0]
    return dict(zip(batch['keys'],batch['response']['value'],strict=True))


def fixture_state(request,body,*,seeded=False):
    records=native_accounts();decoder=ExecutionDecoder()
    pool=decoder.account(records[request.pool],decoder.amm,'Pool',11)
    records[GLOBAL_CONFIG]=global_account();records[FEE_CONFIG]=fee_account()
    for key in (GLOBAL_CONFIG,FEE_CONFIG):
        raw=base64.b64decode(records[key]['data'][0]);records[key].update(lamports=10_000_000,space=len(raw))
    sol_raw=bytearray(82);sol_raw[36:44]=(10**12).to_bytes(8,'little');sol_raw[44:46]=bytes([9,1])
    records[SOL]=envelope(sol_raw)
    records[request.wallet]=envelope(b'',SYSTEM,lamports=10**10)
    if request.sender_tip_lamports:
        from peritus.execution.sender_contract import RECIPIENT
        records[RECIPIENT]=envelope(b'',SYSTEM,lamports=1000000)
    base_program=records[request.mint]['owner']
    # Native fixture base mint is Token-2022; bundle prefixes must match it.
    base=associated(request.wallet,request.mint,base_program)
    records[base]=wallet_token(request.mint,request.wallet,10**12,program=base_program)
    wsol=associated(request.wallet,SOL,TOKEN)
    if seeded:wsol=str(Pubkey.create_with_seed(Pubkey.from_string(request.wallet),'operation',Pubkey.from_string(TOKEN)))
    records[wsol]=None if seeded else wallet_token(SOL,request.wallet,10**10,native=True)
    return records,pool


def setup(side='buy',*,seeded=False,with_lookup=False):
    native=native_accounts()
    request,body=bundle(side,base_program=native[json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())['markets'][0]['mint']]['owner'],seeded=seeded)
    records,pool=fixture_state(request,body,seeded=seeded)
    if with_lookup:
        table=str(Pubkey.new_unique());advertised=[request.pool,request.mint,GLOBAL_CONFIG]
        raw=struct.pack('<IQQBB',1,2**64-1,900,0,0)+bytes(34)
        raw+=b''.join(bytes(Pubkey.from_string(key)) for key in advertised)
        assert len(raw)==56+96
        records[table]=envelope(raw,accounts.ALT)
        body['addressesByLookupTableAddress']={table:advertised}
    build=evidence(request,body)
    return request,build,records,pool


class FakeRPC:
    def __init__(self,records,*,slot=1000):self.records,self.slot,self.calls=records,slot,[]
    async def call(self,method,params):
        self.calls.append((method,params))
        return self.response(method,params)
    def response(self,method,params):
        if method=='getGenesisHash':return accounts.GENESIS
        if method=='getSlot':return self.slot
        keys,options=params
        values=[]
        for key in keys:
            if options.get('dataSlice'):
                # Native executable metadata is explicitly sliced, never binary
                # identity proof. Upgradeable programs use a real PDA layout.
                programdata=pda(accounts.UPGRADEABLE,bytes(Pubkey.from_string(key)))
                value=envelope((2).to_bytes(4,'little')+bytes(Pubkey.from_string(programdata)),accounts.UPGRADEABLE,executable=True)
            else:value=copy.deepcopy(self.records.get(key))
            values.append(value)
        return {'context':{'slot':self.slot},'value':values}


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('seeded',[False,True])
async def test_actual_native_pool_fee_controls_and_independent_wallet_state_bind_single_bank(side,seeded):
    request,build,records,pool=setup(side,seeded=seeded,with_lookup=True);rpc=FakeRPC(records)
    packet=await gather(request,build,rpc)
    result=verify(request,build,packet,LIMITS)
    assert result['core_state_verified'] and result['base_reserve']==str(int.from_bytes(accounts.data(records[pool['pool_base_token_account']])[64:72],'little'))
    assert result['base_token_program']==records[request.mint]['owner']
    assert result['wallet_base']['amount']=='1000000000000'
    assert result['outer_analysis']['base_token_program_assumption']==result['base_token_program']
    assert result['bank_slot']==1000 and result['packet_hash']==digest(packet)
    assert len(rpc.calls)==5 and rpc.calls[0][0]=='getGenesisHash'
    assert rpc.calls[3][1][1]['minContextSlot']==1000
    assert len(rpc.calls[3][1][0])<=100
    assert rpc.calls[-1][1][1]['dataSlice']=={'offset':0,'length':36}
    assert all(result[key] is False for key in ('program_binaries_verified','cpi_accounts_verified','simulation_verified',
        'instructions_validated','fill_authorized','signing_authorized'))


def alter(packet,key,mutator,*,label='state'):
    offset=packet[label]['keys'].index(key)
    packet[label]['values'][offset]=mutator(copy.deepcopy(packet[label]['values'][offset]))


def change_bytes(value,offset,replacement):
    raw=bytearray(accounts.data(value));raw[offset:offset+len(replacement)]=replacement
    value['data'][0]=base64.b64encode(raw).decode();value['space']=len(raw)
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['pool_owner','vault_owner','vault_mint','vault_authority','base_frozen','mint_authority',
    'wallet_owner','wallet_unknown','base_delegate','wsol_native','wsol_unsynced','token_balance','fee_disabled','fee_owner',
    'program_nonexecutable','programdata_pda'])
async def test_foreign_or_unsupported_pool_wallet_fee_and_program_state_refuses_core_review(fault):
    request,build,records,pool=setup('sell' if fault=='token_balance' else 'buy')
    packet=await gather(request,build,FakeRPC(records));base=associated(request.wallet,request.mint,records[request.mint]['owner'])
    if fault=='pool_owner':alter(packet,request.pool,lambda v:v|{'owner':TOKEN})
    if fault=='vault_owner':alter(packet,pool['pool_quote_token_account'],lambda v:v|{'owner':TOKEN_2022})
    if fault=='vault_mint':alter(packet,pool['pool_base_token_account'],lambda v:change_bytes(v,0,bytes(Pubkey.from_string(SOL))))
    if fault=='vault_authority':alter(packet,pool['pool_base_token_account'],lambda v:change_bytes(v,32,bytes(32)))
    if fault=='base_frozen':alter(packet,base,lambda v:change_bytes(v,108,b'\x02'))
    if fault=='mint_authority':alter(packet,request.mint,lambda v:change_bytes(v,0,b'\x01\x00\x00\x00'))
    if fault=='wallet_owner':alter(packet,request.wallet,lambda v:v|{'owner':TOKEN})
    if fault=='wallet_unknown':alter(packet,request.wallet,lambda _:None)
    if fault=='base_delegate':alter(packet,base,lambda v:change_bytes(v,72,b'\x01\x00\x00\x00'))
    if fault=='wsol_native':alter(packet,associated(request.wallet,SOL,TOKEN),lambda v:change_bytes(v,109,bytes(4)))
    if fault=='wsol_unsynced':alter(packet,associated(request.wallet,SOL,TOKEN),lambda v:v|{'lamports':v['lamports']+1})
    if fault=='token_balance':alter(packet,base,lambda v:change_bytes(v,64,bytes(8)))
    if fault=='fee_disabled':alter(packet,GLOBAL_CONFIG,lambda v:change_bytes(v,8+32+16,b'\x08'))
    if fault=='fee_owner':alter(packet,FEE_CONFIG,lambda v:v|{'owner':TOKEN})
    if fault=='program_nonexecutable':alter(packet,JUPITER,lambda v:v|{'executable':False},label='programs')
    if fault=='programdata_pda':alter(packet,JUPITER,lambda v:change_bytes(v,4,bytes(32)),label='programs')
    with pytest.raises(ValueError):verify(request,build,packet,LIMITS)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['order','build','future','stale','expired','slot_backwards','slot_skew','duplicate','missing','extra_data','wrong_discovery'])
async def test_packet_identity_freshness_bank_and_shape_fail_closed(fault):
    request,build,records,pool=setup();packet=await gather(request,build,FakeRPC(records));now=datetime.now(timezone.utc)
    if fault=='order':packet['order_hash']='0'*64
    if fault=='build':packet['build_hash']='0'*64
    if fault=='future':packet['received_at']=(now+timedelta(seconds=1)).isoformat()
    if fault=='stale':now+=timedelta(seconds=11)
    if fault=='expired':now=request.expires_at
    if fault=='slot_backwards':packet['state']['slot']=999
    if fault=='slot_skew':packet['programs']['slot']=1010
    if fault=='duplicate':packet['state']['keys'][1]=packet['state']['keys'][0]
    if fault=='missing':packet['state']['values'].pop()
    if fault=='extra_data':packet['state']['values'][0]={'arbitrary':'server text'}
    if fault=='wrong_discovery':packet['discovery']['keys']=[SOL]
    with pytest.raises(ValueError):verify(request,build,packet,LIMITS,now=now)


def test_lookup_bytes_crosscheck_solders_and_reject_deactivation_unwarmed_addresses_or_provider_mapping():
    authority=Pubkey.new_unique();addresses=[str(Pubkey.new_unique()) for _ in range(3)]
    raw=struct.pack('<IQQBB',1,2**64-1,900,0,1)+bytes(authority)+bytes(2)
    raw+=b''.join(bytes(Pubkey.from_string(key)) for key in addresses)
    decoded=AddressLookupTable.deserialize(raw)
    assert [str(key) for key in decoded.addresses]==addresses and decoded.meta.last_extended_slot==900
    assert lookup(envelope(raw,accounts.ALT),addresses,1000)['authority']==str(authority)
    for replacement in (raw[:4]+bytes(8)+raw[12:],raw[:12]+(1000).to_bytes(8,'little')+raw[20:],raw+b'x'):
        with pytest.raises(AccountError):lookup(envelope(replacement,accounts.ALT),addresses,1000)
    with pytest.raises(AccountError):lookup(envelope(raw,accounts.ALT),addresses[::-1],1000)
    with pytest.raises(AccountError):lookup(envelope(raw,TOKEN),addresses,1000)


def test_account_envelope_limits_types_encoding_space_and_arbitrary_metadata_projection():
    good=envelope(b'fixture',TOKEN)
    assert normalized(good|{'untrusted_text':'must disappear'})==good
    for changes in ({'lamports':True},{'executable':0},{'owner':'invalid'},{'space':8},{'data':['!!!','base64']},
        {'data':['eA==','base64+zstd']},{'data':[base64.b64encode(bytes(32769)).decode(),'base64']}):
        with pytest.raises(AccountError):normalized(good|changes)


@pytest.mark.asyncio
async def test_rpc_execution_subcap_preserves_native_requests_and_commits_before_bounded_transport(settings):
    policy=copy.deepcopy(settings.policy);policy['capture']['execution_daily_limit']=1;policy['capture']['rpc_interval_seconds']=0
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture')})
    calls=[]
    def respond(request):
        calls.append(request);return httpx.Response(200,json={'result':1000})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        rpc=ReadOnlyRPC(settings,pool,client,category='execution',maximum_response_bytes=2048)
        assert await rpc.call('getSlot',[])==1000
        with pytest.raises(RPCBudgetExceeded,match='Execution observation'):await rpc.call('getSlot',[])
        assert await ReadOnlyRPC(settings,pool,client,category='market').call('getSlot',[])==1000
        async with pool.connection() as conn:
            row=await (await conn.execute("SELECT details FROM provider_cursor WHERE source LIKE 'helius_rpc_%'")).fetchone()
            assert row['details']=={'calls':2,'background_calls':1,'execution_calls':1}
    assert len(calls)==2


@pytest.mark.parametrize('headers,body',[
    ({},b'x'*2049),({'Content-Length':'999999'},b'{}'),({'Content-Length':'1'},b'{}'),
    ({},b'{"result":1,"result":2}'),({},b'{"result":NaN}'),({},b'{"error":{"message":"fixture-secret"}}'),
    ({'Content-Encoding':'gzip'},b'compressed')])
@pytest.mark.asyncio
async def test_rpc_untrusted_stream_limits_close_before_parse_and_failures_remain_counted(settings,headers,body):
    policy=copy.deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-secret')})
    stream=Chunks([body])
    def respond(_):return httpx.Response(200,headers=headers,stream=stream)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        rpc=ReadOnlyRPC(settings,pool,client,category='execution',maximum_response_bytes=2048)
        with pytest.raises(RPCError) as exc:await rpc.call('getSlot',[])
        assert 'fixture-secret' not in str(exc.value)
        async with pool.connection() as conn:
            assert (await (await conn.execute("SELECT details->>'execution_calls' AS n FROM provider_cursor WHERE source LIKE 'helius_rpc_%'")).fetchone())['n']=='1'
    assert stream.closed


@pytest.mark.asyncio
async def test_wrong_network_stops_before_any_pool_read_and_account_query_bound_is_fixed():
    request,build,records,pool=setup()
    class Wrong:
        def __init__(self):self.calls=[]
        async def call(self,method,params):self.calls.append(method);return 'different-genesis'
    wrong=Wrong()
    with pytest.raises(AccountError,match='wrong_probe_network'):await gather(request,build,wrong)
    assert wrong.calls==['getGenesisHash']
    # Independent table addresses count toward the bank request, but the table's
    # cached contents do not trigger hundreds of unrelated account reads.
    changed=copy.deepcopy(build.build.model_dump())
    for key in (str(Pubkey.new_unique()) for _ in range(100)):
        changed['swapInstruction']['accounts'].append({'pubkey':key,'isSigner':False,'isWritable':False})
    # Schema rejects excess metas before gather can request them.
    from peritus.execution.jupiter import Build
    with pytest.raises(ValueError):Build.model_validate(changed)


@pytest.mark.asyncio
async def test_valid_schema_with_too_many_distinct_metas_never_silently_splits_core_bank():
    request,build,records,pool=setup()
    from peritus.execution.jupiter import Instruction,BuildEvidence
    instructions=[]
    for _ in range(8):
        instructions.append(Instruction.model_validate({'programId':SYSTEM,'data':'',
            'accounts':[{'pubkey':str(Pubkey.new_unique()),'isSigner':False,'isWritable':False} for _ in range(20)]}))
    changed=BuildEvidence.model_validate_json(build.model_copy(update={'build':build.build.model_copy(update={'setupInstructions':instructions})}).model_dump_json())
    rpc=FakeRPC(records)
    with pytest.raises(AccountError,match='single_bank_account_bound'):await gather(request,changed,rpc)
    assert [c[0] for c in rpc.calls]==['getGenesisHash','getSlot','getMultipleAccounts']
