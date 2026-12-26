"""Read-only research progress; forecasts never grant admission or trials."""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from peritus.research.admission import DevelopmentNotReady, development_window
from peritus.web.workspace import timestamp


EXCLUSIONS = {
    'discovery_loss_exceeds_one_percent': 'Discovery feed disconnected for more than 14 minutes 24 seconds in the day',
    'native_snapshot_or_archive_incomplete': 'Minute observations, their integrity checks or verified archive are incomplete',
    'unsupported_or_open_gap': 'An unresolved or still-open collection gap prevents acceptance',
}

PROGRAM_EXPLANATIONS = {
    'validation_data_collecting': 'Collecting the protected test period. The test can run after all seven days close and pass their data checks; development can continue meanwhile.',
    'validation_days_ready_to_seal': 'Seven eligible historical test days are ready. The serial worker will seal these dates before selecting a development winner.',
    'awaiting_passing_development_candidate': 'All seven test days are ready. Waiting for a development candidate to pass the original financial and robustness gates.',
    'validation_ready_to_evaluate': 'The frozen candidate and seven audited test days are ready. The existing serial worker will run the original test when it is free.',
    'validation_audit_pending': 'The test dates have ended. Remaining integrity audits or verified archives are pending. The scheduler checks every minute; the remaining audit or archive work determines completion time.',
    'validation_data_ineligible': 'A discovery outage exceeded 14 minutes 24 seconds in a protected test day. The scheduler will retain this failed period and select a new protected period. It never labels missing observations as valid data.',
    'validation_not_passed': 'The frozen candidate did not pass the historical test. Its original result stays recorded. The scheduler selects another protected period; this candidate cannot be retuned on its test results.',
    'shadow_readiness': 'Historical out-of-sample testing passed. The unchanged candidate awaits the live quote worker, then receives three full future shadow days without real trades.',
    'shadow_tracker': 'The unchanged candidate has a future live quote-shadow reservation. The tracker records real-time quotes and decisions for three full days without real trades.',
}



SHANGHAI = ZoneInfo('Asia/Shanghai')
RESEARCH_REASONS = {
    'scoped_context_exceeds_result_bound': 'Planner input exceeded the tool response limit',
    'scoped_context_exceeds_admission_bound': 'Planner input exceeded the task storage limit',
    'scoped_context_unavailable': 'Planner input could not be retrieved',
    'scoped_context_rejected': 'Planner input was rejected by the tool broker',
    'scoped_context_busy': 'Planner input is waiting for the tool broker',
    'scoped_context_identity_changed': 'Planner inputs changed during retrieval',
    'stale_context_check': 'Planner input check is stale',
    'scoped_context_exceeds_decision_bound': 'Planning context exceeded the decision limit',
    'no_worthwhile_admissible_opportunity': 'No distinct admissible opportunity',
    'awaiting_next_development_window': 'This split has already closed. Waiting for a different audited window.',
    'no_eligible_work': 'No eligible job, proposal or planner task',
    'development_expired': 'the development window aged out of the 28-day audit horizon',
    'nearby_follow_up_requires_original_run_reference': 'A related follow-up must cite the original run',
    'original_technical_attempts_exhausted': 'The original job exhausted its technical attempts',
    'original_input_cache_unavailable': 'Waiting for verified input files to be restored',
    'original_input_build_headroom_unavailable': 'Waiting for disk space to build the verified input packet',
    'original_input_copy_headroom_unavailable': 'Waiting for disk space to copy the verified input packet',
    'original_result_publication_headroom_unavailable': 'Waiting for disk space to publish the sealed result',
    'native_capture_audit_active': 'Waiting for the native data audit to finish',
    'WorkerFailure': 'Worker failure',
    'OutputLimitExceeded': 'Isolated research output reached its file limit',
    'IsolatedOutputLimitExceeded': 'Isolated research output reached its file limit',
    'InvalidEvidence': 'Input or result evidence failed verification',
    'ResourcePreempted': 'Research yielded to resource protection',
    'Interrupted': 'Worker was interrupted',
}


def local_time(value):
    instant=timestamp(value)
    return instant.astimezone(SHANGHAI).strftime('%d %b %Y %H:%M:%S Shanghai') if instant else ''


def run_dates(run):
    dates=['Started '+local_time(run['created_at'])]
    if run['finished_at']:
        dates.append('finished '+local_time(run['finished_at']))
    observed=run['summary'].get('data',{})
    if observed.get('period_start') and observed.get('period_end'):
        dates.append(f"data {observed['period_start'][:10]} through {observed['period_end'][:10]} UTC")
    if run.get('program_id'):
        dates.append(f"program {run['program_id']}")
    return ' · '.join(dates)


def reason_text(value):
    return RESEARCH_REASONS.get(value,value.replace('_',' ')) if value else ''


def diagnostics(value, services, now):
    result=dict(value)
    watch=next((s for s in services if s['name']=='research_progress_monitor'),None)
    planner=value.get('planner')
    result['planner_line']=(f"Previous planner task finished {local_time(planner['finished_at'])} · "
        f"{reason_text(planner['reason']) or reason_text(planner['state'])}." if planner else 'No finished planner task recorded.')
    if watch:
        observed=local_time(watch['updated_at'])
        fresh=0<=(now-watch['updated_at']).total_seconds()<=150
        details=watch['details']
        recovery=' · input recovery needs attention' if fresh and details.get('recovery_failed') else ''
        context=details.get('context',{})
        if fresh and context.get('result_bytes') and context.get('limit_bytes'):
            recovery+=f" · {context['result_bytes']:,} of {context['limit_bytes']:,} bytes"
        result['watchdog_line']=(f"Watchdog {reason_text(watch['state'])} · {reason_text(details.get('reason'))}{recovery} · checked {observed}."
            if fresh else f'Watchdog status is stale · last checked {observed}.')
    else:
        result['watchdog_line']='Watchdog status unavailable.'
    worker=value.get('worker')
    result['worker_line']=''
    if worker and (worker['job_id'] or worker['reason']) and worker['state'] in ('waiting','checking','running'):
        observed=timestamp(worker['observed_at'])
        if observed and 0<=(now-observed).total_seconds()<=150:
            description=reason_text(worker['reason'] or worker['stage'] or worker['state'])
            attempts=f" · {worker['attempt']} of 2 attempts used" if worker['attempt'] is not None else ''
            job=f" · job {worker['job_id']}" if worker['job_id'] else ''
            result['worker_line']=f"Worker · {description}{attempts}{job} · checked {local_time(observed)}."
    for item in result['held']:
        reasons=[reason_text(reason) for reason in (item['blockers'] or [])]
        if item['admission_reason']:
            reasons.append(item['admission_reason'])
        if item['state']=='review_required':
            reasons.append(f"{reason_text(item['error_code'])} ({item['error_code']}) · {item['attempt']} of 2 attempts used")
        item['hold_display']=' · '.join(dict.fromkeys(reasons)) or 'No reason recorded'
        item['created_display']=local_time(item['created_at'])
        item['updated_display']=local_time(item['finished_at'] or item['decided_at'])
    for job in result['failures']:
        job['reason_display']=f"{reason_text(job['error_code'])} ({job['error_code']})"
        if job['detail'] and job['detail']!=job['error_code']:
            job['reason_display']+=f" · {reason_text(job['detail'])}"
        if job['failure_phase']:
            job['reason_display']+=f" · {reason_text(job['failure_phase'])}"
        job['created_display']=local_time(job['created_at'])
        job['finished_display']=local_time(job['finished_at'])
    cache=value['cache']
    result['cache_line']='No verified research cache reclamation is recorded.'
    if cache['day']:
        protected=cache['protected_files_pruned']
        protection=('Protected-date removal counts unavailable.' if protected is None else
            f"{protected:,} recorded cache files removed from the current program's protected test dates.")
        result['cache_line']=(f"Verified research cache reclaimed on {cache['day']} Shanghai · "
            f"{cache['bytes']:,} bytes ({cache['bytes']/1024**3:.2f} GiB) across {cache['files']:,} files. {protection}")
    previous=value.get('previous_program')
    result['previous_program_line']=(f"Previous program {previous['id']} retired {local_time(previous['retired_at'])} because "
        f"{reason_text(previous['reason'])}. Its initial test window was {previous['nominal_test_start']} through "
        f"{previous['nominal_test_last_day']} UTC." if previous else '')
    return result


def describe_program(value):
    if not value:return None
    result=dict(value,explanation=PROGRAM_EXPLANATIONS.get(value['state'],'Current program status needs review.'))
    gaps=value.get('development_unrecovered_gap_count')
    result['development_qualification_coverage']='per_packet_quality_check'
    result['development_qualification_reason']=(
        'New development and historical OOS tests use the same data quality rule: '
        'all 1,440 minute snapshots per UTC day must pass native checks and have verified archives; '
        'closed global discovery outages may total up to 14 minutes 24 seconds per day. '
        +(f'The {gaps} original development gap records remain visible; their count alone does not block a new test. ' if gaps else '')
        +'Older frozen tests keep their original rules and results. Financial gates and the three future live shadow days still apply.')
    if result['development_qualification_reason']:
        result['explanation']+=' '+result['development_qualification_reason']
    eligible=value.get('version')=='historical_oos_program_v2'
    result['eligible_days_protocol']=eligible
    if eligible:
        ready=value['validation_days_ready'];total=value['quality_eligible_days_total']
        excluded={day:[EXCLUSIONS.get(r,r.replace('_',' ')) for r in reasons]
            for day,reasons in value.get('excluded_validation_dates',{}).items()}
        result['excluded_validation_dates_display']=excluded
        repeated=value.get('previously_tested_dates',[])
        result['selection_explanation']=(
            f'{total} quality-eligible days in the last 28 completed UTC days. '
            f'{ready} of 7 test days ready. The 14 earlier development days stay separate. '
            'Dates already used for development are excluded. Closed historical tests may overlap. ')
        if repeated:
            result['selection_explanation']+=(
                'Previously tested dates (UTC) are '+', '.join(repeated)+'. '
                'These dates do not provide independent evidence.')
        result['validation_dates_display']=', '.join(value['validation_dates_ready']) or 'None yet'
        result['validation_timing_explanation']=('Conditional estimate: assumes each remaining day passes its audits and archives. Outages or audit delays move this estimate; the scheduler checks automatically.'
            if value.get('validation_end_is_estimate') else 'All seven selected UTC dates are fixed; the candidate and normal admission gates determine when testing runs.')
        result['explanation']=(('Collecting additional eligible test days. Bad dates are skipped; development can continue. '
            if value['state']=='validation_data_collecting' else PROGRAM_EXPLANATIONS.get(value['state'],'Current program status needs review.')+' ')
            +result['development_qualification_reason'])
    result['development_dates_display']=', '.join(value.get('development_dates') or [])
    if not result['development_dates_display'] and value.get('development_begins_at') and value.get('development_ends_at'):
        first=timestamp(value['development_begins_at']).date()
        last=timestamp(value['development_ends_at']).date()-timedelta(days=1)
        result['development_dates_display']=f'{first} through {last}'
    if value.get('program_id'):
        result['calendar_display']=(f"Program {value['program_id']} · opened {local_time(value.get('sealed_at'))}. "
            f"Development UTC dates · {result['development_dates_display'] or 'unavailable'}.")
        if value.get('shadow_begins_at') and value.get('shadow_ends_at'):
            shadow_start=timestamp(value['shadow_begins_at']).date()
            shadow_last=timestamp(value['shadow_ends_at']).date()-timedelta(days=1)
            result['calendar_display']+=f' Quote shadow UTC dates · {shadow_start} through {shadow_last}.'

    end=timestamp(value['validation_ends_at'])
    result['earliest_test_display']=end.astimezone(ZoneInfo('Asia/Shanghai')).strftime('%d %b %Y after %H:%M Shanghai')
    return result


def progress(readiness, control, allowance, facts, jobs, worker, now, *, program_status=None, services=(), issues=()):
    result = dict(facts, state='waiting_for_opportunity', reason='Waiting for a distinct, admissible research question.',
                  new_days=None, required_new_days=7, earliest_next_round=None,
                  excluded_dates={}, trading_authorized=False)
    monitor=next((s for s in services if s['name']=='collection_monitor'),None)
    result['failed_checks']=[]
    result['historical_warnings']=[]
    codes=monitor.get('details',{}).get('checks_failed') if monitor else None
    if monitor and not monitor.get('stale',True) and isinstance(codes,list) and all(isinstance(c,str) for c in codes):
        for code in codes:
            issue=next((i for i in issues if i['code']==code),{})
            check=dict(code=code,summary=issue.get('summary',code.replace('_',' ')),action=issue.get('action','Inspect the latest supervised check.'))
            result['historical_warnings' if code in ('monitor_unrecovered_gaps','monitor_overdue_verifications') else 'failed_checks'].append(check)
    result['excluded_day_quality']=[dict(day,reasons_display=[EXCLUSIONS.get(r,r.replace('_',' ')) for r in day['reasons']])
        for day in readiness.get('historical_day_quality',[]) if not day['eligible']]
    result['day_quality_available']=bool(readiness.get('historical_day_quality')) and not readiness.get('stale',True)
    counts = {state: sum(j.get('job_state') == state for j in jobs)
              for state in ('queued', 'running', 'completed', 'technical_failure')}
    if program_status:counts=program_status['job_counts']
    result['round_jobs'] = counts
    result['historical_program'] = program_status
    completed_at = timestamp(facts.get('last_completed_at'))
    result['last_completed_display'] = (completed_at.astimezone(ZoneInfo('Asia/Shanghai')).strftime('%d %b %Y %H:%M Shanghai')
                                        if completed_at else 'None recorded')
    edge_at=timestamp(facts.get('last_edge_screen_at'))
    result['last_edge_screen_display']=edge_at.astimezone(ZoneInfo('Asia/Shanghai')).strftime('%d %b %Y %H:%M Shanghai') if edge_at else 'None recorded'
    result['worker_observed_at'] = worker.get('updated_at') if worker else None
    worker_at = timestamp(result['worker_observed_at'])
    worker_fresh = worker_at is not None and 0 <= (now-worker_at).total_seconds() <= 150
    result['worker_fresh'] = worker_fresh
    exhausted = allowance.get('remaining') == 0 and allowance.get('round_id') is not None
    end, start = timestamp(allowance.get('development_end')), timestamp(allowance.get('starts_at'))
    ready = readiness.get('development_data_ready') is True and not readiness.get('stale', True)
    next_window = None
    if ready and end and start:
        dates = {timestamp(day+'T00:00:00+00:00') for day in readiness.get('development_dates', [])}
        result['new_days'] = sum(day is not None and day >= end for day in dates)
        result['excluded_dates'] = {day: [EXCLUSIONS.get(reason, reason.replace('_', ' ')) for reason in reasons]
            for day, reasons in (readiness.get('history_exception') or {}).get('excluded_dates', {}).items()}
        try:
            next_window = development_window({'data': readiness}, {'starts_at': start, 'development_end': end}, now=now)
        except (DevelopmentNotReady, KeyError, TypeError, ValueError):
            pass
        if exhausted and result['new_days'] < 7:
            midnight = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            earliest = max(midnight+timedelta(days=7-result['new_days']), start+timedelta(days=21))
            result['earliest_next_round'] = earliest.isoformat()
    if not control.get('enabled'):
        result.update(state='research_paused', reason='Research is paused. Collection continues; reviewed enablement is required.')
    elif control.get('blockers'):
        result.update(state='research_blocked', reason='Research is blocked: '+', '.join(control['blockers']).replace('_', ' ')+'.')
        if 'monitor_not_healthy' in control['blockers']:
            result['reason']+=(' Failed current checks: '+'; '.join(c['summary']+' ['+c['code']+']' for c in result['failed_checks'])+'.'
                if result['failed_checks'] else ' Detailed current monitor checks are unavailable; inspect supervision.')
    elif not ready:
        result.update(state='research_status_unavailable', reason='Fresh audited development data is unavailable. No restart date can be confirmed.')
    elif not worker_fresh:
        result.update(state='research_worker_unavailable', reason='The research worker check is missing or stale. Inspect supervision before relying on automatic continuation.')
    elif counts['queued'] and not counts['running'] and worker.get('details',{}).get('reason') in (
            'original_input_cache_unavailable','original_input_build_headroom_unavailable',
            'original_input_copy_headroom_unavailable'):
        cache_wait=worker['details']['reason']=='original_input_cache_unavailable'
        result.update(state='development_input_wait',reason=(
            'The queued backtest is waiting for its exact historical inputs to be restored from verified storage. '
            'Scheduled recovery checks the original archived inputs while collection continues. '
            'Collection continues and this wait uses no execution attempt.' if cache_wait else
            'The queued backtest is waiting for enough local disk space to safely prepare its verified input packet. '
            'Collection continues while scheduled recovery checks for eligible cache it can reclaim. This wait uses no execution attempt. '
            'Completion time depends on freeing space above the protected disk reserve.'))
    elif worker.get('details',{}).get('reason')=='original_result_publication_headroom_unavailable':
        result.update(state='development_input_wait',
            reason='The backtest finished and its sealed result is waiting for publication space. Scheduled recovery checks eligible cache. The worker will publish the same result when space is available.')
    elif counts['running'] or counts['queued']:
        result.update(state='development_running' if counts['running'] else 'development_queued',
                      reason=f"Current round: {counts['running']} running, {counts['queued']} queued. Original jobs keep priority.")
    elif program_status:
        ready_days=program_status['validation_days_ready']
        end=timestamp(program_status['validation_ends_at']).astimezone(ZoneInfo('Asia/Shanghai'))
        reason='Exploration uses the frozen 14-day development dataset within the existing spending and compute limits. Every configuration remains counted; there is no global ten-slot stop. '
        if program_status['state']=='validation_data_collecting':
            if program_status.get('eligible_days_protocol'):
                reason+=f'The separate historical OOS test has {ready_days} of 7 eligible days ready. Bad dates are skipped. Earliest possible completion: {end.strftime("%d %b %Y at %H:%M")} Shanghai, if each remaining day passes its checks. '
            else:reason+=f'The separate seven-day out-of-sample block has {ready_days} of 7 audited days ready and ends {end.strftime("%d %b %Y at %H:%M")} Shanghai. '
        elif program_status['state']=='awaiting_passing_development_candidate':
            reason+='The seven-day historical out-of-sample block is ready; it awaits a development candidate that passes all original gates. '
        else:
            reason+=PROGRAM_EXPLANATIONS.get(program_status['state'],'Current program status needs review.')+' '
        reason+='The out-of-sample block is withheld from optimization. A passing frozen candidate then needs three future live quote-shadow days.'
        result.update(state='continuous_exploration',reason=reason,new_days=None,earliest_next_round=None)
        if worker.get('details',{}).get('reason')=='no_worthwhile_admissible_opportunity':
            result.update(state='awaiting_experiment_proposal',reason=(
                'No distinct admissible experiment is queued. Planning may continue within its existing task allowance; '
                'already processed, unchanged evidence waits without further model calls. '+reason))
    elif exhausted:
        if next_window and next_window['advances_round']:
            result.update(state='next_round_awaiting_admission', reason='A newer development window is available. The enabled scheduler will check source, data, resources and distinct proposals before reserving another round.')
        else:
            new = result['new_days']
            reason = f"This round used all {allowance['maximum_trials']} configuration slots. Before another round can test new ideas, seven new complete UTC days must pass the data checks. {new} of 7 new days are ready. Collection continues while testing waits."
            if result['earliest_next_round']:
                local = timestamp(result['earliest_next_round']).astimezone(ZoneInfo('Asia/Shanghai'))
                reason += ' Earliest possible next round: '+local.strftime('%d %b %Y after %H:%M')+' Shanghai, if each remaining day passes its audits and all admission gates pass.'
            else:
                reason += ' The selected window must also advance its first date by seven days and clear all admission gates.'
            result.update(state='waiting_for_new_audited_days', reason=reason+' The enabled scheduler checks automatically; no trial reset is needed.')
    if program_status and program_status.get('development_qualification_reason'):
        result['reason']+=' '+program_status['development_qualification_reason']
    return result
