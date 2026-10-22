"""Independent bounded collection checks and at-least-once incident delivery.

External receivers must accept this JSON contract and deduplicate delivery_id.
The heartbeat receiver must alert on missing POSTs, even when this host/DB fails.
No raw capture, research, model/provider credentials or exception text is sent.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urlsplit

import httpx
from peritus.db import make_pool
from peritus.operations.records import issue, resolve, status

LOCK=71933538
SERVICES={'collector':(90,'observing'),'chain_verifier':(90,'observing'),
    'snapshot_collector':(150,'observing'),'discovery_reconciliation':(1200,'observing'),
    'archive':(180,'healthy'),'backup':(129600,'archived')}
ALERT_BATCH=10
RETRY_SECONDS=300
HEALTH_CODES={'monitor_'+name for name in SERVICES}|{'monitor_clock','monitor_disk','monitor_memory',
    'monitor_snapshot_minutes','monitor_overdue_archives','monitor_unrecovered_gaps',
    'monitor_overdue_verifications','monitor_rpc','monitor_collection_integrity'}


def host_health(settings):
    try:
        result=subprocess.run(['/usr/bin/timedatectl','show','-p','NTPSynchronized','--value'],
            capture_output=True,timeout=3,check=True)
        synced=result.stdout.strip()==b'yes'
    except (OSError,subprocess.SubprocessError):synced=False
    memory={line.split(':')[0]:int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()}
    return {'disk_free':shutil.disk_usage(settings.data_dir).free,
        'memory_available':memory['MemAvailable'],'clock_synchronized':synced}


def failures(settings,health,services,host,now):
    """Current health is distinct from historical completeness/data acceptance."""
    bad={}
    for name,(seconds,expected) in SERVICES.items():
        row=services.get(name)
        age=(now-row['updated_at']).total_seconds() if row else None
        if row is None or age < -5 or age>seconds or row['state']!=expected:
            bad['monitor_'+name]=('critical',f'{name} heartbeat is missing, stale or unhealthy.',
                'Inspect the supervised service and preserve original evidence; missing observations remain gaps.')
    integrity=services.get('collection_integrity')
    if (not integrity or not -5<=(now-integrity['updated_at']).total_seconds()<=300
        or integrity['state'] not in ('ready','waiting')):
        bad['monitor_collection_integrity']=('warning','Scheduled native integrity checks are missing, stale or failed.',
            'Inspect peritus-integrity.timer and its supervised task. Elapsed capture uptime cannot establish usable audited days.')
    database_at=datetime.fromisoformat(health['database_at'])
    if abs((now-database_at).total_seconds())>5 or not host['clock_synchronized'] or health['future_rounds']:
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
        services={row['name']:row for row in await (await conn.execute('SELECT name,state,updated_at FROM service_status')).fetchall()}
    bad=failures(settings,health,services,host,now)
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
                        if alerts and heartbeat:await resolve(pool,'monitor_delivery')
                        else:
                            await issue(pool,'monitor_delivery','External monitoring delivery is not configured.',
                                'Configure and test both HTTPS incident and independent missing-heartbeat receivers; local status alone is insufficient.')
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
                        else:report['heartbeat_delivered']=False
                        await status(pool,'collection_monitor',report['state'],
                            'Independent collection checks completed; history acceptance remains separate.',report)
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
