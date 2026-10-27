"""Deterministic unsigned v0 candidates from a frozen build and fresh bank.

No keypair or signing implementation is imported. Placeholder signatures are
all zero, and this representation grants no signing/submission authority.
"""
import base64
from datetime import datetime
import hashlib
from typing import Literal

from pydantic import Field
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit
from solders.hash import Hash
from solders.instruction import Instruction,AccountMeta
from solders.message import MessageV0,to_bytes_versioned,CompileError
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction,SanitizeError

from peritus.execution import accounts
from peritus.execution.instructions import primitive
from peritus.execution.jupiter import BuildOrder,BuildEvidence,Record,Identity
from peritus.research.files import canonical


class TransactionError(ValueError):
    pass


class Prepared(Record):
    version:Literal['unsigned_v0_candidate_v1']='unsigned_v0_candidate_v1'
    order_hash:Identity
    build_hash:Identity
    packet_hash:Identity
    core_report_hash:Identity
    limits_hash:Identity
    message_hash:Identity
    wire_hash:Identity
    message_base64:str=Field(max_length=1644)
    transaction_base64:str=Field(max_length=1644)
    compute_units:int=Field(strict=True,gt=0,le=1400000)
    swap_index:int=Field(strict=True,ge=0,le=25)
    valid_until:datetime
    last_valid_block_height:int=Field(strict=True,gt=0,le=2**53-1)
    resolved_accounts:list[dict]=Field(max_length=64)
    observation_addresses:list[str]=Field(max_length=64)
    instruction_fingerprints:list[str]=Field(max_length=26)
    program_binaries_verified:Literal[False]=False
    cpi_accounts_verified:Literal[False]=False
    simulation_verified:Literal[False]=False
    instructions_validated:Literal[False]=False
    fill_authorized:Literal[False]=False
    signing_authorized:Literal[False]=False
    submission_authorized:Literal[False]=False

    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump(mode='json'))).hexdigest()


def fingerprint(program,metas,data):
    return hashlib.sha256(canonical([str(program),metas,base64.b64encode(data).decode()])).hexdigest()


def resolve(message,tables):
    writable=[];readonly=[]
    for item in message.address_table_lookups:
        key=str(item.account_key)
        if key not in tables:raise TransactionError('unverified_lookup_table')
        rows=tables[key]
        for indexes,target in ((item.writable_indexes,writable),(item.readonly_indexes,readonly)):
            if any(index>=len(rows) for index in indexes):raise TransactionError('lookup_index_bound')
            target.extend(rows[index] for index in indexes)
    keys=[str(key) for key in message.account_keys]+writable+readonly
    if len(keys)>64 or len(set(keys))!=len(keys):raise TransactionError('account_count_or_alias')
    header=message.header;static=len(message.account_keys);signers=header.num_required_signatures
    metas=[]
    for index,key in enumerate(keys):
        if index<static:
            signer=index<signers
            write=(index<signers-header.num_readonly_signed_accounts) if signer else (index<static-header.num_readonly_unsigned_accounts)
        else:signer=False;write=index<static+len(writable)
        metas.append({'pubkey':key,'isSigner':signer,'isWritable':write})
    return metas


def prepare(order,build,packet,limits,*,compute_units=None,config=None,now=None):
    """Reverify independent state and audit the compiler's complete resolution."""
    order=BuildOrder.model_validate(order.model_dump());build=BuildEvidence.model_validate_json(build.model_dump_json())
    core=accounts.verify(order,build,packet,limits,config,now=now)
    frozen_limit=None
    for ix in build.build.computeBudgetInstructions:
        decoded=primitive(ix.programId,base64.b64decode(ix.data))
        if decoded['kind']=='compute_limit':
            frozen_limit=decoded['value']
    units=(frozen_limit if frozen_limit is not None else limits.maximum_compute_units) if compute_units is None else compute_units
    if type(units) is not int or not 0<units<=limits.maximum_compute_units:raise TransactionError('compute_units_bound')
    if frozen_limit is not None and frozen_limit!=units:raise TransactionError('frozen_compute_limit_mismatch')
    instructions=[];original=[]
    if frozen_limit is None:
        inserted=set_compute_unit_limit(units);instructions.append(inserted)
        original.append((str(inserted.program_id),[],bytes(inserted.data)))
    for ix in build.build.computeBudgetInstructions+build.build.setupInstructions:
        raw=base64.b64decode(ix.data,validate=True);metas=[a.model_dump() for a in ix.accounts]
        instructions.append(Instruction(Pubkey.from_string(ix.programId),raw,
            [AccountMeta(Pubkey.from_string(a.pubkey),a.isSigner,a.isWritable) for a in ix.accounts]))
        original.append((ix.programId,metas,raw))
    swap_index=len(instructions)
    for ix in [build.build.swapInstruction,*([build.build.cleanupInstruction] if build.build.cleanupInstruction else []),*build.build.otherInstructions]:
        raw=base64.b64decode(ix.data,validate=True);metas=[a.model_dump() for a in ix.accounts]
        instructions.append(Instruction(Pubkey.from_string(ix.programId),raw,
            [AccountMeta(Pubkey.from_string(a.pubkey),a.isSigner,a.isWritable) for a in ix.accounts]))
        original.append((ix.programId,metas,raw))
    from peritus.execution.sender_contract import instruction as sender_instruction
    tip=sender_instruction(order)
    if tip is not None:
        instructions.append(tip)
        original.append((str(tip.program_id),[{'pubkey':str(a.pubkey),'isSigner':a.is_signer,'isWritable':a.is_writable}
            for a in tip.accounts],bytes(tip.data)))
    tables={key:value['addresses'] for key,value in core['lookups'].items()}
    lookups=[AddressLookupTableAccount(Pubkey.from_string(key),[Pubkey.from_string(a) for a in addresses])
        for key,addresses in sorted(tables.items())]
    try:
        message=MessageV0.try_compile(Pubkey.from_string(order.wallet),instructions,lookups,
            Hash.from_bytes(bytes(build.build.blockhashWithMetadata.blockhash)))
        message.sanitize()
        if message.header.num_required_signatures!=1 or str(message.account_keys[0])!=order.wallet:
            raise TransactionError('additional_signer_or_payer')
        resolved=resolve(message,tables)
        # The compiler merges duplicate account privileges. Compare the complete
        # merged set, then each instruction's program, ordered keys and bytes.
        expected={order.wallet:{'pubkey':order.wallet,'isSigner':True,'isWritable':True}}
        for program,metas,_ in original:
            for meta in [{'pubkey':program,'isSigner':False,'isWritable':False},*metas]:
                current=expected.setdefault(meta['pubkey'],{'pubkey':meta['pubkey'],'isSigner':False,'isWritable':False})
                current['isSigner']|=meta['isSigner'];current['isWritable']|=meta['isWritable']
        if {a['pubkey']:a for a in resolved}!=expected:raise TransactionError('compiler_privilege_resolution')
        if len(message.instructions)!=len(original):raise TransactionError('compiler_instruction_count')
        fingerprints=[]
        for compiled,(program,metas,raw) in zip(message.instructions,original,strict=True):
            if (resolved[compiled.program_id_index]['pubkey']!=program or bytes(compiled.data)!=raw
                or [resolved[i]['pubkey'] for i in compiled.accounts]!=[a['pubkey'] for a in metas]):
                raise TransactionError('compiler_instruction_resolution')
            fingerprints.append(fingerprint(program,metas,raw))
        transaction=VersionedTransaction.populate(message,[Signature.default()]);transaction.sanitize()
        wire=bytes(transaction);message_bytes=to_bytes_versioned(message)
        if len(wire)>1232:raise TransactionError('v0_transaction_size')
        if any(bytes(signature)!=bytes(64) for signature in transaction.signatures):raise TransactionError('nonzero_signature')
        if bytes(VersionedTransaction.from_bytes(wire))!=wire:raise TransactionError('wire_round_trip')
    except TransactionError:raise
    except (ValueError,TypeError,IndexError,OverflowError,CompileError,SanitizeError):raise TransactionError('invalid_unsigned_compilation') from None
    keys=set(packet['state']['keys'])
    observation=[a['pubkey'] for a in resolved if a['pubkey'] in keys]
    return Prepared(order_hash=order.digest,build_hash=build.digest,packet_hash=accounts.digest(packet),
        core_report_hash=accounts.digest(core),limits_hash=limits.digest,
        message_hash=hashlib.sha256(message_bytes).hexdigest(),wire_hash=hashlib.sha256(wire).hexdigest(),
        message_base64=base64.b64encode(message_bytes).decode(),transaction_base64=base64.b64encode(wire).decode(),
        compute_units=units,swap_index=swap_index,valid_until=accounts.stamp(core['valid_until']),
        last_valid_block_height=build.build.blockhashWithMetadata.lastValidBlockHeight,resolved_accounts=resolved,
        observation_addresses=observation,instruction_fingerprints=fingerprints)


def verify_prepared(candidate,order,build,packet,limits,config=None,*,now=None):
    expected=prepare(order,build,packet,limits,compute_units=candidate.compute_units,config=config,now=now)
    if candidate!=expected:raise TransactionError('unsigned_candidate_changed')
    return expected
