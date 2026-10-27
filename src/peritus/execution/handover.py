"""Owner-only weekly flat-account adoption using original full-library evidence.

No model costs, new book, provider/key I/O, capital change or automatic activation.
"""
from datetime import timedelta,timezone
from decimal import Decimal,localcontext,ROUND_CEILING
import uuid

from peritus.execution import activation,wallet_risk as risk
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.research import releases,revalidation
from peritus.research.policy import load_policy
from peritus.research.selection import choose
from peritus.research.files import canonical


def weekly(at):return at.weekday()==0 and (at.hour,at.minute)>=(3,20)


def switching_cost(nav,old,new):
    """Conservative full rotation allowance from frozen cash/risk/cost rules.

    Even after actual flat reconciliation, retain an unwind allowance instead
    of treating that sunk leg or future entry as free. Quotes remain mandatory
    for actual execution; this allowance never declares executable prices.
    """
    if type(nav) is not int or nav<=0:raise ValueError('handover_positive_original_NAV_required')
    def leg(spec,bps):
        budget=nav*spec['token_allocation_bps']//10000
        friction=(budget*(bps+spec['uncertain_friction_bps'])+9999)//10000
        return friction+spec['top_n']*(spec['network_fee_lamports']+spec['account_rent_lamports'])
    unwind=leg(old,300);entry=leg(new,150)
    with localcontext() as context:
        context.prec=64;context.rounding=ROUND_CEILING
        cost=Decimal(unwind+entry)/Decimal(nav)
    return {'version':'frozen_full_rotation_cost_v1','basis_lamports':str(nav),
        'unwind_allowance_lamports':str(unwind),'entry_allowance_lamports':str(entry),
        'total_lamports':str(unwind+entry),'switching_cost_return':str(cost)}


def scope(conn,dsn,wallet,config):
    from peritus.operations.execution_control import owner
    owner(conn);root=activation.ActivationStore.root(conn,lock=True)
    if (root['execution_wallet']!=wallet or root['execution_release_id'] is None
        or root['execution_mode'] not in ('disabled','shadow','reduce_only','halted')):
        raise ValueError('handover_restrict_original_champion_first')
    envelope=activation.Envelope.model_validate_json(canonical(root['execution_envelope']))
    if root['execution_engineering_hash']!=activation.engineering_identity(config.parent) or envelope.engineering_hash!=root['execution_engineering_hash']:
        raise ValueError('handover_current_owner_source_required')
    row,state=RiskStore(dsn).load(conn,wallet)
    row,state=RiskStore(dsn).value_in_transaction(conn,row,state)
    book,balances=LedgerStore(dsn).load(conn,wallet)
    at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
    o=risk.observation(state['observation']) if state['observation'] else None
    if (o is None or o.version!='execution_risk_observation_v2' or not o.complete or o.ledger_head_hash!=book['head_hash']
        or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
        or state['reconciliation_required'] or not balances['history_complete'] or balances['reconciliation_required']
        or balances['pending'] or any(int(p['units']) for p in balances['positions'].values()) or o.pending or o.holdings
        or any(e['outcome']=='unresolved' for e in state['submissions']) or RiskStore.missing_original(conn,wallet)
        or conn.execute("SELECT 1 FROM execution_intent WHERE wallet=%s AND phase NOT IN ('finalized','cancelled')",(wallet,)).fetchone()
        or int(o.cash_lamports)<=0):raise ValueError('handover_fresh_flat_original_wallet_required')
    old,_=activation.release(conn,root['execution_release_id'],envelope)
    return root,envelope,row,state,book,o,old,at


def selection(conn,root,envelope,row,state,book,o,old,at,config):
    policy=load_policy(config)
    library=revalidation.library_projection(conn.execute(revalidation.LIBRARY_SQL,(revalidation.latest_end(at),)).fetchall(),policy,at)
    if not library or any(not item['job_terminal'] for item in library):raise ValueError('handover_full_library_terminal_results_required')
    costs={};proofs={};references=[]
    for item in library:
        identity=item['release_id']
        references.append({'release_id':identity,'eligible':item['eligible'],
            'assessment_hash':digest(item['assessment']) if item['assessment'] else None,
            'reasons':item['reasons'],'job_terminal':item['job_terminal']})
        if item['eligible']:
            current=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(uuid.UUID(identity),)).fetchone();releases.verify(current)
            # Rederive every qualifying assessment from its complete original
            # report/spec, including the incumbent and all challengers.
            original=activation.daily(conn,uuid.UUID(identity),at)
            proof=switching_cost(int(o.cash_lamports),old['manifest']['configuration'],current['manifest']['configuration'])
            proofs[identity]={'daily':original,'cost':proof,'release_hash':current['manifest_hash']}
            costs[identity]=proof['switching_cost_return']
    incumbent=str(root['execution_release_id']);current=next((item for item in library if item['release_id']==incumbent),None)
    # A failed incumbent's new entries already stopped. After actual flattening,
    # the weekly owner may select fresh rules; a stale failure is not a usable
    # score for the incumbent-relative challenger hurdle.
    compared=incumbent if current and current['eligible'] else None
    candidates,missing=revalidation.selection_candidates(library,policy,switching_costs=costs)
    if missing:raise ValueError('handover_original_switching_costs_required')
    decision=choose(candidates,compared,at,policy,weekly_review=weekly(at))
    week=(at-timedelta(days=at.weekday())).replace(hour=0,minute=0,second=0,microsecond=0)
    consumed=conn.execute("SELECT id FROM execution_control_event WHERE wallet=%s AND command->>'action'='adopt_release' AND created_at>=%s AND created_at<%s",
        (root['execution_wallet'],week,week+timedelta(days=7))).fetchone()
    packet={'version':'owner_weekly_selection_v1','wallet':root['execution_wallet'],
        'control_head_hash':root['execution_head_hash'],'revision':root['execution_revision'],
        'wallet_head_hash':book['head_hash'],'risk_head_hash':row['head_hash'],
        'incumbent':incumbent,'compared_incumbent':compared,'period_end':revalidation.latest_end(at).isoformat(),
        'week_start':week.date().isoformat(),'adopted_this_week':str(consumed['id']) if consumed else None,
        'policy_hash':policy.digest,'library':references,'originals':proofs,'decision':decision,
        'trading_authorized':False}
    if len(canonical(packet))>56000:raise ValueError('handover_full_library_receipt_bound')
    return packet


def original_adoption(conn,event):
    """Historical receipt read, never renewed eligibility or financial authority."""
    request=risk.AdoptionRequest.model_validate_json(canonical(event['command']['owner_request']))
    c=conn.execute('SELECT * FROM execution_control_event WHERE id=%s',(request.id,)).fetchone()
    if c is None:raise ValueError('handover_original_owner_event_required')
    body={k:(str(c[k]) if k=='id' else c[k]) for k in ('id','wallet','revision','previous_hash','command','evidence','state')}
    evidence=c['evidence'];packet=evidence.get('selection')
    if (canonical(body).decode()!=c['canonical_event'] or digest(body)!=c['event_hash']
        or c['command']!=request.model_dump(mode='json') or c['wallet']!=event['wallet']
        or c['revision']!=request.expected_revision+1 or c['state']['mode'] not in ('disabled','shadow','reduce_only','halted')
        or c['state']['release_id']!=str(request.release_id) or c['state']['engineering_hash']!=request.engineering_hash
        or evidence.get('risk_event_id')!=str(event['id']) or evidence.get('risk_head_hash')!=event['event_hash']
        or packet is None or digest(packet)!=request.selection_hash
        or packet['risk_head_hash']!=event['previous_hash'] or packet['wallet_head_hash']!=request.wallet_head_hash
        or request.risk_head_hash!=event['previous_hash'] or request.wallet!=event['wallet']
        or packet['wallet']!=event['wallet'] or packet['control_head_hash']!=c['previous_hash']
        or packet['revision']!=request.expected_revision or c['created_at']<event['at']
        or packet['decision'].get('candidate')!=str(request.release_id)
        or packet['decision'].get('action') not in ('propose_switch','propose_first')):
        raise ValueError('handover_original_owner_selection_changed')
    release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(request.release_id,)).fetchone();releases.verify(release)
    envelope=activation.Envelope.model_validate_json(canonical(c['state']['envelope']))
    if (envelope.releases.get(request.release_id)!=release['manifest_hash']
        or activation.effective_policy(release['manifest']['configuration'],envelope).model_dump(mode='json')!=event['command']['policy']):
        raise ValueError('handover_original_adopted_release_policy_changed')
    at=event['at'].astimezone(timezone.utc);policy=load_policy()
    if (packet['policy_hash']!=policy.digest or not weekly(at) or packet['adopted_this_week'] is not None
        or packet['period_end']!=revalidation.latest_end(at).isoformat()
        or packet['week_start']!=(at-timedelta(days=at.weekday())).date().isoformat()):
        raise ValueError('handover_original_week_policy_changed')
    if len({item['release_id'] for item in packet['library']})!=len(packet['library']):raise ValueError('handover_original_library_identity_changed')
    previous=conn.execute('SELECT state FROM execution_risk_event WHERE wallet=%s AND sequence=%s',
        (event['wallet'],event['sequence']-1)).fetchone()
    if previous is None:raise ValueError('handover_original_risk_predecessor_required')
    o=risk.observation(previous['state']['observation']);nav=int(o.cash_lamports)
    if o.ledger_head_hash!=request.wallet_head_hash or o.holdings or o.pending:raise ValueError('handover_original_flat_predecessor_required')
    old=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(uuid.UUID(packet['incumbent']),)).fetchone();releases.verify(old)
    eligible={item['release_id'] for item in packet['library'] if item['eligible']};library=[];costs={}
    if eligible!=set(packet['originals']) or not all(item['job_terminal'] for item in packet['library']):
        raise ValueError('handover_original_complete_library_required')
    for identity,value in packet['originals'].items():
        selected=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(uuid.UUID(identity),)).fetchone();releases.verify(selected)
        cost=switching_cost(nav,old['manifest']['configuration'],selected['manifest']['configuration'])
        if (selected['manifest_hash']!=value['release_hash'] or cost!=value['cost']
            or activation.daily(conn,uuid.UUID(identity),at)!=value['daily']):
            raise ValueError('handover_original_daily_assessment_changed')
        assessment=conn.execute('SELECT * FROM strategy_revalidation WHERE job_id=%s',(uuid.UUID(value['daily']['job_id']),)).fetchone()
        item=next(item for item in packet['library'] if item['release_id']==identity)
        if item['assessment_hash']!=assessment['assessment_hash']:raise ValueError('handover_original_library_assessment_changed')
        library.append({'release_id':identity,'eligible':True,'assessment':assessment['assessment'],
            'checked_at':assessment['created_at'],'ends_at':assessment['ends_at']})
        costs[identity]=cost['switching_cost_return']
    compared=packet['incumbent'] if packet['incumbent'] in eligible else None
    candidates,missing=revalidation.selection_candidates(library,policy,switching_costs=costs)
    if (missing or packet['compared_incumbent']!=compared
        or choose(candidates,compared,at,policy,weekly_review=True)!=packet['decision']):
        raise ValueError('handover_original_full_library_selection_changed')


def execute(dsn,request,config):
    from peritus.operations.execution_control import owner
    refusal=None;result=None
    with RiskStore(dsn).transaction(request.wallet) as conn:
        owner(conn)
        if isinstance(request,risk.AdoptionRequest):
            prior=activation.ActivationStore.old(conn,request.id,request.model_dump(mode='json'))
            if prior:
                event=conn.execute('SELECT * FROM execution_risk_event WHERE id=%s',
                    (uuid.uuid5(request.id,'adopt-policy'),)).fetchone()
                if event is None:raise ValueError('handover_original_policy_event_required')
                original_adoption(conn,event);return prior
        try:
            root,envelope,row,state,book,o,old,at=scope(conn,dsn,request.wallet,config)
            packet=selection(conn,root,envelope,row,state,book,o,old,at,config)
            result={'selection':packet,'selection_hash':digest(packet),'as_of':at.isoformat(),
                'signing_authorized':False,'submission_authorized':False}
            if isinstance(request,risk.AdoptionRequest):
                if packet['adopted_this_week'] is not None:raise ValueError('handover_weekly_adoption_allowance_consumed')
                if (not weekly(at) or root['execution_revision']!=request.expected_revision
                    or book['head_hash']!=request.wallet_head_hash or row['head_hash']!=request.risk_head_hash
                    or digest(packet)!=request.selection_hash):raise ValueError('handover_week_revision_or_original_selection_changed')
                if packet['decision']['action'] not in ('propose_switch','propose_first') or packet['decision']['candidate']!=str(request.release_id):
                    raise ValueError('handover_full_library_selected_challenger_required')
                if request.release_id==root['execution_release_id']:raise ValueError('handover_new_champion_required')
                selected,adopted=activation.release(conn,request.release_id,envelope)
                receipt=RiskStore(dsn).write(conn,row,state,uuid.uuid5(request.id,'adopt-policy'),
                    {'kind':'adopt_policy','policy':adopted.model_dump(mode='json'),
                        'previous_policy_hash':digest(risk.policy_value(row['manifest'],state)),
                        'owner_request':request.model_dump(mode='json')},operator=True,at=at)
                value=activation.ActivationStore.state(root)|{'release_id':str(request.release_id)}
                result=activation.ActivationStore.append(conn,root,request.id,request.model_dump(mode='json'),value,
                    {'selection':packet,'risk_event_id':receipt['event_id'],'risk_head_hash':receipt['head_hash'],
                        'release_hash':selected['manifest_hash']})
        except ValueError as exc:refusal=exc
    if refusal:raise refusal
    return result
