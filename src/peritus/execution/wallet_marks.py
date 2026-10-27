"""Full-unit conservative wallet marks from recomputed original sell receipts.

No caller price, account balance, authority flag, provider/key I/O or extra book.
The existing risk command retains receipt IDs and original wallet provenance.
"""
from datetime import timezone
import uuid

from peritus.execution import acceptance,accounts,wallet_risk as risk
from peritus.research.releases import verify as verify_release


def references(values):
    if not isinstance(values,dict) or len(values)>5:raise risk.RiskError('risk_mark_reference_bound')
    return {risk.public_key(mint):uuid.UUID(str(identity)) for mint,identity in values.items()}


def derive(conn,wallet,position,holding,event,final_id,at,*,current,contract='execution_risk_observation_v2'):
    """Recompute the original whole verifier within this wallet transaction."""
    intact=conn.execute('''SELECT NOT EXISTS(SELECT FROM (VALUES
        ('execution_risk_event','execution_risk_event_guard'),('execution_risk_event','execution_risk_event_permanent'),
        ('execution_risk_event','execution_risk_wallet_source_guard'),
        ('execution_wallet_event','execution_wallet_event_guard'),('execution_wallet_event','execution_wallet_event_permanent')) r(relation,name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation)
          AND t.tgname=r.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) AS intact''').fetchone()['intact']
    if not intact:raise risk.RiskError('risk_original_mark_guards_missing')
    original=acceptance.original_at(conn,final_id,at,current=current)
    if original is None:raise risk.RiskError('risk_original_current_sell_receipt_required')
    report=original['report']
    row=conn.execute('''SELECT o.*,j.evidence,core.packet AS core_packet,f.prepared,f.diagnostic FROM execution_final_simulation f
        JOIN execution_simulation_attempt m ON m.id=f.measurement_id
        JOIN execution_account_probe core ON core.id=m.probe_id
        JOIN jupiter_request j ON j.id=core.request_id JOIN jupiter_build_operation o ON o.id=j.operation_id
        WHERE f.id=%s''',(final_id,)).fetchone()
    if current and not int(row.get('sender_tip_lamports',0)):
        raise risk.RiskError('risk_original_sender_tip_required')
    if contract not in ('execution_risk_observation_v1','execution_risk_observation_v2') or (current and contract!='execution_risk_observation_v2'):
        raise risk.RiskError('risk_current_mark_observation_v2_required')
    release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(position['release_id'],)).fetchone()
    if release is None:raise risk.RiskError('risk_original_position_release_required')
    release=verify_release(release)
    if (row['wallet']!=wallet or row['mint']!=holding.mint or row['side']!='sell' or int(row['amount'])!=int(holding.units)
        or row['source_hash']!=release['source_hash'] or row['config_hash']!=release['config_hash']):
        raise risk.RiskError('risk_original_full_position_sell_required')
    observed=report['actual_wallet_amounts'];source=observed['input_account']
    fact=event['state']['reconciled']['account_facts'].get(source)
    bank=dict(zip(row['core_packet']['state']['keys'],row['core_packet']['state']['values'],strict=True))
    if (fact is None or fact['mint']!=holding.mint or fact['owner']!=wallet or fact['amount']!=holding.units
        or source not in bank or bank[source] is None or fact['program']!=bank[source]['owner']):
        raise risk.RiskError('risk_original_sell_input_custody_required')
    facts=event['state']['reconciled']['account_facts']
    for token in row['diagnostic']['result']['balance_metadata']['pre_tokens']:
        if token['owner']!=wallet:continue
        address=row['prepared']['resolved_accounts'][token['account_index']]['pubkey'];actual=facts.get(address)
        if actual is None or any(actual[k]!=token[k] for k in ('owner','mint','program')):
            raise risk.RiskError('risk_original_sell_account_custody_required')
    output=facts.get(observed['output_account'])
    if output and int(output['amount'])+int(observed['output_amount'])>2**64-1:
        raise risk.RiskError('risk_original_sell_output_capacity_required')
    costs=report['wallet_operating_costs']
    if int(event['state']['wallet_lamports'])<int(costs['minimum_native_cash_lamports']):
        raise risk.RiskError('risk_executable_mark_native_cash_required')
    if contract=='execution_risk_observation_v2':
        from types import SimpleNamespace
        from peritus.execution.signing import wallet_prestate
        if min(row['core_packet']['anchor_slot'],row['diagnostic']['slot'])<event['state']['reconciled']['to_slot']:
            raise risk.RiskError('risk_original_mark_bank_precedes_wallet')
        wallet_prestate(event['state'],SimpleNamespace(resolved_accounts=row['prepared']['resolved_accounts']),row['diagnostic'])
        tip=int(costs.get('sender_tip_lamports','0'))
        if (tip!=int(row.get('sender_tip_lamports',0)) or not tip
            or int(costs['network_fee_lamports'])+tip>int(release['configuration']['network_fee_lamports'])):
            raise risk.RiskError('risk_original_mark_released_fee_budget')
    spec=release['configuration'];minimum=int(row['evidence']['build']['otherAmountThreshold'])
    if int(observed['input_amount'])!=int(holding.units) or int(observed['output_amount'])<minimum:
        raise risk.RiskError('risk_original_mark_output_bound')
    fee=max(int(costs['network_fee_lamports'])+int(costs.get('sender_tip_lamports','0')),int(spec['network_fee_lamports']))
    friction=(minimum*int(spec['uncertain_friction_bps'])+9999)//10000
    recovered=max(0,minimum-fee-int(costs['unrecovered_setup_lamports'])-friction)
    return holding.model_copy(update={'recovery_lamports':str(recovered),'mark_available_at':original['created_at'].astimezone(timezone.utc),
        'mark_valid_until':accounts.stamp(report['valid_until'])})
