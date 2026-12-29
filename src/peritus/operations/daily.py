"""One bounded operational projection; no research, model or provider work."""
from datetime import datetime,timedelta,timezone
import asyncio
import copy
import subprocess
from zoneinfo import ZoneInfo

from psycopg.errors import QueryCanceled
from psycopg.types.json import Jsonb

from peritus.operations.records import status_on

ZONE=ZoneInfo('Asia/Shanghai')
VERSION='collection_daily_v1'
DAYS=7
UNITS=('collector.service','archive.timer','archive.service','backup.timer','backup.service',
    'monitor.timer','monitor.service','integrity.timer','integrity.service','screen.timer',
    'research.timer','research.service','research-job.timer','research-job.service',
    'inference.service','research-tools.service','executor.service','signer.service')
REQUIRED_ACTIVE=('collector.service','archive.timer','backup.timer','monitor.timer','integrity.timer')
REQUIRED_JOBS=('archive.service','backup.service','monitor.service','integrity.service')


def service_health():
    """Fixed public systemd properties; never environment, command lines or logs."""
    try:
        result=subprocess.run(['/usr/bin/systemctl','show',*('peritus-'+name for name in UNITS),
            '--property=Id,LoadState,ActiveState,SubState,UnitFileState,Result,NRestarts,MemoryCurrent,MemoryPeak,MemoryMax,CPUUsageNSec,TasksCurrent,TasksMax'],
            capture_output=True,check=True,timeout=3,text=True)
        records=[]
        for block in result.stdout.strip().split('\n\n'):
            values=dict(line.split('=',1) for line in block.splitlines() if '=' in line)
            if values.get('Id') in {'peritus-'+name for name in UNITS}:records.append(values)
        return {'observed_at':datetime.now(timezone.utc).isoformat(),'units':records}
    except (OSError,ValueError,subprocess.SubprocessError):return {'observed_at':None,'units':[]}


def resources(previous,host,at):
    """Persist observed extrema and minute coverage, never interpolate outages."""
    result=copy.deepcopy(previous or {'minute_offsets':[],'extrema':{},'first_at':at.isoformat()})
    local=at.astimezone(ZONE);minute=local.hour*60+local.minute
    result['minute_offsets']=sorted(set(result['minute_offsets'])|{minute})
    result['last_at']=at.isoformat()
    measures={name:host.get(name) for name in ('disk_free','disk_total','memory_available','memory_total','load_1','cpu_count')}
    cpu=host.get('cpu_ticks');old=result.get('cpu_ticks')
    if cpu and old and cpu['total']>old['total'] and cpu['busy']>=old['busy']:
        measures['cpu_busy_percent']=round(100*(cpu['busy']-old['busy'])/(cpu['total']-old['total']),2)
    if cpu:result['cpu_ticks']=cpu
    for name,value in measures.items():
        if not isinstance(value,(int,float)) or isinstance(value,bool):continue
        old=result['extrema'].get(name)
        result['extrema'][name]={'current':value,'first':old.get('first',value) if old else value,'low':min(value,old['low']) if old else value,
            'high':max(value,old['high']) if old else value}
    pressure=result.setdefault('service_pressure',{})
    for unit in host.get('systemd',{}).get('units',[]):
        name=unit['Id'];old=pressure.setdefault(name,{'observed_results':[],'high':{}})
        old['observed_results']=sorted(set(old['observed_results'])|{unit.get('Result') or 'unknown'})[:16]
        for field in ('NRestarts','MemoryCurrent','MemoryPeak','CPUUsageNSec'):
            value=unit.get(field,'')
            if value.isascii() and value.isdecimal():old['high'][field]=max(old['high'].get(field,0),int(value))
        if unit.get('ActiveState')=='failed' or unit.get('Result') not in (None,'','success'):
            old.setdefault('first_failure_observed_at',at.isoformat());old['last_failure_observed_at']=at.isoformat()
    return result


async def incidents(conn,start,end):
    # The existing issue/activity records retain recovered and reopened incidents.
    rows=await (await conn.execute('''SELECT i.code,i.severity,i.summary,i.action,i.first_seen,i.last_seen,
        i.resolved_at,i.attempts,(SELECT count(*) FROM activity_log l
          WHERE l.issue_code=i.code AND l.created_at>=%s AND l.created_at<%s) AS period_events,
        coalesce((SELECT jsonb_agg(e ORDER BY created_at) FROM (SELECT importance,message,created_at
          FROM activity_log WHERE issue_code=i.code AND created_at>=%s AND created_at<%s
          ORDER BY created_at DESC LIMIT 20) e),'[]'::jsonb) AS events,
        count(*) OVER() AS total
        FROM issue i WHERE EXISTS(SELECT FROM activity_log l WHERE l.issue_code=i.code AND l.created_at>=%s AND l.created_at<%s)
          OR (i.resolved_at>=%s AND i.resolved_at<%s)
          OR (i.resolved_at IS NULL AND %s>clock_timestamp())
        ORDER BY CASE i.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,i.first_seen
        LIMIT 50''',(start,end,start,end,start,end,start,end,end))).fetchall()
    result=[]
    for row in rows:
        value=dict(row);value.pop('total')
        for key in ('first_seen','last_seen','resolved_at'):
            if isinstance(value[key],datetime):value[key]=value[key].isoformat()
        value['affected_duration_seconds']=None
        # Only a retained initial occurrence and final resolution bound duration;
        # repeated/reopened intervals cannot be inferred from issue lifetime.
        value['duration_note']='unknown; inspect recorded event times, including recovery and reopen events'
        if value['resolved_at'] and value['period_events']==len(value['events']):
            events=value['events']
            starts=[event for event in events if event['importance']=='error']
            ends=[event for event in events if event['message']=='Issue resolved.']
            if len(starts)==len(ends)==1 and datetime.fromisoformat(starts[0]['created_at'])==row['first_seen']:
                value['affected_duration_seconds']=(row['resolved_at']-row['first_seen']).total_seconds()
                value['duration_note']='retained first occurrence to recorded resolution; detection times, not inferred outage onset'
        result.append(value)
    return result,rows[0]['total'] if rows else 0


async def record(pool,settings,report,now):
    """One fresh transaction after a confirmed PostgreSQL statement timeout.

    A canceled transaction has rolled back, including the provisional monitor
    status. Never repeat delivery, capture or a cancellation by the operator.
    """
    try:
        await _record_once(pool,settings,report,now)
    except QueryCanceled as exc:
        if exc.diag.message_primary!='canceling statement due to statement timeout':
            raise
        report['daily_projection_retry']='statement_timeout'
        await asyncio.sleep(.25)
        await _record_once(pool,settings,report,now)


async def _record_once(pool,settings,report,now):
    today=now.astimezone(ZONE).date();yesterday=today-timedelta(days=1)
    async with pool.connection() as conn:
        # Never publish a fresh all-clear before the daily evidence commits.
        await status_on(conn,'collection_monitor',report['state'],
            'Local collection checks completed; inspect the daily dashboard. History acceptance remains separate.',report)
        prior=await (await conn.execute("SELECT details FROM service_status WHERE name='collection_daily' FOR UPDATE")).fetchone()
        previous=prior['details'] if prior and prior['details'].get('version')==VERSION else {}
        history={day['date']:day for day in previous.get('days',[]) if str(today-timedelta(days=DAYS-1))<=day['date']<=str(today)}
        services=await (await conn.execute("SELECT name,state,summary,updated_at,details FROM service_status WHERE name<> 'collection_daily' ORDER BY name")).fetchall()
        control=await (await conn.execute('SELECT research_running,execution_mode,authorized_capital FROM control WHERE singleton')).fetchone()
        # No reading of raw capture through the monitoring identity.
        for date in (yesterday,today):
            # A cold archive can outlast both five-second attempts. Only the
            # retried evidence query gets extra time, never status writes.
            retry=report.get('daily_projection_retry')=='statement_timeout'
            if retry:await conn.execute("SET LOCAL statement_timeout='15s'")
            evidence=(await (await conn.execute('SELECT collection_daily_evidence(%s) AS value',(date,))).fetchone())['value']
            if retry:await conn.execute('SET LOCAL statement_timeout TO DEFAULT')
            old=history.get(str(date),{})
            start=datetime.fromisoformat(evidence['begins_at']);end=datetime.fromisoformat(evidence['ends_at'])
            current,count=await incidents(conn,start,end)
            retained={item['code']:item for item in old.get('incidents',[])}
            retained.update({item['code']:item for item in current})
            evidence['incidents']=list(retained.values())[:50]
            evidence['incident_count_at_least']=max(count,len(retained))
            evidence['incidents_truncated']=count>50 or len(retained)>50
            evidence['resources']=old.get('resources',{})
            evidence['last_observation']=old.get('last_observation')
            if date==today:
                evidence['resources']=resources(evidence['resources'],report['host'],now)
                evidence['last_observation']={'observed_at':now.isoformat(),'monitor_state':report['state'],
                    'checks_failed':report['checks_failed'],'headroom':report['headroom'],
                    'services':[{**{k:row[k] for k in ('name','state','summary')},'updated_at':row['updated_at'].isoformat(),
                        **({'details':row['details']} if row['name'] in ('backup','backup_restore','chain_verifier') else {})} for row in services],
                    'systemd':report['host'].get('systemd',{'observed_at':None,'units':[]}),
                    'expected_mode':{'research':'enabled' if control['research_running'] else 'disabled',
                        'execution':control['execution_mode'],'capital':str(control['authorized_capital']),
                        'optional_baseline':'disabled in collection-only mode'},
                    'quota_limits':{key:settings.policy['capture'][key] for key in
                        ('rpc_daily_limit','rpc_monthly_limit','verification_daily_limit','reconciliation_daily_limit')}}
            history[str(date)]=evidence
        value={'version':VERSION,'generated_at':now.isoformat(),'timezone':'Asia/Shanghai',
            'notification_policy':'operator_daily_dashboard','same_host_outage_detection':False,
            'days':[history[key] for key in sorted(history,reverse=True)][:DAYS]}
        begins=previous.get('supervised_24h',{}).get('begins_at')
        if begins is None:
            begins=datetime.combine(today+timedelta(days=1),datetime.min.time(),ZONE).isoformat()
        starts=datetime.fromisoformat(begins);ends=starts+timedelta(days=1)
        observed=history.get(str(starts.astimezone(ZONE).date()))
        value['supervised_24h']={'begins_at':starts.isoformat(),'ends_at':ends.isoformat(),
            'state':'observed' if now>=ends and observed else 'pending',
            'missing_minutes':observed['missing_minutes'] if now>=ends and observed else None,
            'resource_sample_minutes':len(observed.get('resources',{}).get('minute_offsets',[])) if now>=ends and observed else None,
            'note':'Next complete supervised Shanghai calendar day; observations and sampling gaps require operator review. Not funded or research acceptance.'}
        if previous.get('supervised_24h',{}).get('state')=='observed' and observed is None:
            # Bounded daily retention must not turn an already recorded first
            # supervised observation back into a pending acceptance window.
            value['supervised_24h']=previous['supervised_24h']
        await conn.execute('''INSERT INTO service_status(name,state,summary,details)
            VALUES('collection_daily',%s,'Persisted daily collection and resource observations.',%s)
            ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,
            details=excluded.details,updated_at=clock_timestamp()''',(report['state'],Jsonb(value)))


async def read(pool,now=None):
    now=now or datetime.now(timezone.utc)
    async with pool.connection() as conn:
        row=await (await conn.execute("SELECT state,updated_at,details FROM service_status WHERE name='collection_daily'")).fetchone()
        monitor=await (await conn.execute("SELECT state,updated_at FROM service_status WHERE name='collection_monitor'")).fetchone()
        capacity=await (await conn.execute("SELECT state,updated_at,details FROM service_status WHERE name='collection_capacity'")).fetchone()
    available=bool(row and monitor and row['details'].get('version')==VERSION
        and 0<=(now-row['updated_at']).total_seconds()<=150 and 0<=(now-monitor['updated_at']).total_seconds()<=150
        and row['state'] in ('healthy','degraded') and monitor['state'] in ('healthy','degraded'))
    result=copy.deepcopy(row['details']) if row else {'version':VERSION,'timezone':'Asia/Shanghai','days':[],'generated_at':None}
    result.update(available=available,state=monitor['state'] if available else 'unavailable',as_of=now.isoformat(),
        expires_at=(min(row['updated_at'],monitor['updated_at'])+timedelta(seconds=150)).isoformat() if row and monitor else None)
    result['capacity']=None if not capacity else {'state':capacity['state'],'recorded_at':capacity['updated_at'].isoformat(),
        **{key:capacity['details'].get(key) for key in ('observed_at','artifact_bytes_per_day_at_measured_hour',
            'minimum_cache_days','free_after_eight_day_cache_extension_before_db_backup_growth',
            'protected_disk_floor_bytes','headroom_above_floor_before_further_db_backups','future_capacity_guaranteed')}}
    for day in result.get('days',[]):
        resource=day.get('resources') or {}
        samples=resource.pop('minute_offsets',[]);resource.pop('cpu_ticks',None)
        day['resources']=resource
        start=datetime.fromisoformat(day['begins_at']);end=min(datetime.fromisoformat(day['ends_at']),now)
        expected=max(0,min(1440,int((end-start).total_seconds()//60)+int(end<datetime.fromisoformat(day['ends_at']))))
        resource.update(observed_minutes=len(samples),expected_minutes=expected,missing_sample_minutes=max(0,expected-len(samples)),
            extrema_scope='observed samples only; unobserved intervals and extrema are unknown')
        free=resource.get('extrema',{}).get('disk_free')
        resource['disk_used_change_bytes']=free['first']-free['current'] if free else None
        observation=day.get('last_observation')
        if observation:
            from peritus.operations.monitor import SERVICES
            for service in observation['services']:
                maximum=300 if service['name']=='collection_integrity' else SERVICES.get(service['name'],(None,None))[0]
                age=(now-datetime.fromisoformat(service['updated_at'])).total_seconds()
                service['stale']=maximum is not None and not -5<=age<=maximum
    return result
