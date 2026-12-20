"""Observe original research progress without participating in its admission."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import subprocess

from peritus.db import make_pool
from peritus.operations.records import issue, resolve, status
from peritus.operations.research_control import identities
from peritus.settings import load_settings


WATCH = 'research_progress_monitor'
NO_PROGRESS = 'research_no_progress'
RECOVERY_FAILURE = 'research_input_recovery_unavailable'
RECOVERY_WAITS = {
    'original_input_cache_unavailable', 'original_input_build_headroom_unavailable',
    'original_input_copy_headroom_unavailable', 'original_result_publication_headroom_unavailable',
}
EXPECTED_JOB_WAITS = {'anchored_period_unsettled', 'live_capture_unhealthy', 'local_disk_below_collection_floor'}


def timestamp(value):
    return datetime.fromisoformat(value) if value else None


def observed_units():
    command = ('/usr/bin/systemctl', 'show',
               '--property=Id,LoadState,UnitFileState,ActiveState,Result,ExecMainExitTimestampMonotonic,ExecMainStartTimestamp,MainPID',
               '--timestamp=unix', 'peritus-research-input.timer', 'peritus-research-input.service',
               'peritus-research-job.service')
    try:
        response = subprocess.run(command, capture_output=True, text=True, check=True, timeout=3)
        units = {}
        for block in response.stdout.strip().split('\n\n'):
            fields = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
            units[fields['Id']] = fields
        timer = units['peritus-research-input.timer']
        service = units['peritus-research-input.service']
        worker = units['peritus-research-job.service']
        started=None
        if worker['ActiveState'] in ('activating','active') and int(worker['MainPID'] or 0)>0:
            started=datetime.fromtimestamp(float(worker['ExecMainStartTimestamp'].removeprefix('@')),timezone.utc)
        available=(timer['LoadState']=='loaded' and timer['UnitFileState']=='enabled'
                   and timer['ActiveState']=='active' and service['LoadState']=='loaded')
        if not available:
            return ('unavailable',None),started
        if service['ActiveState'] in ('activating','active','deactivating'):
            return ('running',None),started
        return (service['Result'],service.get('ExecMainExitTimestampMonotonic')),started
    except (OSError, KeyError, ValueError, OverflowError, subprocess.SubprocessError):
        return ('unavailable',None),None


def work(snapshot, now, worker_started):
    if not snapshot['enabled']:
        return 'paused', 'research_disabled', None, None
    if snapshot['blockers']:
        return 'waiting', 'research_admission_blocked', None, None
    if job := snapshot['job']:
        identity = [job['id'], job['attempt']]
        if job['reason'] in RECOVERY_WAITS:
            return 'recovering', job['reason'], identity+[job['cache_at']], timedelta(minutes=20)
        updated = timestamp(job['updated_at'])
        if updated and timedelta(0)<=now-updated<=timedelta(minutes=3):
            if job['reason'] in EXPECTED_JOB_WAITS:
                return 'waiting', job['reason'], None, None
            if job['worker_state'] in ('checking','running') and worker_started and updated>=worker_started:
                return 'working', 'worker_heartbeat', None, None
        return 'queued', 'job_waiting_for_worker', identity+[job['cache_at']], timedelta(minutes=8)
    if proposal := snapshot['proposal']:
        return 'queued', 'proposal_waiting_for_admission', [proposal], timedelta(minutes=8)
    if planner := snapshot['planner']:
        retry = timestamp(planner['retry_at'])
        if retry and retry>now:
            return 'waiting', 'provider_retry_deadline', None, None
        return 'planning', 'planner_checkpoint', [planner['id'],planner['checkpoint_id']], timedelta(minutes=16)
    return 'idle', 'no_eligible_work', None, None


def assess(snapshot, previous, recovery, now, *, worker_started=None):
    state, reason, progress, limit = work(snapshot, now, worker_started)
    details = {'reason':reason,'segment':progress,'observed_at':now.isoformat()}
    if snapshot['enabled'] and snapshot['blockers']:
        details['blockers']=snapshot['blockers']
    if progress is not None:
        since = timestamp(previous.get('progress_since')) if previous.get('segment')==progress and previous.get('reason')==reason else None
        since = min(since,now) if since else now
        details['progress_since']=since.isoformat()
        if now-since>=limit:
            details['work_state']=state
            state='stalled'
    result,invocation=recovery
    if snapshot['enabled'] and result!='success':
        prior_failures=previous.get('recovery_failures',0)
        prior_invocation=previous.get('recovery_invocation')
        if result=='running':
            details.update(recovery_failures=prior_failures,recovery_invocation=prior_invocation)
        elif result=='unavailable':
            since=timestamp(previous.get('recovery_unavailable_since')) or now
            details['recovery_unavailable_since']=min(since,now).isoformat()
            if now-since>=timedelta(minutes=3):
                details['recovery_failed']=True
        else:
            details.update(recovery_invocation=invocation,
                recovery_failures=prior_failures+int(prior_invocation!=invocation or prior_failures==0))
        if details.get('recovery_failures',0)>=2:
            details['recovery_failed']=True
    return state,details


async def observe(settings, observed):
    recovery,worker_started=observed
    source,auditor=identities(settings.config_file.parent.parent)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            sample=await (await conn.execute('SELECT research_watch_snapshot(%s,%s) AS value, clock_timestamp() AS at',
                (source,auditor))).fetchone()
            prior=await (await conn.execute('SELECT details FROM service_status WHERE name=%s',(WATCH,))).fetchone()
        state,details=assess(sample['value'],prior['details'] if prior else {},recovery,sample['at'],
            worker_started=worker_started)
        if state=='stalled':
            await issue(pool,NO_PROGRESS,'Eligible research has stopped making progress.',
                'Inspect the original checkpoint, selected job and verified input recovery. Preserve all attempts and evidence.')
        else:
            await resolve(pool,NO_PROGRESS)
        if details.get('recovery_failed'):
            await issue(pool,RECOVERY_FAILURE,'Scheduled research input recovery is unavailable.',
                'Inspect the recovery timer and the latest service result. Preserve verified archives and the collection reserve.')
        else:
            await resolve(pool,RECOVERY_FAILURE)
        await status(pool,WATCH,state,'Research progress check completed.',details)
        return state,details


async def main():
    try:
        state,details=await observe(load_settings(),observed_units())
        reason=details['reason']
        recovery_failed=bool(details.get('recovery_failed'))
        attention=state=='stalled' or recovery_failed
    except Exception as exc:
        state,reason,attention='unavailable','watch_unavailable',True
        recovery_failed=False
        print(json.dumps({'state':state,'error_type':type(exc).__name__}),flush=True)
    print(json.dumps({'version':'peritus_research_watch_v1','state':state,'reason':reason,'needs_attention':attention,
        'recovery_failed':recovery_failed,'as_of':datetime.now(timezone.utc).isoformat()}),flush=True)
    return 1 if state=='unavailable' else 0


if __name__=='__main__':
    raise SystemExit(asyncio.run(main()))
