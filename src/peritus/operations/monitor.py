"""Independent bounded collection checks and optional incident delivery.

Collection-only uses the daily dashboard. Configured external receivers accept
this JSON contract and deduplicate delivery_id. Funded operation additionally
requires delivered external monitoring and an accepted missing-heartbeat alarm.
No raw capture, research, model/provider credentials or exception text is sent.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urlsplit

import httpx
from peritus.db import make_pool
from peritus.operations.records import issue, resolve, status
from peritus.operations.daily import REQUIRED_ACTIVE,REQUIRED_JOBS

LOCK=71933538
SERVICES={'collector':(90,'observing'),'chain_verifier':(90,'observing'),
    'snapshot_collector':(150,'observing'),'discovery_reconciliation':(1200,'observing'),
    'archive':(180,'healthy'),'backup':(129600,'archived')}
ALERT_BATCH=10
RETRY_SECONDS=300
RESEARCH_ACTIVE=('inference.service','research-tools.service','research.timer','research-job.timer')
RESEARCH_JOBS=('research.service','research-job.service')
HEALTH_CODES={'monitor_'+name for name in SERVICES}|{'monitor_clock','monitor_disk','monitor_memory',
    'monitor_snapshot_minutes','monitor_overdue_archives','monitor_unrecovered_gaps',
    'monitor_overdue_verifications','monitor_verification_fetch','monitor_rpc','monitor_collection_integrity','monitor_shadow_runtime','monitor_execution_runtime'}
HEALTH_CODES|={'monitor_systemd'}|{'monitor_unit_'+name.replace('.','_') for name in (*REQUIRED_ACTIVE,*REQUIRED_JOBS)}
HEALTH_CODES|={'monitor_research_supervision'}|{'monitor_unit_'+name.replace('.','_') for name in (*RESEARCH_ACTIVE,*RESEARCH_JOBS)}


def funded_ready(row,now):
    """Local collection health cannot certify funded notification protection."""
    if not row or row['state']!='healthy' or not 0<=(now-row['updated_at']).total_seconds()<=150:
        return False
    details=row.get('details') or {}
    return (details.get('version')=='peritus_heartbeat_v1'
        and details.get('alerts_configured') is True and details.get('heartbeat_configured') is True
        and details.get('heartbeat_delivered') is True and details.get('funded_monitoring_ready') is True
        and details.get('checks_failed')==[])


def host_health(settings):
    try:
        result=subprocess.run(['/usr/bin/timedatectl','show','-p','NTPSynchronized','--value'],
            capture_output=True,timeout=3,check=True)
        synced=result.stdout.strip()==b'yes'
    except (OSError,subprocess.SubprocessError):synced=False
    memory={line.split(':')[0]:int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()}
    disk=shutil.disk_usage(settings.data_dir)
    ticks=[int(value) for value in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
    from peritus.operations.daily import service_health
    return {'disk_free':disk.free,'disk_total':disk.total,'memory_available':memory['MemAvailable'],
        'memory_total':memory['MemTotal'],'clock_synchronized':synced,'load_1':os.getloadavg()[0],
        'cpu_count':os.cpu_count(),'cpu_ticks':{'total':sum(ticks),'busy':sum(ticks)-ticks[3]-ticks[4]},
        'systemd':service_health()}


def failures(settings,health,services,host,now,*,clock_sample=None):
    """Current health is distinct from historical completeness/data acceptance."""
    bad={}
    if health.get('research_running'):
        observed=host.get('systemd',{})
        if not observed.get('observed_at'):
            bad['monitor_research_supervision']=('critical','Enabled research supervision is unavailable.',
                'Restore the fixed systemd observation. Research must not spend against unknown service health.')
        else:
            units={unit['Id']:unit for unit in observed['units']}
            for name in (*RESEARCH_ACTIVE,*RESEARCH_JOBS):
                unit=units.get('peritus-'+name)
                if (not unit or unit.get('LoadState')!='loaded'
                    or (name in RESEARCH_ACTIVE and unit.get('ActiveState')!='active')
                    or (name.endswith('.timer') and unit.get('UnitFileState')!='enabled')
                    or unit.get('ActiveState')=='failed' or unit.get('Result') not in (None,'','success')):
                    bad['monitor_unit_'+name.replace('.','_')]=('critical','Enabled research supervision needs attention: '+name,
                        'Inspect the broker, timer or original job. Preserve checkpoints, trial/spend reservations and collection; never reset failed work.')
    if 'systemd' in host:
        observed=host['systemd'];units={unit['Id']:unit for unit in observed['units']}
        if not observed['observed_at']:
            bad['monitor_systemd']=('warning','Supervised service/resource checks are unavailable.',
                'Inspect the fixed local systemd check; missing service/OOM/restart observations remain unknown.')
        else:
            for name in (*REQUIRED_ACTIVE,*REQUIRED_JOBS):
                unit=units.get('peritus-'+name)
                if (not unit or unit.get('LoadState')!='loaded'
                    or (name in REQUIRED_ACTIVE and unit.get('ActiveState')!='active')
                    or unit.get('ActiveState')=='failed' or unit.get('Result') not in (None,'','success')):
                    bad['monitor_unit_'+name.replace('.','_')]=('critical','Required collection supervision needs attention: '+name,
                        'Inspect this supervised unit, including OOM/limits/restarts. Preserve capture and original evidence; stop optional work first.')
    if health.get('execution_protection_required'):
        row=services.get('execution_runtime')
        if (not row or not -5<=(now-row['updated_at']).total_seconds()<=300 or row['state']!='observing'):
            bad['monitor_execution_runtime']=('critical','Required funded execution supervision is missing, stale or refused.',
                'Restore the reviewed executor and original wallet/intent evidence. Preserve held inventory, stops and uncertain signatures; do not reset books or allowances.')
    if health.get('shadow_protection_required'):
        row=services.get('shadow_runtime')
        if (not row or not -5<=(now-row['updated_at']).total_seconds()<=90
            or row['state'] not in ('idle','clock','decision','release','reserve','mark','buy','exit','waiting')):
            bad['monitor_shadow_runtime']=('critical','Required modeled shadow supervision is missing, stale or refused.',
                'Restore the original approved shadow instance and its private evidence; keep new entries paused and preserve all held inventory.')
    for name,(seconds,expected) in SERVICES.items():
        row=services.get(name)
        age=(now-row['updated_at']).total_seconds() if row else None
        details=row.get('details',{}) if row else {}
        if (name in ('chain_verifier','discovery_reconciliation') and row
            and -5<=age<=seconds and row['state']=='paused'
            and details.get('reason')=='rpc_budget'):
            try:resumes=datetime.fromisoformat(details['resumes_at'])
            except (KeyError,ValueError,TypeError):resumes=None
            if (resumes is not None and resumes.tzinfo is not None
                and now<resumes<=now+timedelta(days=32)
                and details.get('budget_scope') in ('daily','monthly','background','verification','reconciliation')):
                bad['monitor_'+name]=('warning',f'{name} is waiting for its recorded RPC allowance reset.',
                    'Minute sampling has priority. Background work resumes at '+resumes.isoformat()+
                    '; unresolved receipts and discovery gaps remain unaccepted.')
                continue
        if row is None or age < -5 or age>seconds or row['state']!=expected:
            bad['monitor_'+name]=('critical',f'{name} heartbeat is missing, stale or unhealthy.',
                'Inspect the supervised service and preserve original evidence; missing observations remain gaps.')
    integrity=services.get('collection_integrity')
    if (not integrity or not -5<=(now-integrity['updated_at']).total_seconds()<=300
        or integrity['state'] not in ('ready','waiting')):
        bad['monitor_collection_integrity']=('warning','Scheduled native integrity checks are missing, stale or failed.',
            'Inspect peritus-integrity.timer and its supervised task. Elapsed capture uptime cannot establish usable audited days.')
    if clock_sample is None:
        clock_bad=abs((now-datetime.fromisoformat(health['database_at'])).total_seconds())>5
    else:
        starts,ends,database_at=(datetime.fromisoformat(clock_sample[key]) for key in ('begins_at','ends_at','database_at'))
        elapsed=(ends-starts).total_seconds()
        # Bound uncertainty as well as measured skew. A slow/ambiguous probe
        # cannot certify synchronization; aggregate-query latency is not skew.
        clock_bad=elapsed<0 or elapsed>5 or abs((database_at-(starts+(ends-starts)/2)).total_seconds())+elapsed/2>5
    if clock_bad or not host['clock_synchronized'] or health['future_rounds']:
        bad['monitor_clock']=('critical','Collection clock synchronization needs attention.',
            'Restore trusted UTC synchronization; audit affected dates without relabeling existing evidence.')
    if host['disk_free']<settings.policy['collection']['local_disk_floor_bytes']:
        bad['monitor_disk']=('critical','Collection disk reserve is below its protected floor.',
            'Stop research and restore disk headroom; never delete unverified evidence.')
    if host['memory_available']<256*1024**2:
        bad['monitor_memory']=('warning','Available memory is below 256 MiB.',
            'Stop optional research before collection is affected; inspect host resource use.')
    for field,threshold,summary in (
        ('snapshot_minutes',60,'The last complete 60-minute capture interval contains missing minutes.'),
        ('overdue_archives',0,'Closed evidence is awaiting verified archive delivery beyond five minutes.'),
        ('unrecovered_gaps',0,'Recorded collection gaps remain unrecovered.'),
        ('overdue_verifications',0,'Graduation verification has an overdue backlog.')):
        value=health[field]
        if (value<threshold if field=='snapshot_minutes' else value>threshold):
            bad['monitor_'+field]=('warning',summary,
                'Inspect capture/admission/archive integrity. Elapsed uptime is not accepted research history.')
    backlog=health.get('verification_backlog')
    if backlog and backlog['fetchable']:
        bad['monitor_verification_fetch']=('warning','Overdue graduations still need receipt fetches.',
            'Inspect the verifier, RPC allowance and oldest waiting receipt. Preserve every attempt and retained artifact.')
    policy=settings.policy['capture']
    if (health['rpc_daily']*10>=policy['rpc_daily_limit']*9
        or health['rpc_monthly']*10>=policy['rpc_monthly_limit']*9):
        bad['monitor_rpc']=('warning','Read-only RPC usage has reached 90% of a configured ceiling.',
            'Preserve minute capture; stop optional observations and review quota/reset without buying an upgrade.')
    return bad


async def post(client,url,payload):
    # Operator-scoped endpoints only. No redirects, environment proxies or raw
    # error/response bodies; tokens may be in the private URL and never logged.
    parsed=urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError('Monitoring destination must be an HTTPS receiver')
    async with asyncio.timeout(5):
        async with client.stream('POST',url,json=payload,follow_redirects=False) as response:
            if not 200<=response.status_code<300:raise ValueError('Monitoring delivery refused')


async def deliver(pool,client,url,now):
    async with pool.connection() as conn:
        rows=await (await conn.execute('''SELECT code,alert_revision,severity,summary,action,resolved_at FROM issue
            WHERE alert_delivered_revision IS DISTINCT FROM alert_revision
              AND (resolved_at IS NULL OR alert_attempt_revision IS NOT NULL)
              AND (alert_attempted_at IS NULL OR alert_attempted_at<=%s)
            ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,first_seen,code LIMIT %s''',
            (now-timedelta(seconds=RETRY_SECONDS),ALERT_BATCH))).fetchall()
    delivered=failed=0
    for row in rows:
        async with pool.connection() as conn:
            changed=await (await conn.execute('''UPDATE issue SET alert_attempted_at=%s,alert_attempt_revision=%s
                WHERE code=%s AND alert_revision=%s RETURNING code''',
                (now,row['alert_revision'],row['code'],row['alert_revision']))).fetchone()
        if not changed:continue
        identity=hashlib.sha256(f"{row['code']}:{row['alert_revision']}".encode()).hexdigest()
        payload={'version':'peritus_alert_v1','delivery_id':identity,'code':row['code'][:128],
            'revision':row['alert_revision'],'severity':row['severity'],
            'state':'resolved' if row['resolved_at'] else 'open',
            'summary':row['summary'][:512],'action':row['action'][:1024]}
        try:await post(client,url,payload)
        except (httpx.HTTPError,ValueError,TimeoutError):
            failed+=1;continue
        async with pool.connection() as conn:
            await conn.execute('''UPDATE issue SET alert_delivered_at=%s,alert_delivered_revision=%s
                WHERE code=%s AND alert_revision=%s''',(now,row['alert_revision'],row['code'],row['alert_revision']))
        delivered+=1
    return {'delivered':delivered,'failed':failed}


async def inspect(pool,settings,host,now):
    async with pool.connection() as conn:
        health=(await (await conn.execute('SELECT collection_health() AS health')).fetchone())['health']
        control=await (await conn.execute('SELECT research_running FROM control')).fetchone()
        health['research_running']=control['research_running'] is True
        services={row['name']:row for row in await (await conn.execute("SELECT name,state,updated_at,CASE WHEN name IN ('chain_verifier','discovery_reconciliation') THEN details ELSE '{}'::jsonb END AS details FROM service_status")).fetchall()}
        # now() in collection_health is the transaction start. Compare clocks
        # with a bounded current-time probe after the aggregate/service reads,
        # then age heartbeats at their actual observation time.
        starts=datetime.now(timezone.utc)
        database_at=(await (await conn.execute('SELECT clock_timestamp() AS at')).fetchone())['at']
        now=datetime.now(timezone.utc)
    clock_sample={'begins_at':starts.isoformat(),'ends_at':now.isoformat(),'database_at':database_at.isoformat()}
    health['clock_observation']=clock_sample
    bad=failures(settings,health,services,host,now,clock_sample=clock_sample)
    for code,(severity,summary,action) in bad.items():await issue(pool,code,summary,action,severity)
    async with pool.connection() as conn:
        codes=await (await conn.execute('SELECT code FROM issue WHERE code=ANY(%s) AND resolved_at IS NULL',
            (sorted(HEALTH_CODES),))).fetchall()
    for row in codes:
        if row['code'] not in bad:
            await resolve(pool,row['code'])
    await resolve(pool,'monitor_database')
    return {'version':'peritus_heartbeat_v1','as_of':now.isoformat(),
        'state':'degraded' if bad else 'healthy','checks_failed':sorted(bad),
        'health':health,'host':host,
        'headroom':{'rpc_daily_remaining':max(0,settings.policy['capture']['rpc_daily_limit']-health['rpc_daily']),
            'rpc_monthly_remaining':max(0,settings.policy['capture']['rpc_monthly_limit']-health['rpc_monthly']),
            'disk_free_bytes':host['disk_free'],'disk_reserve_bytes':settings.policy['collection']['local_disk_floor_bytes'],
            'clock_synchronized':host['clock_synchronized'],
            'backup_updated_at':services['backup']['updated_at'].isoformat() if 'backup' in services else None},
        'research_data_accepted':False,'trading_authorized':False}


async def monitor(settings,*,client=None,host=None):
    now=datetime.now(timezone.utc)
    heartbeat=settings.monitor_heartbeat_url.get_secret_value()
    alerts=settings.monitor_alert_url.get_secret_value()
    owned=client is None
    client=client or httpx.AsyncClient(timeout=5,trust_env=False)
    report={'version':'peritus_heartbeat_v1','as_of':now.isoformat(),
        'state':'unavailable','checks_failed':['monitor_database'],
        'research_data_accepted':False,'trading_authorized':False}
    try:
        try:
            async with make_pool(settings.database_dsn) as pool:
                await pool.wait(timeout=5)
                async with pool.connection() as guard:
                    lock=await (await guard.execute('SELECT pg_try_advisory_lock(%s) AS locked',(LOCK,))).fetchone()
                    await guard.commit()
                    if not lock['locked']:return {'state':'busy'}
                    try:
                        report=await inspect(pool,settings,host or await asyncio.to_thread(host_health,settings),now)
                        now=datetime.fromisoformat(report['as_of'])
                        report.update(notification_policy='daily_dashboard',alerts_configured=bool(alerts),
                            heartbeat_configured=bool(heartbeat),funded_monitoring_ready=False)
                        if (alerts and heartbeat) or not report['health'].get('execution_protection_required'):
                            await resolve(pool,'monitor_delivery')
                        else:
                            await issue(pool,'monitor_delivery','External monitoring delivery is not configured.',
                                'Required funded protection needs both tested HTTPS incident and independent missing-heartbeat receivers; preserve held inventory and stops.')
                            report['checks_failed'].append('monitor_delivery');report['state']='degraded'
                        if alerts:
                            delivery=await deliver(pool,client,alerts,now)
                            report['alerts_delivered']=delivery['delivered']
                            if delivery['failed']:
                                await issue(pool,'monitor_alert_delivery','External incident delivery failed.',
                                    'Inspect the configured HTTPS receiver. Original incident revisions retain their delivery IDs on retry.')
                                report['checks_failed'].append('monitor_alert_delivery');report['state']='degraded'
                            else:
                                async with pool.connection() as conn:
                                    pending=(await (await conn.execute('''SELECT EXISTS(SELECT FROM issue WHERE resolved_at IS NULL
                                        AND code<>'monitor_alert_delivery' AND alert_delivered_revision IS DISTINCT FROM alert_revision) AS pending''')).fetchone())['pending']
                                if not pending:await resolve(pool,'monitor_alert_delivery')
                                else:
                                    report['checks_failed'].append('monitor_alert_delivery');report['state']='degraded'
                        else:await resolve(pool,'monitor_alert_delivery')
                        # Persist delivery health after the attempt, so an
                        # otherwise healthy capture cannot hide a failed ping.
                        if heartbeat:
                            try:await post(client,heartbeat,report)
                            except (httpx.HTTPError,ValueError,TimeoutError):
                                await issue(pool,'monitor_heartbeat_delivery','External heartbeat delivery failed.',
                                    'Inspect the independent HTTPS receiver and its missing-heartbeat alarm; local status does not prove receipt.')
                                report['heartbeat_delivered']=False
                                report['checks_failed'].append('monitor_heartbeat_delivery');report['state']='degraded'
                            else:
                                report['heartbeat_delivered']=True
                                await resolve(pool,'monitor_heartbeat_delivery')
                        else:
                            report['heartbeat_delivered']=False
                            await resolve(pool,'monitor_heartbeat_delivery')
                        report['funded_monitoring_ready']=bool(alerts and heartbeat
                            and report['heartbeat_delivered'] and report['state']=='healthy')
                        from peritus.operations.daily import record
                        try:await record(pool,settings,report,now)
                        except Exception:
                            report['state']='unavailable';report['checks_failed'].append('monitor_daily_summary')
                            report['funded_monitoring_ready']=False
                            await status(pool,'collection_monitor','unavailable',
                                'Daily collection projection failed; dashboard monitoring is unavailable.',report)
                            await issue(pool,'monitor_daily_summary','Daily collection summary could not be persisted.',
                                'Inspect the supervised monitor and database migration/grants; retained snapshots cannot certify current health.')
                        else:await resolve(pool,'monitor_daily_summary')
                        return report
                    finally:
                        await guard.execute('SELECT pg_advisory_unlock(%s)',(LOCK,));await guard.commit()
        except Exception:
            # Remains able to signal DB/host check loss without a working DB.
            report={'version':'peritus_heartbeat_v1','as_of':now.isoformat(),'state':'unavailable',
                'checks_failed':['monitor_database'],'research_data_accepted':False,'trading_authorized':False}
        # DB/host inspection failed: the external receiver still needs a ping
        # explicitly reporting unavailability, independently of database state.
        if heartbeat:
            try:await post(client,heartbeat,report)
            except (httpx.HTTPError,ValueError,TimeoutError):
                report['heartbeat_delivered']=False
                report['state']='degraded' if report['state']=='healthy' else report['state']
            else:report['heartbeat_delivered']=True
        else:report['heartbeat_delivered']=False
        return report
    finally:
        if owned:await client.aclose()
