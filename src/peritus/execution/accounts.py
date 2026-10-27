"""Bound independent account observations to one frozen unsigned build.

One bank supplies all non-program state. Executable metadata is sliced and
recorded separately: it is not a program-code pin or proof of safe inner CPIs.
"""
import asyncio
import base64
from datetime import datetime,timedelta,timezone
import hashlib

from solders.pubkey import Pubkey

from peritus.data.execution import ExecutionDecoder
from peritus.data.solana import AMM,PUMP,SOL,TOKEN,TOKEN_2022,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM,token_account,token_mint
from peritus.data.token_extensions import review_account,review_pool
from peritus.execution.instructions import (JUPITER,SYSTEM,ASSOCIATED,COMPUTE,Limits,analyze,pda,associated)
from peritus.execution.jupiter import BuildOrder,BuildEvidence,public_key,canonical_pool
from peritus.research.files import canonical

ALT='AddressLookupTab1e1111111111111111111111111'
UPGRADEABLE='BPFLoaderUpgradeab1e11111111111111111111111'
LOADERS={UPGRADEABLE,'BPFLoader2111111111111111111111111111111111','NativeLoader1111111111111111111111111111111'}
MAX_ACCOUNT_BYTES=32768
MAX_PACKET_BYTES=2*1024**2
MAX_SLOT_SPAN=8
MAX_AGE_SECONDS=10
GENESIS='5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d'


class AccountError(ValueError):
    pass


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def stamp(value):
    if not isinstance(value,str):raise AccountError('invalid_account_clock')
    try:result=datetime.fromisoformat(value)
    except ValueError:raise AccountError('invalid_account_clock') from None
    if result.tzinfo is None or result.utcoffset()!=timedelta(0):raise AccountError('non_utc_account_clock')
    return result


def integer(value,minimum=0,maximum=2**64-1):
    if type(value) is not int or not minimum<=value<=maximum:raise AccountError('invalid_account_integer')
    return value


def normalized(value,*,sliced=False):
    if value is None:return None
    try:
        if not isinstance(value,dict) or type(value['executable']) is not bool:raise AccountError('invalid_account_envelope')
        owner=public_key(value['owner']);lamports=integer(value['lamports'])
        if not isinstance(value['data'],list) or len(value['data'])!=2 or value['data'][1]!='base64':raise AccountError('invalid_account_encoding')
        encoded=value['data'][0]
        if not isinstance(encoded,str) or len(encoded)>((MAX_ACCOUNT_BYTES+2)//3)*4:raise AccountError('account_data_bound')
        data=base64.b64decode(encoded,validate=True)
        if base64.b64encode(data).decode()!=encoded or len(data)>MAX_ACCOUNT_BYTES:raise AccountError('invalid_account_encoding')
        space=integer(value['space'])
        if (not sliced and space!=len(data)) or (sliced and len(data)!=min(space,36)):raise AccountError('account_space_mismatch')
        return {'owner':owner,'executable':value['executable'],'lamports':lamports,'space':space,'data':[encoded,'base64']}
    except (KeyError,TypeError,ValueError) as exc:
        if isinstance(exc,AccountError):raise
        raise AccountError('invalid_account_envelope') from None


def data(value):return base64.b64decode(value['data'][0],validate=True)


def parse_response(response,keys,*,sliced=False):
    try:
        slot=integer(response['context']['slot'],1)
        if not isinstance(response['value'],list) or len(response['value'])!=len(keys):raise AccountError('account_response_arity')
        return {'keys':keys,'slot':slot,'values':[normalized(value,sliced=sliced) for value in response['value']]}
    except (KeyError,TypeError):raise AccountError('invalid_account_response') from None


def programs(evidence):
    # Ask for executable metadata of every instruction program and every known
    # allowed CPI program. Foreign program IDs remain visible for later refusal.
    return sorted({ix.programId for ix in evidence.build.instructions()}|{AMM,FEE_PROGRAM,TOKEN,TOKEN_2022,JUPITER,SYSTEM,ASSOCIATED,COMPUTE})


def state_keys(order,evidence,pool):
    keys={order.wallet,order.pool,order.mint,SOL,GLOBAL_CONFIG,FEE_CONFIG,
        pool['pool_base_token_account'],pool['pool_quote_token_account']}
    keys|={a.pubkey for ix in evidence.build.instructions() for a in ix.accounts}
    keys|=set(evidence.build.addressesByLookupTableAddress)
    if order.sender_tip_lamports:
        from peritus.execution.sender_contract import RECIPIENT
        keys.add(RECIPIENT)
    keys-=set(programs(evidence))
    # Single bank instead of pretending separately fetched balances are atomic.
    if len(keys)>100:raise AccountError('single_bank_account_bound')
    return sorted(keys)


def pool_layout(value,decoder,order):
    if value is None:raise AccountError('missing_pool')
    pool=decoder.account(value,decoder.amm,'Pool',11)
    authority=pda(PUMP,b'pool-authority',bytes(Pubkey.from_string(order.mint)))
    if (order.pool!=canonical_pool(order.mint) or pool['index']!=0 or pool['creator']!=authority
        or pool['base_mint']!=order.mint or pool['quote_mint']!=SOL):raise AccountError('pool_identity_mismatch')
    return pool


async def gather(order,evidence,rpc,config=None):
    """Five allowance-counted reads, one bounded attempt, no retry or send."""
    order=BuildOrder.model_validate(order.model_dump());evidence=BuildEvidence.model_validate_json(evidence.model_dump_json())
    if evidence.order_hash!=order.digest:raise AccountError('account_build_binding')
    started=datetime.now(timezone.utc)
    if not evidence.received_at<=started<order.expires_at:raise AccountError('account_probe_outside_window')
    decoder=ExecutionDecoder(config)
    async with asyncio.timeout(min(MAX_AGE_SECONDS,(order.expires_at-started).total_seconds())):
        genesis=await rpc.call('getGenesisHash',[])
        if genesis!=GENESIS:raise AccountError('wrong_probe_network')
        anchor=integer(await rpc.call('getSlot',[{'commitment':'confirmed'}]),1)
        discovered=parse_response(await rpc.call('getMultipleAccounts',[[order.pool],
            {'encoding':'base64','commitment':'confirmed','minContextSlot':anchor}]),[order.pool])
        pool=pool_layout(discovered['values'][0],decoder,order)
        keys=state_keys(order,evidence,pool)
        state=parse_response(await rpc.call('getMultipleAccounts',[keys,
            {'encoding':'base64','commitment':'confirmed','minContextSlot':max(anchor,discovered['slot'])}]),keys)
        program_keys=programs(evidence)
        metadata=parse_response(await rpc.call('getMultipleAccounts',[program_keys,{'encoding':'base64','commitment':'confirmed',
            'minContextSlot':state['slot'],'dataSlice':{'offset':0,'length':36}}]),program_keys,sliced=True)
    packet={'version':'independent_accounts_v1','order_hash':order.digest,'build_hash':evidence.digest,
        'started_at':started.isoformat(),'received_at':datetime.now(timezone.utc).isoformat(),'anchor_slot':anchor,'genesis_hash':genesis,
        'discovery':discovered,'state':state,'programs':metadata}
    if len(canonical(packet))>MAX_PACKET_BYTES:raise AccountError('account_packet_bound')
    check_packet(order,evidence,packet)
    return packet


def check_packet(order,evidence,packet,*,now=None):
    now=now or datetime.now(timezone.utc)
    if (packet.get('version')!='independent_accounts_v1' or packet.get('order_hash')!=order.digest
        or packet.get('build_hash')!=evidence.digest or packet.get('genesis_hash')!=GENESIS
        or len(canonical(packet))>MAX_PACKET_BYTES):raise AccountError('account_packet_binding')
    start,end=stamp(packet['started_at']),stamp(packet['received_at'])
    if not evidence.received_at<=start<=end<=now<order.expires_at or (now-start).total_seconds()>MAX_AGE_SECONDS:
        raise AccountError('stale_or_future_account_packet')
    anchor=integer(packet['anchor_slot'],1);slots=[anchor]
    for label in ('discovery','state','programs'):
        batch=packet[label];keys=batch['keys'];slot=integer(batch['slot'],1)
        if (not isinstance(keys,list) or len(keys)>100 or len(set(keys))!=len(keys)
            or len(batch['values'])!=len(keys) or slot<slots[-1]):raise AccountError('account_batch_identity')
        for key,value in zip(keys,batch['values'],strict=True):
            public_key(key)
            if normalized(value,sliced=label=='programs')!=value:raise AccountError('noncanonical_account_evidence')
        slots.append(slot)
    if max(slots)-anchor>MAX_SLOT_SPAN:raise AccountError('account_slot_span')
    if packet['discovery']['keys']!=[order.pool] or packet['programs']['keys']!=programs(evidence):raise AccountError('account_query_identity')


def lookup(value,advertised,bank_slot):
    """Require full table equality and active mature addresses, no cache trust."""
    if value is None or value['owner']!=ALT or value['executable']:raise AccountError('lookup_owner')
    raw=data(value)
    if len(raw)<56 or (len(raw)-56)%32 or len(raw)>56+256*32:raise AccountError('lookup_layout')
    if int.from_bytes(raw[:4],'little')!=1:raise AccountError('lookup_state')
    deactivation=int.from_bytes(raw[4:12],'little');extended=int.from_bytes(raw[12:20],'little');start=raw[20]
    option=raw[21]
    if option not in (0,1) or deactivation!=2**64-1:raise AccountError('lookup_inactive')
    if (option and any(raw[54:56])) or (not option and any(raw[22:56])):raise AccountError('lookup_metadata_tail')
    addresses=[str(Pubkey.from_bytes(raw[i:i+32])) for i in range(56,len(raw),32)]
    if extended>=bank_slot or start>len(addresses) or addresses!=advertised:raise AccountError('lookup_contents_or_warmup')
    return {'addresses':addresses,'last_extended_slot':extended,'authority':str(Pubkey.from_bytes(raw[22:54])) if option else None}


def wallet_token(value,mint,owner,program,*,native=False):
    if value is None:return {'present':False,'amount':None}
    if value['owner']!=program or value['executable']:raise AccountError('wallet_token_program')
    review=review_account(value,'vault')
    if not review['supported']:raise AccountError('unsupported_wallet_token_controls')
    result=token_account(value,mint,owner);raw=data(value)
    native_option=int.from_bytes(raw[109:113],'little')
    if native_option not in (0,1) or bool(native_option)!=native:raise AccountError('wallet_native_option')
    if native and (len(raw)!=165 or value['lamports']!=int.from_bytes(raw[113:121],'little')+int(result['amount'])):
        raise AccountError('wallet_native_balance')
    return {'present':True,'amount':result['amount'],'lamports':str(value['lamports']),
        'rent_reserve':str(int.from_bytes(raw[113:121],'little')) if native else None}


def verify(order,evidence,packet,limits,config=None,*,now=None):
    """Review core state and lookups, preserving unfinished program/CPI gates."""
    check_packet(order,evidence,packet,now=now)
    decoder=ExecutionDecoder(config)
    discovery=pool_layout(packet['discovery']['values'][0],decoder,order)
    if packet['state']['keys']!=state_keys(order,evidence,discovery):raise AccountError('account_state_query_identity')
    accounts=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True));slot=packet['state']['slot']
    pool=pool_layout(accounts[order.pool],decoder,order)
    for key in ('pool_base_token_account','pool_quote_token_account'):
        if pool[key]!=discovery[key]:raise AccountError('pool_vault_changed_during_probe')
    base_vault,quote_vault=pool['pool_base_token_account'],pool['pool_quote_token_account']
    controls=review_pool(accounts,order.mint,base_vault,quote_vault)
    if not controls['supported']:raise AccountError('unsupported_pool_controls')
    base_program=accounts[order.mint]['owner']
    base=token_account(accounts[base_vault],order.mint,order.pool)
    quote=token_account(accounts[quote_vault],SOL,order.pool)
    if base['token_program']!=base_program or quote['token_program']!=TOKEN:raise AccountError('vault_token_program')
    if int.from_bytes(data(accounts[base_vault])[109:113],'little')!=0 or int.from_bytes(data(accounts[quote_vault])[109:113],'little')!=1:
        raise AccountError('vault_native_option')
    mint=token_mint(accounts[order.mint]);sol=token_mint(accounts[SOL])
    if sol['token_program']!=TOKEN or sol['decimals']!=9:raise AccountError('wrong_native_mint')
    program=decoder.program_state({'context':{'slot':slot},'value':[accounts[GLOBAL_CONFIG],accounts[FEE_CONFIG]]})
    state={'valid':True,'pool':order.pool,'quote_mint':SOL,'slot':slot,'base_reserve':base['amount'],
        'quote_reserve':quote['amount'],'metadata':{'mint_controls':mint}}
    economics=decoder.pool_state(state,accounts,program,True)
    if economics['state']!='supported' or not economics['buy_enabled' if order.side=='buy' else 'sell_enabled']:
        raise AccountError('unsupported_pool_execution_state')
    if int(base['amount'])<=0 or int(economics['real_quote_reserve'])<=0:raise AccountError('empty_physical_liquidity')
    outer=analyze(order,evidence,limits,base_program)
    if order.sender_tip_lamports:
        from peritus.execution.sender_contract import RECIPIENT
        recipient=accounts.get(RECIPIENT)
        if (recipient is None or recipient['owner']!=SYSTEM or recipient['executable'] or data(recipient)
            or RECIPIENT in {a.pubkey for ix in evidence.build.instructions() for a in ix.accounts}):
            raise AccountError('sender_tip_account_identity_or_alias')
    wallet=accounts[order.wallet]
    if wallet is None or wallet['owner']!=SYSTEM or wallet['executable'] or data(wallet):raise AccountError('wallet_system_identity')
    user_base=associated(order.wallet,order.mint,base_program)
    # Derived user accounts must be independently included, even if a malformed
    # build omitted its actual source/destination account.
    if user_base not in accounts or outer['wsol_account'] not in accounts:raise AccountError('missing_wallet_token_evidence')
    user=wallet_token(accounts[user_base],order.mint,order.wallet,base_program)
    wrapped=wallet_token(accounts[outer['wsol_account']],SOL,order.wallet,TOKEN,native=True)
    if order.side=='sell' and (not user['present'] or int(user['amount'])<order.amount):raise AccountError('insufficient_observed_token_balance')
    if outer['seeded_wsol'] and wrapped['present']:raise AccountError('seeded_account_already_exists')
    planned=set(outer['associated_accounts'])
    if not user['present'] and order.side=='buy' and user_base not in planned:raise AccountError('missing_output_account_setup')
    if not wrapped['present'] and not outer['seeded_wsol'] and outer['wsol_account'] not in planned:raise AccountError('missing_native_account_setup')
    if wallet['lamports']<int(outer['explicit_setup_lamports'])+int(outer['maximum_priority_fee_lamports'])+order.sender_tip_lamports:
        raise AccountError('insufficient_observed_setup_balance')
    lookups={key:lookup(accounts[key],addresses,slot) for key,addresses in evidence.build.addressesByLookupTableAddress.items()}
    executable={}
    for key,value in zip(packet['programs']['keys'],packet['programs']['values'],strict=True):
        if value is None or not value['executable'] or value['owner'] not in LOADERS:raise AccountError('program_not_executable')
        raw=data(value);programdata=None
        if value['owner']==UPGRADEABLE:
            if value['space']!=36 or len(raw)!=36 or int.from_bytes(raw[:4],'little')!=2:raise AccountError('invalid_upgradeable_program')
            programdata=str(Pubkey.from_bytes(raw[4:]))
            if programdata!=pda(UPGRADEABLE,bytes(Pubkey.from_string(key))):raise AccountError('programdata_pda_mismatch')
        executable[key]={'owner':value['owner'],'space':value['space'],'metadata_hash':digest(value),
            'programdata_address':programdata,'binary_verified':False}
    return {'version':'core_account_review_v1','order_hash':order.digest,'build_hash':evidence.digest,'packet_hash':digest(packet),
        'decoder_hash':decoder.version,'review_hash':digest(outer),'observed_at':packet['received_at'],'bank_slot':slot,
        'valid_until':min(order.expires_at,stamp(packet['started_at'])+timedelta(seconds=MAX_AGE_SECONDS)).isoformat(),
        'account_hashes':{key:digest(value) for key,value in accounts.items()},
        'base_token_program':base_program,'base_reserve':base['amount'],'quote_reserve':quote['amount'],
        'pool_economics':economics,'wallet_lamports':str(wallet['lamports']),'wallet_base':user,'wallet_wsol':wrapped,
        'lookups':lookups,'program_metadata':executable,'outer_analysis':outer,'core_state_verified':True,
        'program_binaries_verified':False,'cpi_accounts_verified':False,'simulation_verified':False,
        'instructions_validated':False,'fill_authorized':False,'signing_authorized':False}
