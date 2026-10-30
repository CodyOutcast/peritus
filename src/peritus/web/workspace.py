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
    return await (await conn.execute('''SELECT v.id,v.idea_id,v.config_hash,v.config,v.legacy,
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
        qualification = next((r for r in records['qualification'] if r['config_hash'] == config_hash), None)
        releases = ([active_release] if active_release and str(active_release['id']) == str(active) else []) + records['release']
        release = next((r for r in releases if r['config_hash'] == config_hash and str(r['id']) == str(active)), None)
        release = release or next((r for r in releases if r['config_hash'] == config_hash), None)
        status = 'active' if release and str(release['id']) == str(active) else 'release_proposed' if release else (
            'qualified' if qualification and qualification['outcome'] == 'qualified_for_proposal' else item['eligibility'])
        stats = metrics.get('trade_statistics', {})
        result.append({
            'id': str(item['id']), 'title': item['title'], 'family': item['feature_family'],
            'status': status, 'config_hash': config_hash, 'config': item['config'],
            'run_id': str(item['latest_run']) if item.get('latest_run') else None,
            'net_pnl': metrics.get('modeled_net_pnl_account'), 'currency': metrics.get('account_currency'),
            'sqn': stats.get('sqn'), 'trades': stats.get('n'),
            'drawdown_bps': metrics.get('maximum_drawdown_bps'),
            'costs': metrics.get('costs_account', {}),
            'source_hash': development.get('source_hash') if development else None,
            'qualification_id': str(qualification['id']) if qualification else None,
            'release_id': str(release['id']) if release else None,
            'qualification_outcome': qualification.get('outcome') if qualification else None,
        })
    return result
