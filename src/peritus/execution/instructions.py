"""Strict reviewed instruction decoding and outer-build analysis.

Decoded routes are not proof of their CPI accounts or effects. This module has
no RPC, signing, send or fill method; analysis results retain false authority.
"""
import base64
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from solders.pubkey import Pubkey

from peritus.data.solana import AMM,SOL,TOKEN,TOKEN_2022,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM
from peritus.execution.jupiter import BuildOrder,BuildEvidence,parse_build
from peritus.research.files import canonical

JUPITER='JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4'
SYSTEM='11111111111111111111111111111111'
ASSOCIATED='ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL'
COMPUTE='ComputeBudget111111111111111111111111111111'


class InstructionError(ValueError):
    pass


def pda(program,*seeds):return str(Pubkey.find_program_address(list(seeds),Pubkey.from_string(program))[0])
def associated(owner,mint,program):
    return pda(ASSOCIATED,bytes(Pubkey.from_string(owner)),bytes(Pubkey.from_string(program)),bytes(Pubkey.from_string(mint)))


class Reader:
    def __init__(self,data):
        if not isinstance(data,bytes) or len(data)>16384:raise InstructionError('invalid_instruction_bytes')
        self.data,self.offset=data,0
    def take(self,size):
        if self.offset+size>len(self.data):raise InstructionError('truncated_instruction')
        result=self.data[self.offset:self.offset+size];self.offset+=size
        return result
    def uint(self,size):return int.from_bytes(self.take(size),'little')
    def key(self):return str(Pubkey.from_bytes(self.take(32)))
    def finish(self):
        if self.offset!=len(self.data):raise InstructionError('unexpected_instruction_tail')


@dataclass(frozen=True)
class Route:
    method:str
    authority_id:int|None
    amount:int
    quoted_output:int
    slippage_bps:int
    platform_fee_bps:int
    positive_slippage_bps:int
    swap:str
    weight_bps:int
    input_index:int
    output_index:int


@dataclass(frozen=True)
class Limits:
    maximum_compute_units:int
    maximum_priority_fee_lamports:int
    maximum_setup_lamports:int
    def __post_init__(self):
        if (any(type(v) is not int for v in vars(self).values()) or
            not 0<self.maximum_compute_units<=1400000 or
            not 0<=self.maximum_priority_fee_lamports<=10**8 or not 0<=self.maximum_setup_lamports<=10**8):
            raise InstructionError('invalid_instruction_limits')
    @property
    def digest(self):return hashlib.sha256(canonical(vars(self))).hexdigest()


class Decoder:
    def __init__(self,config=None):
        config=Path(config or Path(__file__).resolve().parents[3]/'config')
        self.router=json.loads((config/'idl/jupiter_router.json').read_text())
        self.pump=json.loads((config/'idl/pump_swap_instructions.json').read_text())
        if self.router['address']!=JUPITER or self.pump['address']!=AMM:raise InstructionError('unreviewed_program_identity')
        self.version=hashlib.sha256(canonical([self.router,self.pump])+Path(__file__).read_bytes()).hexdigest()

    def route(self,data):
        reader=Reader(data);disc=reader.take(8)
        definition=next((x for x in self.router['instructions'] if bytes(x['discriminator'])==disc),None)
        if definition is None:raise InstructionError('unreviewed_route_discriminator')
        name=definition['name'];shared=name.startswith('shared_');v2=name.endswith('_v2')
        authority=reader.uint(1) if shared else None
        if authority is not None and authority>=16:raise InstructionError('unreviewed_router_authority')
        def leg():
            if reader.uint(4)!=1:raise InstructionError('non_single_route')
            index=reader.uint(1)
            variant=next((v for v in self.router['swap_variants'] if v['wire_index']==index),None)
            if variant is None or variant.get('fields'):raise InstructionError('unreviewed_swap_variant')
            weight=reader.uint(2 if v2 else 1)*(1 if v2 else 100)
            source,destination=reader.uint(1),reader.uint(1)
            if (weight,source,destination)!=(10000,0,1):raise InstructionError('split_or_intermediate_route')
            return variant['name'],weight,source,destination
        if not v2:swap,weight,source,destination=leg()
        amount,output,slippage=reader.uint(8),reader.uint(8),reader.uint(2)
        fee=reader.uint(2 if v2 else 1);positive=reader.uint(2) if v2 else 0
        if v2:swap,weight,source,destination=leg()
        reader.finish()
        if not amount or not output or slippage>10000:raise InstructionError('invalid_route_amount')
        return Route(name,authority,amount,output,slippage,fee,positive,swap,weight,source,destination)

    def pump_instruction(self,data):
        reader=Reader(data);disc=reader.take(8)
        definition=next((x for x in self.pump['instructions'] if bytes(x['discriminator'])==disc),None)
        if definition is None:raise InstructionError('unreviewed_pump_discriminator')
        result={'kind':definition['name'],'accounts':definition['accounts']}
        for field in definition['args']:
            if field['type']=='u64':value=reader.uint(8)
            elif field['type']=={'defined':{'name':'OptionBool'}}:
                value=reader.uint(1)
                if value not in (0,1):raise InstructionError('invalid_volume_option')
                value=bool(value)
            else:raise InstructionError('unreviewed_pump_argument')
            result[field['name']]=value
        reader.finish()
        return result


def primitive(program,data):
    """Decode only explicitly reviewed operations; no ignored instruction tail."""
    reader=Reader(data)
    if program==COMPUTE:
        tag=reader.uint(1)
        if tag not in (2,3):raise InstructionError('unreviewed_compute_instruction')
        result={'kind':'compute_limit' if tag==2 else 'compute_price','value':reader.uint(4 if tag==2 else 8)}
    elif program==SYSTEM:
        tag=reader.uint(4)
        if tag==2:result={'kind':'sol_transfer','lamports':reader.uint(8)}
        elif tag==3:
            owner=reader.key();size=reader.uint(8)
            if size>32:raise InstructionError('oversized_account_seed')
            seed=reader.take(size)
            try:seed.decode('utf-8')
            except UnicodeError:raise InstructionError('invalid_account_seed') from None
            result={'kind':'create_with_seed','base':owner,'seed_hex':seed.hex(),'lamports':reader.uint(8),
                'space':reader.uint(8),'owner':reader.key()}
        else:raise InstructionError('unreviewed_system_instruction')
    elif program==ASSOCIATED:
        tag=reader.uint(1) if data else 0
        if tag not in (0,1):raise InstructionError('unreviewed_associated_instruction')
        result={'kind':'create_associated','idempotent':tag==1}
    elif program in (TOKEN,TOKEN_2022):
        tag=reader.uint(1)
        names={1:'initialize_account',3:'token_transfer',9:'close_account',12:'transfer_checked',
            16:'initialize_account2',17:'sync_native',18:'initialize_account3',22:'immutable_owner'}
        if tag not in names:raise InstructionError('unreviewed_token_instruction')
        result={'kind':names[tag]}
        if tag in (3,12):result['amount']=reader.uint(8)
        if tag==12:result['decimals']=reader.uint(1)
        if tag in (16,18):result['owner']=reader.key()
        if tag==22 and program!=TOKEN_2022:raise InstructionError('wrong_immutable_owner_program')
    else:raise InstructionError('unreviewed_instruction_program')
    reader.finish();return result


def account(meta,key,*,signer=False,writable=None):
    if meta.pubkey!=key or meta.isSigner!=signer or (writable is not None and meta.isWritable!=writable):
        raise InstructionError('instruction_account_binding')


def check_route_prefix(order,build,route,base_program,wsol):
    """Bind v2 fixed accounts. Remaining CPI accounts need a separate proof."""
    if route.method not in ('route_v2','shared_accounts_route_v2'):raise InstructionError('legacy_route_accounts_not_reviewed')
    source_mint,dest_mint=(SOL,order.mint) if order.side=='buy' else (order.mint,SOL)
    source_program,dest_program=(TOKEN,base_program) if order.side=='buy' else (base_program,TOKEN)
    source= wsol if order.side=='buy' else associated(order.wallet,order.mint,base_program)
    destination=associated(order.wallet,order.mint,base_program) if order.side=='buy' else wsol
    accounts=build.swapInstruction.accounts
    if route.authority_id is None:
        if len(accounts)<10:raise InstructionError('missing_route_accounts')
        expected=[(order.wallet,True,None),(source,False,True),(destination,False,True),
            (source_mint,False,False),(dest_mint,False,False),(source_program,False,False),(dest_program,False,False)]
        for meta,(key,signer,writable) in zip(accounts,expected):account(meta,key,signer=signer,writable=writable)
        optional=accounts[7]
        if optional.pubkey not in (JUPITER,destination):raise InstructionError('alternate_destination')
        account(optional,optional.pubkey,writable=optional.pubkey!=JUPITER)
        offset=8
    else:
        if len(accounts)<12:raise InstructionError('missing_shared_route_accounts')
        authority=pda(JUPITER,b'authority',bytes([route.authority_id]))
        expected=[(authority,False,False),(order.wallet,True,None),(source,False,True),
            (associated(authority,source_mint,source_program),False,True),
            (associated(authority,dest_mint,dest_program),False,True),(destination,False,True),
            (source_mint,False,False),(dest_mint,False,False),(source_program,False,False),(dest_program,False,False)]
        for meta,(key,signer,writable) in zip(accounts,expected):account(meta,key,signer=signer,writable=writable)
        offset=10
    account(accounts[offset],pda(JUPITER,b'__event_authority'),writable=False)
    account(accounts[offset+1],JUPITER,writable=False)
    remaining=accounts[offset+2:]
    # Presence is necessary, never proof of role order, ownership or CPI safety.
    required={order.pool,AMM,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM,order.mint,SOL}
    if not required<={a.pubkey for a in remaining}:raise InstructionError('missing_pump_route_accounts')
    return {'source':source,'destination':destination,'remaining_accounts':[a.model_dump() for a in remaining]}


def analyze(order,evidence,limits,base_program,decoder=None):
    """Decode/bind the outer bundle; leave CPI/state/effect authority false."""
    order=BuildOrder.model_validate(order.model_dump())
    limits=Limits(**vars(limits))
    evidence=BuildEvidence.model_validate_json(evidence.model_dump_json())
    if evidence.order_hash!=order.digest:raise InstructionError('build_order_mismatch')
    if base_program not in (TOKEN,TOKEN_2022):raise InstructionError('unreviewed_base_token_program')
    build=parse_build(evidence.build.model_dump(mode='json'),order);decoder=decoder or Decoder()
    if build.swapInstruction.programId!=JUPITER:raise InstructionError('unreviewed_router_program')
    route=decoder.route(base64.b64decode(build.swapInstruction.data))
    if (route.amount!=order.amount or route.quoted_output!=int(build.outAmount) or route.slippage_bps!=order.slippage_bps
        or route.platform_fee_bps or route.positive_slippage_bps
        or not route.swap.startswith('PumpSwapBuy' if order.side=='buy' else 'PumpSwapSell')):
        raise InstructionError('route_data_binding')
    # A conservative integer lower bound, not an assertion about undocumented
    # deployed rounding. CPI/simulation must separately prove actual effects.
    output_floor=route.quoted_output*(10000-route.slippage_bps)//10000
    if output_floor<max(order.minimum_output,int(build.otherAmountThreshold)):raise InstructionError('route_output_bound')
    if build.otherInstructions:raise InstructionError('unreviewed_other_instructions')
    setup=[];compute=[];wsol=associated(order.wallet,SOL,TOKEN);seeded=False
    for ix in build.setupInstructions:
        decoded=primitive(ix.programId,base64.b64decode(ix.data));setup.append((ix,decoded))
        if decoded['kind']=='create_with_seed':
            if seeded or decoded['base']!=order.wallet or decoded['owner']!=TOKEN or decoded['space']!=165:
                raise InstructionError('unreviewed_seeded_account')
            wsol=str(Pubkey.create_with_seed(Pubkey.from_string(order.wallet),bytes.fromhex(decoded['seed_hex']).decode('utf-8'),Pubkey.from_string(TOKEN)))
            if len(ix.accounts)!=2:raise InstructionError('seeded_account_arity')
            account(ix.accounts[0],order.wallet,signer=True,writable=True)
            account(ix.accounts[1],wsol,writable=True)
            seeded=True
    route_accounts=check_route_prefix(order,build,route,base_program,wsol)
    transfer=created=0;initialized=False;seed_created=False;created_atas=[]
    for ix,decoded in setup:
        kind=decoded['kind']
        if kind=='sol_transfer':
            if len(ix.accounts)!=2 or order.side!='buy' or (seeded and not seed_created):raise InstructionError('unapproved_sol_transfer')
            account(ix.accounts[0],order.wallet,signer=True,writable=True);account(ix.accounts[1],wsol,writable=True)
            transfer+=decoded['lamports']
        elif kind=='create_with_seed':created+=decoded['lamports'];seed_created=True
        elif kind=='create_associated':
            if len(ix.accounts)!=6:raise InstructionError('associated_account_arity')
            mint=ix.accounts[3].pubkey;program=TOKEN if mint==SOL else base_program
            if mint not in (SOL,order.mint):raise InstructionError('unapproved_associated_mint')
            target=associated(order.wallet,mint,program)
            expected=[(order.wallet,True,True),(target,False,True),(order.wallet,False,None),
                (mint,False,False),(SYSTEM,False,False),(program,False,False)]
            for meta,(key,signer,writable) in zip(ix.accounts,expected):account(meta,key,signer=signer,writable=writable)
            if target in created_atas:raise InstructionError('duplicate_account_setup')
            created_atas.append(target)
        elif kind=='initialize_account3':
            if not seed_created or initialized or ix.programId!=TOKEN or decoded['owner']!=order.wallet or len(ix.accounts)!=2:
                raise InstructionError('unapproved_account_initialization')
            account(ix.accounts[0],wsol,writable=True);account(ix.accounts[1],SOL,writable=False);initialized=True
        elif kind=='sync_native':
            if ix.programId!=TOKEN or len(ix.accounts)!=1 or (seeded and not initialized):raise InstructionError('unapproved_sync_native')
            account(ix.accounts[0],wsol,writable=True)
        else:raise InstructionError('unapproved_setup_instruction')
    if seeded and not initialized:raise InstructionError('uninitialized_seeded_account')
    trade_lamports=order.amount if order.side=='buy' else 0
    if transfer>trade_lamports or created+transfer>trade_lamports+limits.maximum_setup_lamports:
        raise InstructionError('setup_funding_bound')
    price=0;seen=set()
    for ix in build.computeBudgetInstructions:
        if ix.programId!=COMPUTE or ix.accounts:raise InstructionError('unapproved_compute_accounts')
        decoded=primitive(COMPUTE,base64.b64decode(ix.data));kind=decoded['kind']
        if kind in seen:raise InstructionError('duplicate_compute_instruction')
        seen.add(kind);compute.append(decoded)
        if kind=='compute_limit' and not 0<decoded['value']<=limits.maximum_compute_units:raise InstructionError('compute_limit_bound')
        if kind=='compute_price':price=decoded['value']
    maximum_priority=(price*limits.maximum_compute_units+999999)//1000000
    if maximum_priority>limits.maximum_priority_fee_lamports:raise InstructionError('priority_fee_bound')
    if order.sender_tip_lamports and ('compute_price' not in seen or price<=0):
        raise InstructionError('sender_compute_price_required')
    cleanup=None
    if build.cleanupInstruction:
        ix=build.cleanupInstruction;cleanup=primitive(ix.programId,base64.b64decode(ix.data))
        if ix.programId!=TOKEN or cleanup['kind']!='close_account' or len(ix.accounts)!=3:raise InstructionError('unapproved_cleanup')
        account(ix.accounts[0],wsol,writable=True);account(ix.accounts[1],order.wallet,writable=True)
        account(ix.accounts[2],order.wallet,signer=True)
    all_instructions=build.instructions()
    if any(a.isSigner and a.pubkey!=order.wallet for ix in all_instructions for a in ix.accounts):raise InstructionError('additional_signer')
    readonly={JUPITER,AMM,SYSTEM,ASSOCIATED,COMPUTE,TOKEN,TOKEN_2022,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM,
        SOL,order.mint,pda(JUPITER,b'__event_authority'),pda(AMM,b'__event_authority')}
    if any(a.isWritable and a.pubkey in readonly for ix in all_instructions for a in ix.accounts):
        raise InstructionError('readonly_account_privilege_escalation')
    return {'version':'outer_instruction_analysis_v1','order_hash':order.digest,'build_evidence_hash':evidence.digest,
        'decoder_hash':decoder.version,'limits_hash':limits.digest,
        'route':vars(route)|{'amount':str(route.amount),'quoted_output':str(route.quoted_output)},'route_accounts':route_accounts,
        'base_token_program_assumption':base_program,'wsol_account':wsol,'seeded_wsol':seeded,
        'setup':[d for _,d in setup],'associated_accounts':created_atas,'compute':compute,'cleanup':cleanup,
        'explicit_setup_lamports':str(created+transfer),'maximum_priority_fee_lamports':str(maximum_priority),
        'conservative_output_floor':str(output_floor),'account_state_verified':False,'cpi_accounts_verified':False,
        'simulation_verified':False,'instructions_validated':False,'fill_authorized':False,'signing_authorized':False}
