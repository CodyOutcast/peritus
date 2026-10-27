"""Explicit compute-only derivation from one original unsigned measurement.

The frozen v1 candidate is never rewritten. This separate candidate still needs
its own original-blockhash fee/simulation and durable admission before any use.
"""
import base64
from datetime import datetime,timezone
import hashlib
from typing import Literal

from pydantic import Field
from solders.compute_budget import set_compute_unit_limit
from solders.instruction import CompiledInstruction
from solders.message import MessageV0,to_bytes_versioned
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from peritus.execution import accounts,transaction
from peritus.execution.instructions import COMPUTE
from peritus.execution.jupiter import Identity


class ComputeError(ValueError):
    pass


class Derived(transaction.Prepared):
    version:Literal['unsigned_v0_compute_candidate_v2']='unsigned_v0_compute_candidate_v2'
    parent_candidate_hash:Identity
    measurement_diagnostic_hash:Identity
    measured_compute_units:int=Field(strict=True,gt=0,le=1400000)
    compute_policy:Literal['measured_ceil_120pct_capped_parent_v1']='measured_ceil_120pct_capped_parent_v1'
    safety_margin_capped:bool=Field(strict=True)
    final_simulation_verified:Literal[False]=False


def derive(parent,diagnostic,order,build,packet,limits,*,config=None,now=None):
    """Only the unique limit's four quantity bytes may differ from the parent."""
    if type(parent) is not transaction.Prepared:raise ComputeError('compute_parent_must_be_original_v1')
    parent=transaction.Prepared.model_validate_json(parent.model_dump_json())
    now=now or datetime.now(timezone.utc)
    transaction.verify_prepared(parent,order,build,packet,limits,config,now=now)
    try:
        expected={'version':'unsigned_simulation_diagnostic_v1','candidate_hash':parent.digest,
            'order_hash':order.digest,'build_hash':build.digest,'packet_hash':accounts.digest(packet)}
        if any(diagnostic.get(key)!=value for key,value in expected.items()):raise ComputeError('compute_measurement_source_mismatch')
        if any(diagnostic.get(key) is not False for key in ('program_binaries_verified','cpi_accounts_verified',
            'effects_verified','simulation_verified','fill_authorized','signing_authorized','submission_authorized')):
            raise ComputeError('compute_measurement_authority')
        start,end=accounts.stamp(diagnostic['started_at']),accounts.stamp(diagnostic['received_at'])
        if not accounts.stamp(packet['received_at'])<=start<=end<=now<parent.valid_until:
            raise ComputeError('compute_measurement_timing')
        if diagnostic['result']['node_simulation_succeeded'] is not True:raise ComputeError('compute_measurement_failed')
        measured=accounts.integer(diagnostic['result']['units_consumed'],1,parent.compute_units)
        if diagnostic['trace_analysis']['binding_failures'] or len(diagnostic['trace_analysis']['bound_pump_calls'])!=1:
            raise ComputeError('compute_measurement_binding_failed')
        for key in ('token_transfer_reconciliation','native_balance_reconciliation','actual_trade_bounds',
            'wallet_token_boundary','amm_economic_comparison','cpi_statements'):
            if diagnostic[key]['violations']:raise ComputeError('compute_measurement_effect_disagreement')
        if diagnostic.get('account_postconditions',{}).get('violations'):raise ComputeError('compute_measurement_account_disagreement')
        if diagnostic.get('instruction_policy',{}).get('violations'):raise ComputeError('compute_measurement_instruction_policy_disagreement')
        accounts.integer(diagnostic['slot'],packet['programs']['slot'],packet['anchor_slot']+accounts.MAX_SLOT_SPAN)
        accounts.integer(diagnostic['block_height'],1,parent.last_valid_block_height)
    except ComputeError:raise
    except (ValueError,TypeError,KeyError,IndexError):raise ComputeError('invalid_compute_measurement') from None
    requested=(measured*120+99)//100;units=min(parent.compute_units,requested)
    original=VersionedTransaction.from_bytes(base64.b64decode(parent.transaction_base64));message=original.message
    rows=list(message.instructions);limit_indices=[]
    for index,instruction in enumerate(rows):
        program=parent.resolved_accounts[instruction.program_id_index]['pubkey'];raw=bytes(instruction.data)
        if program==COMPUTE and raw[:1]==b'\x02':
            if bytes(instruction.accounts) or raw!=b'\x02'+parent.compute_units.to_bytes(4,'little'):
                raise ComputeError('compute_parent_limit_shape')
            limit_indices.append(index)
    if len(limit_indices)!=1:raise ComputeError('compute_parent_unique_limit_required')
    index=limit_indices[0];instruction=rows[index];replacement=bytes(set_compute_unit_limit(units).data)
    rows[index]=CompiledInstruction(instruction.program_id_index,replacement,bytes(instruction.accounts))
    changed=MessageV0(message.header,message.account_keys,message.recent_blockhash,rows,message.address_table_lookups)
    changed.sanitize();unsigned=VersionedTransaction.populate(changed,[Signature.default()]);unsigned.sanitize()
    wire=bytes(unsigned);message_bytes=to_bytes_versioned(changed)
    if len(wire)!=len(base64.b64decode(parent.transaction_base64)) or len(wire)>1232:
        raise ComputeError('compute_derived_wire_bound')
    if unsigned.signatures!=[Signature.default()]:raise ComputeError('compute_nonzero_signature')
    if (changed.header!=message.header or list(changed.account_keys)!=list(message.account_keys)
        or changed.recent_blockhash!=message.recent_blockhash
        or list(changed.address_table_lookups)!=list(message.address_table_lookups)
        or len(changed.instructions)!=len(message.instructions)):
        raise ComputeError('compute_changed_message_structure')
    for position,(before,after) in enumerate(zip(message.instructions,changed.instructions,strict=True)):
        if before.program_id_index!=after.program_id_index or bytes(before.accounts)!=bytes(after.accounts):
            raise ComputeError('compute_changed_instruction_roles')
        expected=replacement if position==index else bytes(before.data)
        if bytes(after.data)!=expected:raise ComputeError('compute_changed_instruction_bytes')
    fingerprints=parent.instruction_fingerprints[:];fingerprints[index]=transaction.fingerprint(COMPUTE,[],replacement)
    values=parent.model_dump(exclude={'version'})|{'compute_units':units,'message_hash':hashlib.sha256(message_bytes).hexdigest(),
        'wire_hash':hashlib.sha256(wire).hexdigest(),'message_base64':base64.b64encode(message_bytes).decode(),
        'transaction_base64':base64.b64encode(wire).decode(),'instruction_fingerprints':fingerprints}
    return Derived(**values,parent_candidate_hash=parent.digest,measurement_diagnostic_hash=accounts.digest(diagnostic),
        measured_compute_units=measured,safety_margin_capped=requested>parent.compute_units)


def verify(candidate,parent,diagnostic,order,build,packet,limits,*,config=None,now=None):
    candidate=Derived.model_validate_json(candidate.model_dump_json())
    expected=derive(parent,diagnostic,order,build,packet,limits,config=config,now=now)
    if candidate!=expected:raise ComputeError('derived_compute_candidate_changed')
    return expected
