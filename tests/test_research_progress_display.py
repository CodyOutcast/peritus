"""Display the real calendar wait without granting trial or data acceptance."""
from datetime import datetime, timezone, timedelta

import pytest

from peritus.web.research_progress import progress


NOW = datetime(2026, 11, 25, 1, 40, tzinfo=timezone.utc)


def display(*, days=None, fresh=True, worker_age=20, enabled=True, blockers=None, jobs=None, remaining=0):
    dates = days or [f'2026-11-{d:02}' for d in range(9, 20)]+['2026-11-21', '2026-11-22', '2026-11-24']
    readiness = dict(development_data_ready=True, stale=not fresh, development_dates=dates,
        development_begins_at=dates[0]+'T00:00:00+00:00',
        development_ends_at=(datetime.fromisoformat(dates[-1]).replace(tzinfo=timezone.utc)+timedelta(days=1)).isoformat(),
        history_exception={'version':'audited_good_days_v3', 'excluded_dates':{
            '2026-11-20':['discovery_loss_exceeds_one_percent'], '2026-11-23':['discovery_loss_exceeds_one_percent']}})
    return progress(readiness, dict(enabled=enabled, blockers=blockers or []),
        dict(round_id='round', starts_at='2026-11-06T00:00:00+00:00', development_end='2026-11-20T00:00:00+00:00',
             used=10-remaining, maximum_trials=10, remaining=remaining),
        dict(registered_configurations=21, last_completed_at='2026-11-21T02:37:14+00:00'),
        jobs or [{'job_state':'completed'}]*9+[{'job_state':'technical_failure'}],
        dict(updated_at=NOW-timedelta(seconds=worker_age)), NOW)


def test_exhausted_round_explains_real_wait_and_conditional_shanghai_date():
    value=display()
    assert value['new_days']==3 and value['round_jobs']['completed']==9
    assert value['state']=='waiting_for_new_audited_days'
    assert value['earliest_next_round']=='2026-11-29T00:00:00+00:00'
    assert '29 Nov 2026 after 08:00 Shanghai' in value['reason']
    assert 'if each remaining day passes' in value['reason'] and 'checks automatically' in value['reason']
    assert '14 minutes 24 seconds' in value['excluded_dates']['2026-11-20'][0]
    assert value['trading_authorized'] is False


@pytest.mark.parametrize('options,state', [
    ({'fresh':False},'research_status_unavailable'),
    ({'worker_age':151},'research_worker_unavailable'),
    ({'worker_age':-1},'research_worker_unavailable'),
    ({'enabled':False},'research_paused'),
    ({'blockers':['engineering_source_not_approved']},'research_blocked'),
    ({'jobs':[{'job_state':'running'}]},'development_running'),
    ({'jobs':[{'job_state':'queued'}]},'development_queued'),
    ({'remaining':2},'waiting_for_opportunity'),
])
def test_wait_does_not_hide_pause_failure_or_actual_work(options,state):
    assert display(**options)['state']==state


def test_stale_data_cannot_supply_a_forecast_or_accepted_day_count():
    value=display(fresh=False)
    assert value['new_days'] is None and value['earliest_next_round'] is None


@pytest.mark.parametrize('reason,phrase',[
    ('original_input_cache_unavailable','restored from verified storage'),
    ('original_input_copy_headroom_unavailable','local disk space'),
    ('original_input_build_headroom_unavailable','local disk space'),
])
def test_queued_input_wait_explains_actual_blocker_without_promising_a_date(reason,phrase):
    value=progress(dict(development_data_ready=True,stale=False),dict(enabled=True,blockers=[]),{},
        {},[{'job_state':'queued'}],dict(updated_at=NOW,details={'reason':reason}),NOW)
    assert value['state']=='development_input_wait' and phrase in value['reason']
    assert 'no execution attempt' in value['reason'].lower() and 'collection continues' in value['reason'].lower()
    assert value['earliest_next_round'] is None


def test_seven_days_and_seven_day_start_advance_are_both_required():
    # All evidence must be historical relative to this observation.
    from peritus.web.research_progress import progress
    now=NOW+timedelta(days=4)
    dates=[f'2026-11-{d}' for d in range(13,20)]+['2026-11-21','2026-11-22']+[f'2026-11-{d}' for d in range(24,29)]
    value=progress(dict(development_data_ready=True,stale=False,development_dates=dates,
        development_begins_at='2026-11-13T00:00:00+00:00',development_ends_at='2026-11-29T00:00:00+00:00',
        history_exception={'version':'audited_good_days_v3'}),dict(enabled=True,blockers=[]),
        dict(round_id='round',remaining=0,used=10,maximum_trials=10,starts_at='2026-11-06T00:00:00+00:00',
             development_end='2026-11-20T00:00:00+00:00'),{},[],dict(updated_at=now),now)
    assert value['new_days']==7 and value['state']=='next_round_awaiting_admission'
    assert 'before reserving' in value['reason']


@pytest.mark.parametrize('state,phrase',[
    ('validation_data_collecting','development can continue'),
    ('awaiting_passing_development_candidate','financial and robustness'),
    ('validation_ready_to_evaluate','when it is free'),
    ('validation_audit_pending','scheduler checks every minute'),
    ('validation_data_ineligible','14 minutes 24 seconds'),
    ('validation_not_passed','cannot be retuned'),
    ('shadow_readiness','unchanged candidate'),
    ('shadow_tracker','without real trades'),
])
def test_program_status_uses_plain_reasons_and_conditional_test_date(state,phrase):
    from peritus.web.research_progress import describe_program
    p=describe_program({'state':state,'validation_ends_at':'2026-12-01T00:00:00+00:00'})
    assert phrase in p['explanation']
    assert p['earliest_test_display']=='01 Dec 2026 after 08:00 Shanghai'
    assert describe_program(None) is None


def test_shared_historical_quality_explains_threshold_without_relabeling_old_results():
    from peritus.web.research_progress import describe_program
    p=describe_program(dict(state='validation_data_collecting',validation_ends_at='2026-12-01T00:00:00+00:00',
        development_unrecovered_gap_count=55,job_counts=dict(queued=0,running=1,completed=0,technical_failure=0)))
    assert p['development_qualification_coverage']=='per_packet_quality_check'
    assert '55 original development gap records' in p['explanation']
    assert '14 minutes 24 seconds per day' in p['explanation'] and 'same data quality rule' in p['explanation']
    assert 'Older frozen tests keep their original rules and results' in p['explanation']
    value=progress(dict(development_data_ready=True,stale=False),dict(enabled=True,blockers=[]),{},
        {},[],dict(updated_at=NOW),NOW,program_status=p)
    assert value['state']=='development_running' and 'count alone does not block' in value['reason']
    p=describe_program(dict(state='validation_data_collecting',validation_ends_at='2026-12-01T00:00:00+00:00',development_unrecovered_gap_count=0))
    assert p['development_qualification_coverage']=='per_packet_quality_check' and 'Financial gates' in p['development_qualification_reason']


def test_failed_backup_checks_are_exact_and_separate_from_historical_warnings():
    codes=['monitor_backup','monitor_unit_backup_service','monitor_unrecovered_gaps','monitor_overdue_verifications']
    services=[dict(name='collection_monitor',stale=False,details={'checks_failed':codes})]
    issues=[dict(code=c,summary=c+' original summary',action='Inspect original evidence') for c in codes]
    value=progress({},dict(enabled=True,blockers=['monitor_not_healthy']),{}, {},[],None,NOW,services=services,issues=issues)
    assert [c['code'] for c in value['failed_checks']]==codes[:2]
    assert [c['code'] for c in value['historical_warnings']]==codes[2:]
    assert '[monitor_backup]' in value['reason'] and '[monitor_unit_backup_service]' in value['reason']
    assert '[monitor_unrecovered_gaps]' not in value['reason']
    services[0]['stale']=True
    value=progress({},dict(enabled=True,blockers=['monitor_not_healthy']),{}, {},[],None,NOW,services=services,issues=issues)
    assert not value['failed_checks'] and 'unavailable' in value['reason']


def test_full_horizon_exclusions_survive_a_ready_frozen_window_and_status_expiry():
    readiness=dict(development_data_ready=True,stale=False,historical_day_quality=[
        dict(date='2026-11-20',eligible=False,discovery_gap_seconds=1000.5,unknown_or_unsupported_gaps=0,
             reasons=['discovery_loss_exceeds_one_percent']),
        dict(date='2026-11-24',eligible=True,reasons=[])])
    value=progress(readiness,dict(enabled=True,blockers=[]),{}, {},[],dict(updated_at=NOW),NOW)
    assert value['day_quality_available'] and len(value['excluded_day_quality'])==1
    assert value['excluded_day_quality'][0]['discovery_gap_seconds']==1000.5
    readiness['stale']=True
    assert not progress(readiness,{}, {},{},[],None,NOW)['day_quality_available']


def test_an_empty_compute_queue_does_not_claim_that_planning_has_finished():
    program=dict(state='validation_data_collecting',validation_days_ready=6,validation_ends_at='2026-11-30T00:00:00+00:00',
        job_counts=dict(queued=0,running=0,completed=3,technical_failure=0))
    value=progress(dict(development_data_ready=True,stale=False),dict(enabled=True,blockers=[]),{}, {},[],
        dict(updated_at=NOW,details={'reason':'no_worthwhile_admissible_opportunity'}),NOW,program_status=program)
    assert value['state']=='awaiting_experiment_proposal'
    assert 'Planning may continue' in value['reason'] and 'task has finished' not in value['reason']
