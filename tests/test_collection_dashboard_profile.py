from datetime import datetime, timedelta, timezone

import pytest

from peritus.web.collection import collection_snapshot


def stored_collection(age=30):
    now = datetime.now(timezone.utc)
    return dict(as_of=now.isoformat(), control=dict(research_running=False,
        execution_mode='disabled', authorized_capital=0), services=[dict(
        name='collection_integrity', updated_at=now-timedelta(seconds=age),
        state='ready', stale=False, details=dict(development_data_ready=True))],
        strategy_library=dict(variants=[], batches=[]), research_runs=[])


@pytest.mark.parametrize('change', [dict(research_running=True),
    dict(execution_mode='funded'), dict(authorized_capital=1)])
def test_collection_profile_refuses_expanded_authority(change):
    data = stored_collection()
    data['control'].update(change)
    with pytest.raises(RuntimeError, match='zero-capital'):
        collection_snapshot(data)


@pytest.mark.parametrize('age,ready', [(30, True), (301, False), (-1, False)])
def test_collection_profile_preserves_freshness_and_unavailable_financials(age, ready):
    data = collection_snapshot(stored_collection(age))
    assert data['data_readiness']['development_data_ready'] is ready
    assert data['research_control']['can_enable'] is False
    assert data['research_control']['can_pause'] is False
    assert data['research_search']['provider_calls_authorized'] is False
    assert data['research_search']['quota']['used'] == '—'
    account = data['workspace']['account']
    assert account['capital_sol'] == '0'
    for field in ('nav_sol', 'native_sol', 'realized_sol', 'position_count', 'pending_count'):
        assert account[field] is None
    assert account['equity'] == account['trades'] == []
    assert account['risk_available'] is False


def test_status_does_not_duplicate_daily_history_or_native_audit():
    data=stored_collection();now=datetime.now(timezone.utc)
    data['services'][0]['details']['days']=[{'date':'2026-11-01','accepted':False}]
    data['services']+=[dict(name='collection_daily',updated_at=now,state='degraded',details={'days':['original-history']}),
        dict(name='collection_monitor',updated_at=now,state='degraded',details={'headroom':{'disk_free_bytes':123},'host':{'large':'sample'}})]
    result=collection_snapshot(data)
    assert result['data_readiness']['days']==[{'date':'2026-11-01','accepted':False}]
    assert [s['details'] for s in result['services']]==[{},{},{'headroom':{'disk_free_bytes':123}}]
