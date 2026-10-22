"""Compare fresh executable bytes/deployments with an explicit reviewed manifest.

The manifest is trusted operator/release input, never learned from these RPC
responses. A matching deployment is an identity fact, not safe CPI/effect proof.
"""
import asyncio
import base64
from datetime import datetime,timezone
import hashlib
from typing import Literal

from pydantic import Field,model_validator
from solders.pubkey import Pubkey

from peritus.execution import accounts
from peritus.execution.instructions import SYSTEM,COMPUTE,pda
from peritus.execution.jupiter import Record,Address,Identity
from peritus.research.files import canonical

NATIVE='NativeLoader1111111111111111111111111111111'
LEGACY='BPFLoader2111111111111111111111111111111111'
MAX_BINARY_BYTES=4*1024**2
MAX_TOTAL_BYTES=8*1024**2
MAX_PACKET_BYTES=12*1024**2


class ProgramError(ValueError):
    pass


class Pin(Record):
    kind:Literal['native','legacy','upgradeable']
    owner:Address
    # Entire allocated code payload, including trailing bytes. No ELF-padding
    # stripping, prefix hash, program-ID-only approval or automatic pin update.
    data_sha256:Identity
    data_length:int=Field(strict=True,ge=0,le=MAX_BINARY_BYTES)
    deployment_slot:int|None=Field(default=None,strict=True,ge=0,le=2**64-1)
    upgrade_authority:Address|None=None
    programdata:Address|None=None

    @model_validator(mode='after')
    def layout(self):
        owner={'native':NATIVE,'legacy':LEGACY,'upgradeable':accounts.UPGRADEABLE}[self.kind]
        if self.owner!=owner:raise ProgramError('program_pin_loader_mismatch')
        if self.kind=='upgradeable':
            if self.programdata is None or self.deployment_slot is None:raise ProgramError('program_pin_missing_deployment')
        elif self.programdata is not None or self.deployment_slot is not None or self.upgrade_authority is not None:
            raise ProgramError('program_pin_unexpected_deployment')
        if self.kind=='native' and self.data_length>256:raise ProgramError('native_program_data_bound')
        if self.kind!='native' and self.data_length<64:raise ProgramError('program_code_too_short')
        return self


class Review(Record):
    version:Literal['reviewed_program_deployments_v1']='reviewed_program_deployments_v1'
    genesis_hash:Literal[accounts.GENESIS]=accounts.GENESIS
    reviewed_at:datetime
    review_evidence_hash:Identity
    pins:dict[Address,Pin]=Field(min_length=1,max_length=8)

    @model_validator(mode='after')
    def layout(self):
        if self.reviewed_at.tzinfo is None or self.reviewed_at.utcoffset().total_seconds()!=0:
            raise ProgramError('non_utc_program_review')
        for key,pin in self.pins.items():
            if (key in (SYSTEM,COMPUTE))!=(pin.kind=='native'):raise ProgramError('unreviewed_native_program')
            if pin.kind=='upgradeable' and pin.programdata!=pda(accounts.UPGRADEABLE,bytes(Pubkey.from_string(key))):
                raise ProgramError('program_pin_pda_mismatch')
        if sum(pin.data_length+(45 if pin.kind=='upgradeable' else 0) for pin in self.pins.values())>MAX_TOTAL_BYTES-8*36:
            raise ProgramError('reviewed_program_total_bound')
        return self

    @property
    def digest(self):return accounts.digest(self.model_dump(mode='json'))


def reviewed(value,evidence,*,now):
    # Revalidate nested dicts as well as frozen model attributes.
    if not isinstance(value,Review):raise ProgramError('explicit_program_review_required')
    review=Review.model_validate_json(value.model_dump_json())
    if set(review.pins)!=set(accounts.programs(evidence)):raise ProgramError('program_review_set_mismatch')
    if review.reviewed_at>now:raise ProgramError('future_program_review')
    return review


def query_keys(review):
    keys=set(review.pins)|{pin.programdata for pin in review.pins.values() if pin.programdata is not None}
    if len(keys)!=len(review.pins)+sum(pin.kind=='upgradeable' for pin in review.pins.values()):
        raise ProgramError('program_review_account_alias')
    return sorted(keys)


def normalized(value):
    try:
        if not isinstance(value,dict) or type(value['executable']) is not bool:raise ValueError()
        owner=accounts.public_key(value['owner']);lamports=accounts.integer(value['lamports'])
        space=accounts.integer(value['space'],0,MAX_BINARY_BYTES+45)
        encoded,encoding=value['data']
        if encoding!='base64' or not isinstance(encoded,str) or len(encoded)>((MAX_BINARY_BYTES+47)//3)*4:raise ValueError()
        raw=base64.b64decode(encoded,validate=True)
        if len(raw)!=space or base64.b64encode(raw).decode()!=encoded:raise ValueError()
        return {'owner':owner,'executable':value['executable'],'lamports':lamports,'space':space,'data':[encoded,'base64']}
    except (ValueError,TypeError,KeyError):raise ProgramError('invalid_program_account_envelope') from None


def parse_response(response,keys):
    try:
        slot=accounts.integer(response['context']['slot'],1)
        if not isinstance(response['value'],list) or len(response['value'])!=len(keys):raise ValueError()
        values=[normalized(value) for value in response['value']]
        if sum(value['space'] for value in values)>MAX_TOTAL_BYTES:raise ValueError()
        return {'keys':keys,'slot':slot,'values':values}
    except (ValueError,TypeError,KeyError):raise ProgramError('invalid_program_bank') from None


async def gather(order,build,core_packet,limits,review,rpc,config=None):
    """One full-code bank; caller persists an attempt/quota before invocation."""
    start=datetime.now(timezone.utc)
    review=reviewed(review,build,now=start)
    core=accounts.verify(order,build,core_packet,limits,config,now=start)
    keys=query_keys(review)
    remaining=(accounts.stamp(core['valid_until'])-start).total_seconds()
    if remaining<=0:raise ProgramError('stale_program_source')
    async with asyncio.timeout(min(accounts.MAX_AGE_SECONDS,remaining)):
        response=await rpc.call('getMultipleAccounts',[keys,{'encoding':'base64','commitment':'confirmed',
            'minContextSlot':core_packet['programs']['slot']}])
        bank=parse_response(response,keys)
    end=datetime.now(timezone.utc)
    if not start<=end<accounts.stamp(core['valid_until']):raise ProgramError('stale_program_observation')
    packet={'version':'independent_program_code_v1','order_hash':order.digest,'build_hash':build.digest,
        'core_packet_hash':accounts.digest(core_packet),'review_hash':review.digest,
        'started_at':start.isoformat(),'received_at':end.isoformat(),'bank':bank}
    if len(canonical(packet))>MAX_PACKET_BYTES:raise ProgramError('program_packet_bound')
    return packet


def verify(order,build,core_packet,limits,review,packet,config=None,*,now=None):
    """Exact native-account/BPF-code/deployment identities; no financial gate."""
    now=now or datetime.now(timezone.utc)
    core=accounts.verify(order,build,core_packet,limits,config,now=now)
    review=reviewed(review,build,now=now)
    try:
        if (packet['version']!='independent_program_code_v1' or packet['order_hash']!=order.digest
            or packet['build_hash']!=build.digest or packet['core_packet_hash']!=accounts.digest(core_packet)
            or packet['review_hash']!=review.digest or len(canonical(packet))>MAX_PACKET_BYTES):raise ValueError()
        start,end=accounts.stamp(packet['started_at']),accounts.stamp(packet['received_at'])
        if not accounts.stamp(core_packet['received_at'])<=start<=end<=now<accounts.stamp(core['valid_until']):raise ValueError()
        if review.reviewed_at>start:raise ValueError()
        keys=query_keys(review);bank=packet['bank']
        if bank['keys']!=keys:raise ValueError()
        if parse_response({'context':{'slot':bank['slot']},'value':bank['values']},keys)!=bank:raise ValueError()
        slot=bank['slot']
        if not core_packet['programs']['slot']<=slot<=core_packet['anchor_slot']+accounts.MAX_SLOT_SPAN:raise ValueError()
    except (ValueError,TypeError,KeyError):raise ProgramError('program_packet_binding_clock_or_bank') from None
    values=dict(zip(keys,bank['values'],strict=True))
    old=dict(zip(core_packet['programs']['keys'],core_packet['programs']['values'],strict=True))
    facts={}
    for key,pin in review.pins.items():
        value=values[key];raw=accounts.data(value);previous=old[key]
        if (not value['executable'] or value['owner']!=pin.owner
            or any(value[field]!=previous[field] for field in ('owner','executable','space'))
            or raw[:36]!=accounts.data(previous)):
            raise ProgramError('program_identity_changed_since_core')
        code=raw;authority=None;deployed=None;metadata_hash=None
        if pin.kind=='upgradeable':
            if len(raw)!=36 or int.from_bytes(raw[:4],'little')!=2 or str(Pubkey.from_bytes(raw[4:]))!=pin.programdata:
                raise ProgramError('programdata_pointer_mismatch')
            deployment=values[pin.programdata];payload=accounts.data(deployment)
            if deployment['owner']!=accounts.UPGRADEABLE or deployment['executable'] or len(payload)<45+64:
                raise ProgramError('invalid_programdata_envelope')
            if int.from_bytes(payload[:4],'little')!=3 or payload[12] not in (0,1):raise ProgramError('invalid_programdata_layout')
            deployed=int.from_bytes(payload[4:12],'little')
            authority=str(Pubkey.from_bytes(payload[13:45])) if payload[12] else None
            # Option::None leaves reserved metadata bytes; never assume they
            # were cleared. Code always starts at the loader's fixed 45 bytes.
            if deployed!=pin.deployment_slot or deployed>=slot or authority!=pin.upgrade_authority:
                raise ProgramError('unreviewed_deployment_or_upgrade_authority')
            code=payload[45:];metadata_hash=hashlib.sha256(payload[:45]).hexdigest()
        if len(code)!=pin.data_length or hashlib.sha256(code).hexdigest()!=pin.data_sha256:
            raise ProgramError('unreviewed_program_bytes')
        if pin.kind!='native' and code[:4]!=b'\x7fELF':raise ProgramError('unsupported_program_image')
        facts[key]={'kind':pin.kind,'owner':pin.owner,'data_sha256':pin.data_sha256,'data_length':len(code),
            'programdata':pin.programdata,'deployment_slot':deployed,'upgrade_authority':authority,
            'metadata_hash':metadata_hash,'code_identity_verified':pin.kind!='native',
            'native_account_identity_verified':pin.kind=='native','behavior_verified':False}
    return {'version':'program_deployment_review_v1','order_hash':order.digest,'build_hash':build.digest,
        'core_packet_hash':accounts.digest(core_packet),'packet_hash':accounts.digest(packet),'review_hash':review.digest,
        'review_evidence_hash':review.review_evidence_hash,'slot':slot,'observed_at':packet['received_at'],
        'valid_until':core['valid_until'],'programs':facts,'bpf_binary_identities_verified':True,
        'native_runtime_binary_verified':False,'program_binaries_verified':False,
        'cpi_accounts_verified':False,'effects_verified':False,'instructions_validated':False,
        'simulation_verified':False,'fill_authorized':False,'signing_authorized':False,'submission_authorized':False,
        'native_runtime_assumption':'Program-account identity is checked; native runtime implementation is not inferred from account bytes.'}
