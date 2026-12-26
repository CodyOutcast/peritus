"""Display compatibility for the installed collection-only schema.

No queries, activation or synthetic financial evidence. The installed app keeps
its existing authenticated reads; this adapter supplies explicit unavailable
states for subsystems that have not been deployed.
"""
from datetime import datetime


def collection_snapshot(data):
    control = data['control']
    # Refuse use as a fallback for a research/funded deployment.
    if control['research_running'] or control['execution_mode'] != 'disabled' or control['authorized_capital'] != 0:
        raise RuntimeError('Collection dashboard requires paused research and disabled zero-capital execution')
    reason = 'Research services are not deployed. Collection continues; research requires a separately reviewed rollout and manual enablement.'
    data['deployment'] = {'profile': 'collection_only', 'dashboard_version': '2026-10-30',
                          'research_available': False, 'account_available': False}
    data['research_control'] = dict(enabled=False, can_enable=False, can_pause=False,
        revision='unavailable', runtime_source_hash='unavailable', approved_source_hash=None,
        auditor_hash='unavailable', blockers=['research_services_not_deployed'])
    data['research_round'] = dict(used='—', maximum_trials=10, families=[], round_id=None)
    data['research_search'] = dict(quota=dict(used='—', day='unavailable', resets_at='unavailable'),
        charge_contract_reviewed=False, dispatch_allowed=False,max_depth=None,billing_policy=None,provider_calls_authorized=False)
    data['research_discovery'] = None
    data['published'] = dict(qualified=0, release_eligible=0, sessions=[],
        records={kind: [] for kind in ('development', 'qualification', 'release')})
    data['lifecycle'] = [dict(state='research_not_deployed', reason=reason, batch_id=None,
                              research_paused=True, trading_authorized=False)]
    data['phase'] = reason
    readiness = dict(state='unavailable', stale=True, accepted_dates=[], development_dates=[],
                     days=[], development_data_ready=False, research_enabled=False, trading_authorized=False)
    now = datetime.fromisoformat(data['as_of'])
    for service in data['services']:
        if service['name'] in ('collection_integrity', 'collection_monitor'):
            age = (now - service['updated_at']).total_seconds()
            service['stale'] = not 0 <= age <= (300 if service['name'] == 'collection_integrity' else 150)
        if service['name'] == 'collection_integrity':
            readiness.update(service['details'], state=service['state'], stale=service['stale'])
            if service['stale'] or service['state'] != 'ready':
                readiness['development_data_ready'] = False
    readiness.update(research_enabled=False, trading_authorized=False)
    data['data_readiness'] = readiness
    data['execution'] = dict(as_of=data['as_of'], authority=dict(mode='disabled', capital_lamports='0',
        wallet=None, release_id=None, revision='unavailable', engineering_hash=None),
        wallet=None, risk=None, monitor=None, daily=None, nonterminal_intents=None)
    account = {name: None for name in ('wallet', 'release_id', 'observed_at', 'risk_at', 'risk_observed_at',
        'native_sol', 'nav_sol', 'realized_sol', 'fees_sol', 'deposits_sol', 'withdrawals_sol',
        'drawdown_pct', 'lifetime_drawdown_pct', 'risk_reconciliation_required', 'position_count',
        'pending_count', 'intent_count')}
    account.update(mode='disabled', capital_sol='0', accounting_complete=False, risk_available=False,
                   stops=[], positions=[], equity=[], trades=[], point_limit=240, trade_limit=25)
    variants = []
    for item in data['strategy_library']['variants']:
        variants.append(dict(id=str(item['id']), title=item['title'], family=item['feature_family'],
            status=item['eligibility'], config_hash=item['config_hash'], config=item['config'],
            run_id=str(item['latest_run']) if item.get('latest_run') else None,
            net_pnl=None, currency=None, sqn=None, trades=None, drawdown_bps=None, costs={},
            source_hash=None, qualification_id=None, release_id=None, qualification_outcome=None))
    data['workspace'] = dict(account=account, strategies=variants)
    data['strategy_library']['finalists'] = []
    for batch in data['strategy_library']['batches']:
        batch.update(calendar_version='fixed_v1', validation_begins_at=batch['development_end'],
                     validation_frozen_at=None)
    for run in data['research_runs']:
        run['summary_available'] = run['state'] == 'completed'
    data['evaluations'] = []
    # Daily history has its own authenticated endpoint. Do not download it again
    # on every status poll, or duplicate the native audit already exposed above.
    for service in data['services']:
        details=service.get('details') or {}
        service['details']={}
        if service['name']=='collection_monitor':
            if 'headroom' in details:service['details']['headroom']=details['headroom']
            backlog=details.get('health',{}).get('verification_backlog')
            if backlog:service['details']['health']={'verification_backlog':backlog}
    return data
