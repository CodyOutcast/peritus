"""Bounded unsigned simulation diagnostics; no send, signer or fill authority."""
import asyncio
import base64
from datetime import datetime,timezone

from solders.message import MessageV0
from solders.transaction import VersionedTransaction,SanitizeError

from peritus.data.rpc import ReadOnlyRPC
from peritus.data.solana import AMM
from peritus.execution import accounts,rpc_evidence,token_flows,observation,native_flows,trade_bounds,amm_economics,statements,wallet_boundary,compute,effect_accounts,instruction_policy
from peritus.execution.cpi import bind_pump
from peritus.execution.instructions import primitive
from peritus.execution.transaction import verify_prepared


class SimulationError(ValueError):
    pass


class SimulationRPC(ReadOnlyRPC):
    allowed=ReadOnlyRPC.allowed|{'getBlockHeight','getFeeForMessage','simulateTransaction','getVersion'}

    async def call(self,method,params):
        # Keep read-only RPC separate: no ordinary collector acquires a general
        # simulation method by expanding its allowlist. Submitted signatures
        # and blockhash substitution are rejected before spending a request.
        if method=='simulateTransaction':
            try:
                if len(params)!=2:raise ValueError()
                wire,options=params;raw=base64.b64decode(wire,validate=True)
                tx=VersionedTransaction.from_bytes(raw);tx.sanitize()
                if len(raw)>1232 or not isinstance(tx.message,MessageV0) or len(tx.signatures)!=1 or bytes(tx.signatures[0])!=bytes(64):raise ValueError()
                expected={'commitment','encoding','sigVerify','replaceRecentBlockhash','minContextSlot','innerInstructions','accounts'}
                if (set(options)!=expected or options['commitment']!='confirmed' or options['encoding']!='base64'
                    or options['sigVerify'] is not False or options['replaceRecentBlockhash'] is not False
                    or options['innerInstructions'] is not True or type(options['minContextSlot']) is not int
                    or options['minContextSlot']<=0 or set(options['accounts'])!={'encoding','addresses'}
                    or options['accounts']['encoding']!='base64'):raise ValueError()
                addresses=options['accounts']['addresses']
                account_count=len(tx.message.account_keys)+sum(len(table.writable_indexes)+len(table.readonly_indexes)
                    for table in tx.message.address_table_lookups)
                if (not isinstance(addresses,list) or len(addresses)>min(64,account_count)
                    or len(set(addresses))!=len(addresses)):raise ValueError()
                for key in addresses:accounts.public_key(key)
            except (ValueError,TypeError,KeyError,IndexError,SanitizeError):raise SimulationError('invalid_unsigned_simulation_request') from None
        return await super().call(method,params)


def response_slot(value,minimum):
    try:slot=accounts.integer(value['context']['slot'],minimum)
    except (ValueError,TypeError,KeyError):raise SimulationError('invalid_simulation_context') from None
    return slot


def normalize_result(value,candidate):
    try:
        if not isinstance(value,dict) or 'err' not in value:raise ValueError()
        succeeded=value['err'] is None
        units=value.get('unitsConsumed');size=value.get('loadedAccountsDataSize')
        if units is not None:accounts.integer(units,0,1400000)
        if size is not None:accounts.integer(size,0,64*1024**2)
        if succeeded and (units is None or not 0<units<=candidate.compute_units or size is None):raise ValueError()
        rows=value.get('accounts')
        if rows is None and not succeeded:post=None
        else:
            if not isinstance(rows,list) or len(rows)!=len(candidate.observation_addresses):raise ValueError()
            post=[accounts.normalized(row) for row in rows]
        groups=value.get('innerInstructions')
        if groups is None and not succeeded:groups=[]
        if not isinstance(groups,list) or len(groups)>len(candidate.instruction_fingerprints):raise ValueError()
        trace=[];previous=-1;count=0;all_keys=candidate.resolved_accounts
        for group in groups:
            index=accounts.integer(group['index'],0,len(candidate.instruction_fingerprints)-1)
            if index<=previous:raise ValueError()
            previous=index;instructions=group['instructions']
            if not isinstance(instructions,list) or len(instructions)>256:raise ValueError()
            normalized=[];depth=1
            for instruction in instructions:
                count+=1
                if count>512:raise ValueError()
                item=rpc_evidence.instruction(instruction,all_keys)
                height=item['stackHeight']
                if height>depth+1:raise ValueError()
                depth=height
                normalized.append(item)
            trace.append({'index':index,'instructions':normalized})
        logs=value.get('logs')
        if logs is not None and (not isinstance(logs,list) or len(logs)>1024
            or any(not isinstance(line,str) or len(line.encode())>4096 for line in logs)):raise ValueError()
        if value.get('replacementBlockhash') is not None:raise ValueError()
        # Arbitrary logs, errors and return text are hashed, never copied into
        # a report or exposed as local operational instructions.
        metadata=rpc_evidence.balances(value,candidate)
        if succeeded:rpc_evidence.check_post_accounts(metadata,post,candidate)
        return {'node_simulation_succeeded':succeeded,'error_hash':None if succeeded else accounts.digest(value['err']),
            'units_consumed':units,'loaded_account_bytes':size,'post_accounts':post,'inner_instructions':trace,
            'logs_hash':accounts.digest(logs),'logs_count':len(logs) if logs else 0,
            'return_data_hash':accounts.digest(value.get('returnData')),'balance_metadata':metadata}
    except (ValueError,TypeError,KeyError,IndexError,OverflowError):raise SimulationError('invalid_simulation_result') from None


def trace_diagnostics(order,build,packet,limits,candidate,result,config=None,*,now=None):
    keys=candidate.resolved_accounts;bindings=[];unreviewed=[];failure=[]
    for ix in token_flows.instructions(candidate,result):
        if ix['inner_index'] is None:continue
        depth=ix['depth'];program=ix['program'];raw=ix['data'];addresses=[keys[i]['pubkey'] for i in ix['accounts']]
        if program==AMM and depth==2 and ix['outer_index']==candidate.swap_index:
            try:bindings.append(bind_pump(order,build,packet,limits,program,addresses,raw,config=config,now=now))
            except ValueError:failure.append('pump_role_or_amount_binding')
        else:
            # This historical field describes the Pump-binding stage only. The
            # complete instruction_policy below owns recipient/ancestry verdicts.
            try:decoded=primitive(program,raw)
            except ValueError:decoded=None
            unreviewed.append({'outer_index':ix['outer_index'],'inner_index':ix['inner_index'],'program':program,
                'stack_height':depth,'parent':ix['parent'],'decoded_kind':decoded['kind'] if decoded else None,
                'source_encoding':ix['source_encoding'],'original_wire_verified':ix['source_encoding']!='parsed_semantics'})
    if result['node_simulation_succeeded'] and len(bindings)!=1:failure.append('one_bound_pump_cpi_required')
    return {'bound_pump_calls':bindings,'unreviewed_inner_instructions':unreviewed,'binding_failures':failure}


async def observe(candidate,order,build,packet,limits,rpc,maximum_network_fee_lamports,*,config=None,compute_source=None,runtime_review=None):
    """One original-message observation: height, exact message fee, simulation."""
    if isinstance(candidate,compute.Derived):
        if not isinstance(compute_source,dict) or set(compute_source)!={'parent','diagnostic'}:
            raise SimulationError('derived_compute_source_required')
        compute.verify(candidate,compute_source['parent'],compute_source['diagnostic'],order,build,packet,limits,config=config)
    else:
        if compute_source is not None:raise SimulationError('unexpected_compute_source')
        verify_prepared(candidate,order,build,packet,limits,config)
    if type(maximum_network_fee_lamports) is not int or not 0<maximum_network_fee_lamports<=10**8:
        raise SimulationError('invalid_network_fee_bound')
    start=datetime.now(timezone.utc);remaining=(candidate.valid_until-start).total_seconds()
    if remaining<=0:raise SimulationError('stale_unsigned_candidate')
    runtime=None
    if runtime_review is not None:
        from peritus.execution.acceptance import Review
        if not isinstance(runtime_review,Review) or runtime_review.source_hash!=order.source_hash:
            raise SimulationError('explicit_runtime_owner_review_required')
    async with asyncio.timeout(min(10,remaining)):
        if runtime_review is not None:
            from peritus.execution.acceptance import runtime_declaration
            runtime={'review_hash':runtime_review.digest,'before':runtime_declaration(await rpc.call('getVersion',[]))}
        minimum=packet['programs']['slot']
        height=accounts.integer(await rpc.call('getBlockHeight',[{'commitment':'confirmed','minContextSlot':minimum}]),1)
        if height>candidate.last_valid_block_height:raise SimulationError('expired_original_blockhash')
        fee=await rpc.call('getFeeForMessage',[candidate.message_base64,{'commitment':'confirmed','minContextSlot':minimum}])
        fee_slot=response_slot(fee,minimum)
        lamports=accounts.integer(fee['value'],1,maximum_network_fee_lamports)
        observation_profile=observation.profile(candidate)
        options={'encoding':'base64','commitment':'confirmed','sigVerify':False,'replaceRecentBlockhash':False,
            'minContextSlot':fee_slot,'innerInstructions':True,'accounts':{'encoding':'base64','addresses':observation_profile['addresses']}}
        response=await rpc.call('simulateTransaction',[candidate.transaction_base64,options])
        slot=response_slot(response,fee_slot)
        if slot>packet['anchor_slot']+accounts.MAX_SLOT_SPAN:raise SimulationError('simulation_slot_span')
        try:core_result,rent,observation_profile=observation.split(response['value'],candidate)
        except (ValueError,TypeError,KeyError,OverflowError):raise SimulationError('invalid_simulation_observation') from None
        result=normalize_result(core_result,candidate)
        if runtime is not None:
            from peritus.execution.acceptance import runtime_matches
            runtime['after']=runtime_declaration(await rpc.call('getVersion',[]))
            runtime['matches_review']=all(runtime_matches(runtime[name],runtime_review) for name in ('before','after'))
        result['rent_observation']=rent
        observed_fee=result['balance_metadata']['fee_lamports']
        if observed_fee is not None and int(observed_fee)!=lamports:raise SimulationError('simulation_fee_mismatch')
    end=datetime.now(timezone.utc)
    if end>=candidate.valid_until or end<start:raise SimulationError('stale_simulation_observation')
    diagnostics=trace_diagnostics(order,build,packet,limits,candidate,result,config,now=end)
    native_reconciliation=native_flows.reconcile(candidate,result,diagnostics,order,limits)
    account_postconditions=effect_accounts.reconcile(candidate,result,native_reconciliation)
    token_reconciliation=token_flows.reconcile(candidate,result,diagnostics,native_reconciliation)
    bound_reconciliation=trade_bounds.reconcile(order,build,candidate,result,diagnostics,token_reconciliation)
    wallet_reconciliation=wallet_boundary.reconcile(order,build,candidate,result,diagnostics,token_reconciliation,bound_reconciliation)
    economic_reconciliation=amm_economics.reconcile(order,build,candidate,result,diagnostics,token_reconciliation,
        bound_reconciliation,simulation_slot=slot,config=config)
    statement_reconciliation=statements.reconcile(order,build,candidate,result,diagnostics,token_reconciliation,
        bound_reconciliation,economic_reconciliation,config)
    instruction_reconciliation=instruction_policy.reconcile(order,build,candidate,result,diagnostics,native_reconciliation,
        token_reconciliation,statement_reconciliation,config=config)
    completed=datetime.now(timezone.utc)
    if completed>=candidate.valid_until or completed<end:raise SimulationError('stale_simulation_observation')
    report={'version':'unsigned_simulation_diagnostic_v1','candidate_hash':candidate.digest,
        'order_hash':order.digest,'build_hash':build.digest,'packet_hash':accounts.digest(packet),
        'started_at':start.isoformat(),'received_at':completed.isoformat(),'slot':slot,'fee_slot':fee_slot,
        'block_height':height,'message_fee_lamports':str(lamports),'maximum_network_fee_lamports':str(maximum_network_fee_lamports),
        'same_core_slot':slot==packet['state']['slot'],'pre_state_bank_identity_proven':False,
        'observation_profile':observation_profile,'observation_profile_hash':accounts.digest(observation_profile),
        'result':result,'trace_analysis':diagnostics,'token_transfer_reconciliation':token_reconciliation,
        'native_balance_reconciliation':native_reconciliation,
        'account_postconditions':account_postconditions,
        'actual_trade_bounds':bound_reconciliation,
        'wallet_token_boundary':wallet_reconciliation,
        'amm_economic_comparison':economic_reconciliation,
        'cpi_statements':statement_reconciliation,
        'instruction_policy':instruction_reconciliation,
        'program_binaries_verified':False,'cpi_accounts_verified':False,'effects_verified':False,
        'simulation_verified':False,'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
    if runtime is not None:report['runtime_observations']=runtime
    if isinstance(candidate,compute.Derived):
        report|={'version':'unsigned_final_compute_diagnostic_v1','compute_derivation':{
            key:getattr(candidate,key) for key in ('parent_candidate_hash','measurement_diagnostic_hash',
                'measured_compute_units','compute_policy','compute_units','safety_margin_capped')},
            'final_simulation_verified':False}
    return report


def compute_recommendation(consumed,ceiling):
    if type(consumed) is not int or type(ceiling) is not int or not 0<consumed<=ceiling<=1400000:
        raise SimulationError('invalid_compute_measurement')
    return min(ceiling,(consumed*120+99)//100)


def rejection_code(diagnostic):
    if not diagnostic['result']['node_simulation_succeeded'] or diagnostic['trace_analysis']['binding_failures']:
        return 'node_or_pump_binding_failure'
    for key,code in (('token_transfer_reconciliation','token_effect_mismatch'),
        ('native_balance_reconciliation','native_effect_mismatch'),('actual_trade_bounds','trade_bound_mismatch'),
        ('wallet_token_boundary','wallet_boundary_mismatch'),('amm_economic_comparison','amm_model_disagreement'),
        ('cpi_statements','cpi_statement_disagreement')):
        if diagnostic[key]['violations']:return code
    if diagnostic.get('account_postconditions',{}).get('violations'):return 'account_postcondition_mismatch'
    if diagnostic.get('instruction_policy',{}).get('violations'):return 'instruction_policy_mismatch'
    if diagnostic.get('runtime_observations',{}).get('matches_review') is False:return 'reviewed_runtime_mismatch'
    return None
