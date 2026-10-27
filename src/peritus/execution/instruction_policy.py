"""Complete observed instruction coverage, composed from scoped effect checks.

This is the local recipient/ancestry policy for one already verified candidate.
It does not attest deployed binaries, runtime privileges, accepted economics or
current activation. Unknown calls cannot disappear between scoped reconcilers.
"""
import base64

from peritus.data.solana import AMM,TOKEN,TOKEN_2022,FEE_PROGRAM
from peritus.execution import accounts,native_flows,token_flows,statements
from peritus.execution.instructions import COMPUTE,SYSTEM,ASSOCIATED,JUPITER,primitive


def location(row):return row['outer_index'],row['inner_index']


def reconcile(order,build,candidate,result,trace,native,tokens,statement,*,config=None):
    pending=set();violations=set();coverage=[];identity={'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result)}
    if candidate.order_hash!=order.digest or candidate.build_hash!=build.digest:violations.add('instruction_policy_order_or_build_changed')
    compatible=True
    for name,proof,state in (('native',native,'reconciled'),('token',tokens,'reconciled'),('statement',statement,'partially_bound')):
        if any(proof.get(k)!=v for k,v in identity.items()):
            pending.add(name+'_policy_source_mismatch');compatible=False
        if proof.get('state')!=state:pending.add(name+'_policy_effects_incomplete')
        if proof.get('violations'):violations.add(name+'_policy_effect_disagreement')
    if not result['node_simulation_succeeded']:pending.add('node_simulation_failed')
    bound=trace['bound_pump_calls']
    if len(bound)!=1 or trace['binding_failures']:pending.add('one_bound_pump_call_required')
    elif bound[0]['order_hash']!=order.digest or bound[0]['build_hash']!=build.digest:
        violations.add('instruction_policy_pump_source_changed')
    transfers={location(row):row for row in tokens['transfers']} if compatible else {}
    lifecycle={location(row):row for row in tokens['proved_lifecycle_operations']} if compatible else {}
    auxiliary={location(row):row for row in tokens['bound_auxiliary_operations']} if compatible else {}
    observations={location(row):row for row in statement['observations']} if compatible else {}
    stream=list(token_flows.instructions(candidate,result));compute={};pump_calls=0
    try:
        expected_price=[primitive(ix.programId,base64.b64decode(ix.data))['value'] for ix in build.build.computeBudgetInstructions
            if primitive(ix.programId,base64.b64decode(ix.data))['kind']=='compute_price']
        expected_price=expected_price[0] if len(expected_price)==1 else 0
    except (ValueError,KeyError):expected_price=None;violations.add('instruction_policy_compute_source')
    for index,ix in enumerate(stream):
        program=ix['program'];where=location(ix);kind=None;local=[];depth=ix['depth'];parent=ix['parent']
        children=index+1<len(stream) and stream[index+1]['outer_index']==ix['outer_index'] and stream[index+1]['depth']>depth
        if depth>1 and parent not in (JUPITER,AMM,ASSOCIATED):local.append('unapproved_invoking_program')
        if depth==1 and ix['inner_index'] is not None:local.append('invalid_root_instruction')
        if ix['source_encoding'] not in ('compiled_wire','partially_decoded_wire','parsed_semantics'):
            local.append('unreviewed_instruction_encoding')
        if program==COMPUTE:
            try:
                decoded=primitive(program,ix['data']);kind=decoded['kind']
                if (depth!=1 or ix['accounts'] or children or kind in compute
                    or decoded['value']!=(candidate.compute_units if kind=='compute_limit' else expected_price)):
                    local.append('compute_instruction_policy')
                compute[kind]=decoded['value']
            except ValueError:local.append('unreviewed_compute_operation')
        elif program==JUPITER and depth==1:
            if ix['outer_index']!=candidate.swap_index:local.append('router_root_policy')
            if not children:pending.add('router_effect_trace_missing')
            kind='bound_outer_router'
        elif program==AMM and depth==2 and parent==JUPITER and ix['outer_index']==candidate.swap_index and not ix['data'].startswith(statements.EVENT_TAG):
            pump_calls+=1;kind='bound_pump_trade'
            if len(bound)!=1 or trace['binding_failures']:local.append('unbound_pump_trade')
            if not children:pending.add('pump_effect_trace_missing')
        elif program in (AMM,JUPITER,FEE_PROGRAM):
            record=observations.get(where)
            if record is None:
                try:statements.Decoder(config).decode(program,ix['data']);pending.add('statement_context_proof_missing')
                except ValueError:local.append('unreviewed_statement_or_program_call')
            elif record['program']!=program:local.append('statement_program_changed')
            if children:local.append('statement_unexpected_nested_call')
            kind='readonly_fee_query' if program==FEE_PROGRAM else 'self_event'
        elif program==SYSTEM:
            try:
                operation=native_flows.system_instruction(ix['data']);kind='system_'+str(operation['tag'])
                # Native conservation checks every target, allocation, recipient,
                # amount and resulting owner; no zero-value/unused sibling pass.
                if depth>1 and parent not in (ASSOCIATED,AMM):local.append('system_invocation_policy')
                if children:local.append('primitive_unexpected_nested_call')
            except ValueError:local.append('unreviewed_system_operation')
        elif program==ASSOCIATED:
            record=auxiliary.get(where)
            if record is None:pending.add('associated_context_proof_missing')
            elif record['kind']!='bound_associated_creation':local.append('unbound_associated_creation')
            try:primitive(program,ix['data'])
            except ValueError:local.append('unreviewed_associated_operation')
            if depth>1 and parent not in (JUPITER,AMM):local.append('associated_invocation_policy')
            kind='associated_creation'
        elif program in (TOKEN,TOKEN_2022):
            record=transfers.get(where) or lifecycle.get(where) or auxiliary.get(where)
            if record is None:
                tag=ix['data'][0] if ix['data'] else None
                if tag in (1,3,9,12,16,17,18,21,22):pending.add('token_context_proof_missing')
                else:local.append('unreviewed_token_operation')
            else:kind=('bound_token_transfer' if where in transfers else record['kind'])
            if children:local.append('primitive_unexpected_nested_call')
        else:local.append('unreviewed_instruction_program')
        if depth==1 and program not in (COMPUTE,JUPITER,SYSTEM,ASSOCIATED,TOKEN,TOKEN_2022):
            local.append('unapproved_outer_program')
        if local:violations.update(local)
        coverage.append({'outer_index':ix['outer_index'],'inner_index':ix['inner_index'],'program':program,
            'parent':parent,'depth':depth,'source_encoding':ix['source_encoding'],'kind':kind,
            'state':'refused' if local else 'covered' if kind else 'unproven','reasons':sorted(set(local)),
            'instruction_hash':accounts.digest({'program':program,'accounts':ix['accounts'],'data_base64':base64.b64encode(ix['data']).decode()})})
    if pump_calls!=1:violations.add('exactly_one_pump_trade_required')
    if 'compute_limit' not in compute:violations.add('compute_limit_required')
    state='mismatch' if violations else 'incomplete' if pending else 'verified_policy'
    return {'version':'complete_instruction_policy_v1',**identity,'state':state,'pending':sorted(pending),
        'violations':sorted(violations),'coverage':coverage,'instruction_count':len(coverage),
        'coverage_hash':accounts.digest(coverage),'instruction_policy_verified':state=='verified_policy',
        'scoped_source_hashes':{name:accounts.digest(proof) for name,proof in (('native',native),('token',tokens),('statement',statement))},
        'runtime_signer_attested':False,'program_binaries_verified':False,'effects_verified':False,
        'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
