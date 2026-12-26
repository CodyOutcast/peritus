"""Bounded display of original results. Never decides financial admission.

The database publishes compact copies atomically with their immutable parents;
status/page requests do not open packets, audit data, replay books or run work.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext

from peritus.engine.money import current_report


def stamp(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))


def equity_curve(metrics):
    """At most 31 recorded daily closes; no interpolation or ledger calculation."""
    daily=metrics.get('daily',[])
    if len(daily)<2 or len(daily)>31:return None
    try:
        dates=[datetime.strptime(p['utc_date'],'%Y-%m-%d').date() for p in daily]
        values=[Decimal(p['closing_nav_account']) for p in daily]
        if any(a>=b for a,b in zip(dates,dates[1:])) or not all(v.is_finite() and abs(v)<Decimal('1e40') for v in values):return None
        with localcontext() as context:
            context.prec=64
            low,high=min(values),max(values);span=high-low
            points=' '.join(f'{Decimal((day-dates[0]).days)*600/(dates[-1]-dates[0]).days:.2f},{(high-value)*100/span if span else Decimal(50):.2f}'
                for day,value in zip(dates,values))
        return {'points':points,'minimum':str(low),'maximum':str(high),'first_date':dates[0].isoformat(),'last_date':dates[-1].isoformat()}
    except (ValueError,TypeError,KeyError,InvalidOperation):return None


def wallet_performance(execution):
    """Display recorded accounting; never quote/revalue the current wallet."""
    if not execution or not execution.get('authority',{}).get('release_id'):return None
    wallet=execution.get('wallet');risk=execution.get('risk') or {}
    if not wallet or wallet.get('projection_present') is not True:return None
    def sol(raw,*,signed=False):
        if (not isinstance(raw,str) or not raw.isascii() or len(raw)>40
            or not (raw[1:] if signed and raw.startswith('-') else raw).isdecimal()):return None
        with localcontext() as context:
            context.prec=64
            return format(Decimal(raw)/Decimal(10**9),'f')
    return {'scope':'recorded_actual_wallet_ledger','wallet':execution['authority']['wallet'],
        'release_id':execution['authority']['release_id'],'observed_at':wallet.get('observed_at'),
        'head_hash':wallet['head_hash'],'sequence':wallet['sequence'],
        'accounting_complete':wallet.get('history_complete') is True and wallet.get('reconciliation_required') is False,
        'realized_pnl_sol':sol(wallet.get('realized_pnl_lamports'),signed=True),
        'network_fees_sol':sol(wallet.get('network_fees_lamports')),
        'native_wallet_sol':sol(wallet.get('native_wallet_lamports')),
        'deposits_sol':sol(wallet.get('deposits_lamports')),'withdrawals_sol':sol(wallet.get('withdrawals_lamports')),
        'positions':wallet['positions'],'position_count':wallet['position_count'],'pending_count':wallet['pending_count'],
        'recorded_nav_sol':sol(risk.get('nav_lamports')) if risk.get('projection_present') is True else None,
        'risk_observed_at':risk.get('observed_at'),'drawdown_fraction':risk.get('drawdown_fraction'),
        'lifetime_maximum_drawdown_fraction':risk.get('lifetime_maximum_drawdown_fraction'),
        'current_executable_value_available':False,'signing_authorized':False,'submission_authorized':False}


def performance(published,execution=None):
    records=published['records']
    historical=None
    for item in records['development']:
        if item['run_kind']!='portfolio_replay':continue
        metrics=current_report(item['summary'].get('replay',{}))
        if metrics.get('modeled_net_pnl_account') is not None:
            historical={'id':item['id'],'as_of':item['recorded_at'],'source_hash':item['source_hash'],
                'config_hash':item['config_hash'],'outcome':item['outcome'],'metrics':metrics,'curve':equity_curve(metrics)}
            break
    shadow=next(iter(records['shadow']),None)
    if shadow:
        # Raw integer lamports and decimal strings stay exact; binary floating
        # point must not turn large balances into plausible rounded amounts.
        shadow={**shadow,'wallet_sol':{}}
        for name,raw in shadow.get('wallet',{}).items():
            if not name.endswith('_lamports'):continue
            try:
                if not isinstance(raw,str) or not raw.lstrip('-').isdigit() or len(raw)>40:continue
                with localcontext() as context:
                    context.prec=64
                    shadow['wallet_sol'][name.removesuffix('_lamports')]=format(Decimal(raw)/Decimal(10**9),'f')
            except InvalidOperation:continue
    return {'historical':historical,'shadow':shadow,'funded':wallet_performance(execution)}


def lifecycle(batches,finalists,published,readiness,enabled,now):
    """Operational stages from reservations/releases, not inferred profitability."""
    result=[];records={kind:published.get('batch_records',[])+rows for kind,rows in published['records'].items()}
    records={kind:[r for r in rows if r['kind']==kind] for kind,rows in records.items()}
    for batch in batches:
        batch_id=str(batch['id'])
        state='development';reason='Complete development and freeze a candidate before future validation.'
        validation=next((c for c in finalists if str(c['batch_id'])==batch_id and c['stage']=='validation'),None)
        finalist=next((c for c in finalists if str(c['batch_id'])==batch_id and c['stage']=='holdout'),None)
        evaluation=next((e for e in records['evaluation'] if str(e['batch_id'])==batch_id and e['stage']=='validation'),None)
        if batch['calendar_version']=='fixed_v1':
            state='historical_calendar';reason='Original fixed calendar retained; new work uses prospective reservations.'
        elif validation:
            if validation['abandoned_at']:
                state='validation_abandoned';reason='The abandoned dates remain permanently consumed.'
            elif evaluation:
                if (evaluation.get('numeric_gate',{}).get('outcome')=='passed'
                    and evaluation['numeric_gate'].get('numeric_pass') is True and evaluation['outcome']=='exploratory_only'):
                    state='shadow_ready' if batch.get('program_id') else 'calibration'
                    reason=('Historical out-of-sample passed. The unchanged frozen candidate proceeds to three future live quote-shadow days after shadow readiness checks.'
                        if batch.get('program_id') else 'Calibrate on the original 14 development and 7 validation days, excluding the gap.')
                else:
                    state='validation_not_passed';reason='Original validation evidence is missing or failed a fixed gate.'
            elif now<stamp(validation['begins_at']):
                state='validation_scheduled';reason='Configuration frozen; wait for the actual untouched UTC window.'
            elif now<stamp(validation['ends_at']):
                state='validation_collecting';reason='Reserved validation is still sealed; no financial result is available.'
            else:
                state='validation_publication_pending';reason='The period elapsed; no original evaluation has been released.'
        if batch['calendar_version']!='fixed_v1' and finalist:
            book=next((s for s in records['shadow'] if str(s['finalist_id'])==str(finalist['id'])),None)
            assessment=next((q for q in records['qualification'] if str(q['finalist_id'])==str(finalist['id'])),None)
            release=next((r for r in records['release'] if assessment and str(r['book_id'])==str(assessment['id'])),None)
            if finalist['abandoned_at']:
                state='shadow_abandoned';reason='The abandoned shadow dates remain permanently consumed.'
            elif release:
                state='release_proposed';reason='Original eligible release recorded; separate activation and capital authorization are required.'
            elif assessment:
                state='qualification_'+assessment['outcome']
                reason=', '.join(assessment.get('missing_reasons',[])+assessment.get('failed_reasons',[])) or 'Original qualification recorded; release publication is pending.'
            elif book:
                state='qualification_pending';reason='Published shadow is modeled evidence; original qualification is pending.'
            elif not finalist.get('armed_at'):
                state='shadow_not_armed' if now<stamp(finalist['begins_at']) else 'shadow_start_missed'
                reason='A shadow book must be armed before its future window; elapsed dates cannot be backdated.'
            elif now<stamp(finalist['begins_at']):
                state='shadow_scheduled';reason='Book armed; the full future UTC window has not begun.'
            elif now<stamp(finalist['ends_at']):
                state='shadow_collecting';reason='The reserved window is open; worker health is reported separately. Its financial report remains sealed until original publication.'
            else:
                state='shadow_publication_pending';reason='The full window elapsed; its original shadow report is not published.'
        result.append({'batch_id':batch_id,'state':state,'reason':reason,'research_paused':not enabled,
            'trading_authorized':False})
    if not result:
        result.append({'batch_id':None,'state':'development_ready' if readiness['development_data_ready'] else 'waiting_for_data',
            'reason':'Register development after deliberate source-approved enablement.' if readiness['development_data_ready']
                else 'Fourteen usable, audited development days are required.',
            'research_paused':not enabled,'trading_authorized':False})
    return result


def contribution_sensitivity(summary):
    """Descriptive subtraction on the published path only. Never refit or replay."""
    edge=summary.get('screen',{}).get('edge_diagnostic')
    try:
        if edge:
            candidate=edge['roles']['candidate']
            daily=candidate['daily']
            if (not edge.get('original_coverage_complete') or candidate.get('complete_net_return') is None
                    or len(daily)!=candidate['observed_utc_days'] or len(daily)!=14):
                return None
            if any(not d.get('observed') or d.get('exit_unavailable') or d.get('right_censored') for d in daily.values()):
                return None
            days={k:Decimal(v['net_pnl_lamports'])/10**9 for k,v in daily.items()}
        else:
            book=summary.get('replay') or summary['study']['cases']['baseline']['books']['candidate']['summary']
            if book.get('account_currency')!='SOL':return None
            rows=book['attribution']['boundary_days']
            if any(d.get('capture_complete') is not True for d in rows):return None
            days={d['utc_date']:Decimal(d['change_account']) for d in rows}
            if len(days)!=len(rows):return None
        if not 2<=len(days)<=31 or any(not x.is_finite() or abs(x)>=10**20 for x in days.values()):return None
        for day in days:datetime.strptime(day,'%Y-%m-%d')
        with localcontext() as ctx:
            ctx.prec=48
            total=sum(days.values())
            best=max(days,key=days.get)
            return {'days':len(days),'best_day':best,'best':format(days[best],'f'),'total':format(total,'f'),
                'low':format(total-days[best],'f'),'high':format(total-min(days.values()),'f')}
    except (KeyError,AttributeError,TypeError,ValueError,InvalidOperation):
        return None
