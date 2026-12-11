"""Small display adapters over published summaries and original observations.

No admission, journal replay, live valuation or new financial authority. Amounts
remain decimal strings; chart coordinates are the only normalized values.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext

from peritus.engine.money import current_report


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and abs(result) < Decimal('1e40') else None
    except (ValueError, InvalidOperation):
        return None


def sol(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    digits = value.removeprefix('-')
    if not digits.isascii() or not digits.isdecimal():
        return None
    with localcontext() as context:
        context.prec = 64
        return format(Decimal(value) / Decimal(10**9), 'f')


def percent(fraction):
    if not isinstance(fraction, dict):
        return None
    loss, peak = number(fraction.get('loss_units')), number(fraction.get('peak_units'))
    if loss is None or peak is None or loss < 0 or peak <= 0:
        return None
    with localcontext() as context:
        context.prec = 64
        return format(loss * 100 / peak, '.2f')


def timestamp(value):
    try:
        result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.astimezone(timezone.utc) if result.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def account(execution, history):
    authority = execution.get('authority') or {}
    wallet, risk = execution.get('wallet') or {}, execution.get('risk') or {}
    projected = wallet.get('projection_present') is True
    risk_projected = risk.get('projection_present') is True
    complete = projected and wallet.get('history_complete') is True and wallet.get('reconciliation_required') is False
    result = {
        'mode': authority.get('mode', 'unavailable'), 'wallet': authority.get('wallet'),
        'release_id': authority.get('release_id'), 'capital_sol': sol(authority.get('capital_lamports')),
        'accounting_complete': complete, 'observed_at': wallet.get('observed_at'),
        'risk_at': risk.get('last_event_at'), 'risk_observed_at': risk.get('observed_at'),
        'native_sol': sol(wallet.get('native_wallet_lamports')) if projected else None,
        'nav_sol': sol(risk.get('nav_lamports')) if risk_projected and risk.get('observed_at') else None,
        'realized_sol': sol(wallet.get('realized_pnl_lamports')) if complete else None,
        'fees_sol': sol(wallet.get('network_fees_lamports')) if projected else None,
        'deposits_sol': sol(wallet.get('deposits_lamports')) if projected else None,
        'withdrawals_sol': sol(wallet.get('withdrawals_lamports')) if projected else None,
        'drawdown_pct': percent(risk.get('drawdown_fraction')) if risk_projected else None,
        'lifetime_drawdown_pct': percent(risk.get('lifetime_maximum_drawdown_fraction')) if risk_projected else None,
        'stops': risk.get('latched_reasons', []) if risk_projected else [],
        'risk_available': risk_projected and risk.get('observed_at') is not None,
        'risk_reconciliation_required': risk.get('reconciliation_required') if risk_projected else None,
        'position_count': wallet.get('position_count') if projected else None,
        'pending_count': wallet.get('pending_count') if projected else None,
        'intent_count': execution.get('nonterminal_intents'),
        'positions': [{**p, 'basis_sol': sol(p.get('basis_lamports')) if p.get('basis_known') is True else None}
                      for p in wallet.get('positions', [])[:10]] if projected else [],
        'equity': [], 'trades': [], 'point_limit': 240, 'trade_limit': 25,
    }
    # Never mix a history payload from another wallet into the account display.
    if not history or history.get('wallet') != result['wallet']:
        return result
    previous = None
    for item in history.get('equity', [])[:240]:
        at, value = timestamp(item.get('at')), sol(item.get('nav_lamports'))
        if at is None or (previous is not None and at < previous):
            result['equity'] = []
            break
        previous = at
        result['equity'].append({
            'at': at.isoformat(), 'nav_sol': value,
            'drawdown_pct': percent(item.get('drawdown_fraction')),
            'usable': value is not None and item.get('observation_complete') is True and item.get('reconciliation_required') is False,
            'event_hash': item.get('event_hash'),
        })
    for item in history.get('trades', [])[:25]:
        result['trades'].append({**item, 'fee_sol': sol(item.get('fee_lamports')),
                                  'native_delta_sol': sol(item.get('native_delta_lamports'))})
    return result


async def strategy_rows(conn, active_release):
    """Pin the champion, then recent configurations; omit raw run summaries."""
    active_hash = (active_release or {}).get('config_hash')
    rows=await (await conn.execute('''SELECT v.id,v.idea_id,v.config_hash,v.config,v.legacy,
        i.title,i.mechanism_key,i.feature_family,i.universe,
        r.id AS latest_run,r.kind,r.state,r.outcome,r.finished_at,
        CASE WHEN r.variant_id=v.id THEN 'candidate' ELSE v.config->>'selection_role' END AS evidence_role,
        CASE WHEN v.legacy THEN 'legacy_research' WHEN r.id IS NULL THEN 'untested'
             WHEN r.state='technical_failure' THEN 'technical_failure' ELSE 'research_only' END AS eligibility
        FROM (SELECT * FROM strategy_variant
          ORDER BY (config_hash IS NOT DISTINCT FROM %s) DESC,created_at DESC,id LIMIT 20) v
        JOIN alpha_idea i ON i.id=v.idea_id
        LEFT JOIN LATERAL(SELECT run.id,run.kind,run.state,run.outcome,run.finished_at,run.variant_id
          FROM research_run run WHERE run.variant_id=v.id OR EXISTS(
            SELECT FROM research_run_reference ref WHERE ref.run_id=run.id AND ref.variant_id=v.id)
          ORDER BY run.created_at DESC LIMIT 1) r ON true
        ORDER BY (v.config_hash IS NOT DISTINCT FROM %s) DESC,v.created_at DESC,v.id''',
        (active_hash, active_hash))).fetchall()
    jobs=(await (await conn.execute('SELECT research_strategy_jobs(%s::uuid[]) AS value',
        ([r['id'] for r in rows],))).fetchone())['value']
    for row in rows:
        job=next((j for j in jobs if j['variant_id']==str(row['id'])),{})
        row.update({k:v for k,v in job.items() if k!='variant_id'})
        if job.get('job_state') in ('technical_failure','queued','running'):row['eligibility']=job['job_state']
    return rows


def strategies(variants, published, execution, active_release=None):
    """Statistics only from published matching config/source, never raw summary."""
    records = published['records']
    active = execution.get('authority', {}).get('release_id')
    result = []
    for item in variants:
        config_hash = item['config_hash']
        development = next((r for r in records['development'] if r['id'] == str(item.get('latest_run'))
                            and r['config_hash'] == config_hash), None)
        # An independent reference book must not borrow the candidate's stats.
        metrics = current_report(development['summary'].get('replay', {})) if development and item.get('evidence_role') == 'candidate' else {}
        digest=next((d for d in published.get('learning',[]) if d['run_id']==str(item.get('latest_run'))),None)
        role=item.get('evidence_role') or item['config'].get('selection_role') or 'candidate'
        book=(digest or {}).get('books',{}).get(role,{})
        if digest:
            metrics=current_report(book.get('metrics',{})) if (book.get('config_hash')==config_hash
                and book.get('variant_id')==str(item['id'])) else {}
        title=(digest or {}).get('hypothesis') or {}
        feature=item['config'].get('feature','unknown').replace('_',' ').capitalize()
        display_title=title.get('title') or feature
        if role!='candidate':display_title+=' · '+role.replace('_',' ')
        if item['eligibility']=='technical_failure':evidence_state='technical_failure';reason='Computation failed before a new result was published.'
        elif item['eligibility'] in ('queued','running'):evidence_state=item['eligibility'];reason='Original computation is '+item['eligibility']+'.'
        elif item.get('kind')=='factor_screen':
            edge=(digest or {}).get('edge_diagnostic')
            evidence_state='edge_diagnostic' if edge else 'factor_diagnostic'
            reason=('Independent fixed-reservation SOL diagnostic; '+('supports a matching study' if edge['screen_supports_portfolio_study'] else 'does not support a portfolio study')+'; no portfolio statistics.'
                if edge else 'Gross factor diagnostic; trading statistics do not apply.')
        elif digest and metrics.get('trade_statistics',{}).get('n')==0:
            evidence_state='no_trades';reason='Zero completed trades; evidence is insufficient.'
            decisions=((digest.get('sample') or {}).get('decision_counts') or {})
            if decisions.get('reason_insufficient_causal_depth_pairs'):reason='No matched cohorts met the frozen rules; zero completed trades.'
        elif metrics:evidence_state='published';reason='Original published development book; '+str(item.get('outcome') or 'research only').replace('_',' ')+'.'
        elif item.get('latest_run'):evidence_state='evidence_unavailable';reason='Matching published book statistics are unavailable.'
        else:evidence_state='untested';reason='No completed result is published.'
        if item['eligibility']=='technical_failure' and metrics:
            reason='Latest job failed; displayed statistics belong to the prior published run.'
        qualification = next((r for r in records['qualification'] if r['config_hash'] == config_hash), None)
        releases = ([active_release] if active_release and str(active_release['id']) == str(active) else []) + records['release']
        release = next((r for r in releases if r['config_hash'] == config_hash and str(r['id']) == str(active)), None)
        release = release or next((r for r in releases if r['config_hash'] == config_hash), None)
        status = 'active' if release and str(release['id']) == str(active) else 'release_proposed' if release else (
            'qualified' if qualification and qualification['outcome'] == 'qualified_for_proposal' else item['eligibility'])
        stats = metrics.get('trade_statistics', {})
        result.append({
            'id': str(item['id']), 'title': display_title, 'registry_title':item['title'],'family': item['feature_family'],
            'role':role,'hypothesis_id':title.get('note_id'),'experiment_id':(digest or {}).get('run_id'),
            'evidence_state':evidence_state,'evidence_reason':reason,'job_id':str(item['job_id']) if item.get('job_id') else None,
            'job_error':item.get('error_code'),'job_attempt':item.get('attempt'),
            'status': status, 'config_hash': config_hash, 'config': item['config'],
            'run_id': str(item['latest_run']) if item.get('latest_run') else None,
            'net_pnl': metrics.get('modeled_net_pnl_account'), 'currency': metrics.get('account_currency'),
            'sqn': stats.get('sqn'), 'trades': stats.get('n'),
            'drawdown_bps': metrics.get('maximum_drawdown_bps'),
            'edge_diagnostic':(digest or {}).get('edge_diagnostic'),
            'costs': metrics.get('costs_account', {}),
            'source_hash':digest.get('source_hash') if digest else development.get('source_hash') if development else None,
            'qualification_id': str(qualification['id']) if qualification else None,
            'release_id': str(release['id']) if release else None,
            'qualification_outcome': qualification.get('outcome') if qualification else None,
        })
    group_order={}
    for index,item in enumerate(result):group_order.setdefault(item['experiment_id'] or item['id'],index)
    roles={'candidate':0,'matched_depth_deficit':1,'simple_momentum':2,'uniform_top_n':3,
        'shorter_lookback':4,'longer_lookback':5}
    return sorted(result,key=lambda item:(item['status']!='active',group_order[item['experiment_id'] or item['id']],
        roles.get(item['role'],6)))
