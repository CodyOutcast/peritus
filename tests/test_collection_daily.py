"""Operational calendar, history and failure mechanics; synthetic observations."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.operations import daily,monitor
from peritus.operations.records import issue,resolve,status
from test_auth import login
from test_capture_boundary import install_grants,ROLE
from test_collection_monitor import HOST,seed_health


def test_resource_samples_preserve_extrema_and_unknown_gaps_without_duplicate_minutes():
    at=datetime(2026,10,25,16,0,tzinfo=timezone.utc) # Shanghai midnight
    one=daily.resources(None,HOST|{'cpu_ticks':{'total':100,'busy':20}},at)
    two=daily.resources(one,HOST|{'disk_free':HOST['disk_free']-100,'cpu_ticks':{'total':200,'busy':70}},at+timedelta(seconds=30))
    final=daily.resources(two,HOST|{'memory_available':10},at+timedelta(minutes=4))
    assert final['minute_offsets']==[0,4]
    assert final['extrema']['disk_free']['low']==HOST['disk_free']-100
    assert final['extrema']['memory_available']['low']==10
    assert final['extrema']['cpu_busy_percent']['current']==50
    assert 'disk_total' not in final['extrema'] # not invented by a missing fixture value
    assert one['minute_offsets']==[0] and one['extrema']['disk_free']['low']==HOST['disk_free']


def test_service_failure_pressure_survives_later_healthy_sample():
    at=datetime.now(timezone.utc)
    host=HOST|{'systemd':{'units':[{'Id':'peritus-archive.service','Result':'oom-kill',
        'ActiveState':'failed','MemoryPeak':'100','NRestarts':'2'}]}}
    first=daily.resources(None,host,at)
    recovered=HOST|{'systemd':{'units':[{'Id':'peritus-archive.service','Result':'success',
        'ActiveState':'inactive','MemoryPeak':'20','NRestarts':'0'}]}}
    result=daily.resources(first,recovered,at+timedelta(minutes=3))
    pressure=result['service_pressure']['peritus-archive.service']
    assert pressure['observed_results']==['oom-kill','success']
    assert pressure['high']['MemoryPeak']==100 and pressure['high']['NRestarts']==2
    assert pressure['first_failure_observed_at']==at.isoformat()


@pytest.mark.asyncio
async def test_rollover_retains_previous_samples_bounds_history_and_preserves_completed_observation(settings):
    now=datetime.now(timezone.utc);today=now.astimezone(daily.ZONE).date()
    old={'version':daily.VERSION,'days':[{'date':str(today-timedelta(days=n)),
        'resources':{'minute_offsets':[3,7],'extrema':{},'first_at':now.isoformat()},
        'incidents':[],'last_observation':None} for n in range(1,10)],
        'supervised_24h':{'begins_at':(now-timedelta(days=9)).isoformat(),
            'ends_at':(now-timedelta(days=8)).isoformat(),'state':'observed','missing_minutes':2,'resource_sample_minutes':1300}}
    async with make_pool(settings.database_dsn) as pool:
        await status(pool,'collection_daily','healthy','Labeled prior daily projection',old)
        await daily.record(pool,settings,{'host':HOST,'state':'healthy','checks_failed':[],'headroom':{}},now)
        async with pool.connection() as conn:
            value=(await (await conn.execute("SELECT details FROM service_status WHERE name='collection_daily'")).fetchone())['details']
        assert len(value['days'])==7 and value['days'][-1]['date']==str(today-timedelta(days=6))
        assert value['days'][1]['resources']['minute_offsets']==[3,7]
        assert value['days'][0]['resources']['minute_offsets']!=[3,7]
        assert value['supervised_24h']==old['supervised_24h']


@pytest.mark.asyncio
async def test_actual_shanghai_calendar_counts_native_minutes_and_migration_never_discloses_raw(settings):
    now=datetime.now(timezone.utc);today=now.astimezone(daily.ZONE).date()
    start=datetime.combine(today-timedelta(days=1),datetime.min.time(),daily.ZONE).astimezone(timezone.utc)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for minute in (0,1,3):
                due=start+timedelta(minutes=minute);identity=uuid.uuid4()
                await conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,verified_remote_at)
                    VALUES(%s,'labeled daily fixture',%s,%s,10,0,now())''',(identity,str(identity),'0'*64))
                await conn.execute('''INSERT INTO snapshot_round(id,due_at,decided_at,policy_version,selected_pools,candidate_count,refreshed_count)
                    VALUES(%s,%s,%s,'labeled daily fixture','{}',0,0)''',(identity,due,due))
            value=(await (await conn.execute('SELECT collection_daily_evidence(%s) AS value',(today-timedelta(days=1),))).fetchone())['value']
        assert value['expected_minutes']==1440 and value['successful_minutes']==3 and value['missing_minutes']==1437
        assert value['begins_at'].startswith(str(start.date())+'T16:00:00')
        assert value['missing_interval_count']==2 and value['missing_intervals'][0]['minutes']==1
        assert value['audit']['observed_current_auditor_rounds']==0 and value['audit']['status'] is None
        assert value['quota']['calendar']=='UTC' and 'mint' not in json.dumps(value)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,'peritus_check');conn.execute(f'SET LOCAL ROLE {ROLE}')
        assert conn.execute('SELECT collection_daily_evidence(%s) AS value',(today,)).fetchone()['value']['date']==str(today)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():conn.execute('SELECT * FROM snapshot_round')
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():conn.execute('SELECT collection_daily_evidence(%s)',(today-timedelta(days=7),))
        conn.rollback()


@pytest.mark.asyncio
async def test_daily_history_keeps_recovery_reopen_sampling_restart_and_restore(settings,tmp_path):
    now=datetime.now(timezone.utc)
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        await issue(pool,'labeled_outage','Labeled archive outage','Inspect retained evidence')
        first=await monitor.monitor(settings,host=HOST)
        assert first['state']=='healthy'
        await resolve(pool,'labeled_outage')
        await monitor.monitor(settings,host=HOST|{'disk_free':HOST['disk_free']-123})
        await status(pool,'collection_capacity','limited','Measured capacity fixture',{'headroom_above_floor_before_further_db_backups':1234,'private_fixture':'must not leave projection'})
        value=await daily.read(pool)
        assert value['capacity']['headroom_above_floor_before_further_db_backups']==1234
        assert 'private_fixture' not in value['capacity']
        today=value['days'][0]
        assert value['available'] and len(value['days'])==2 and not value['same_host_outage_detection']
        assert today['resources']['observed_minutes']==1 and today['resources']['missing_sample_minutes']>=0
        assert today['resources']['disk_used_change_bytes']==123 and 'minute_offsets' not in today['resources']
        incident=next(row for row in today['incidents'] if row['code']=='labeled_outage')
        assert incident['resolved_at'] and any(e['message']=='Issue resolved.' for e in incident['events'])
        assert incident['affected_duration_seconds'] is not None
        assert value['supervised_24h']['state']=='pending'
        await issue(pool,'labeled_outage','Labeled reopened archive outage','Inspect original recovery')
        await monitor.monitor(settings,host=HOST)
        observed=datetime.now(timezone.utc)
        value=await daily.read(pool,observed)
        incident=next(row for row in value['days'][0]['incidents'] if row['code']=='labeled_outage')
        assert incident['resolved_at'] is None and len(incident['events'])==3
        assert incident['affected_duration_seconds'] is None
        assert not value['days'][0]['last_observation']['systemd']['units'] # missing sample is explicit
    dump=tmp_path/'daily.dump'
    subprocess.run(['pg_dump','-Fc','--no-owner','--no-privileges','-f',str(dump),settings.database_dsn],check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','-d',settings.database_dsn,str(dump)],check=True,capture_output=True,timeout=20)
    async with make_pool(settings.database_dsn) as restarted:
        restored=await daily.read(restarted,observed)
        assert restored['days']==value['days']
        stale=await daily.read(restarted,now+timedelta(seconds=151))
        assert stale['state']=='unavailable' and not stale['available'] and stale['days']


@pytest.mark.asyncio
async def test_missing_monitor_or_projection_failure_never_reuses_old_green(settings,monkeypatch):
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool);assert (await monitor.monitor(settings,host=HOST))['state']=='healthy'
        async with pool.connection() as conn:await conn.execute("DELETE FROM service_status WHERE name='collection_monitor'")
        assert not (await daily.read(pool))['available']
        assert (await monitor.monitor(settings,host=HOST))['state']=='healthy'
        async def failed(*args):raise RuntimeError('Synthetic summary failure')
        monkeypatch.setattr(daily,'record',failed)
        report=await monitor.monitor(settings,host=HOST)
        assert report['state']=='unavailable' and 'monitor_daily_summary' in report['checks_failed']
        assert (await daily.read(pool))['state']=='unavailable'
        async with pool.connection() as conn:
            assert (await (await conn.execute("SELECT resolved_at FROM issue WHERE code='monitor_daily_summary'")).fetchone())['resolved_at'] is None


def test_daily_api_is_authenticated_read_only_and_missing_checks_unavailable(client):
    assert client.get('/api/collection-summary').status_code==401
    assert login(client).status_code==303
    response=client.get('/api/collection-summary')
    assert response.status_code==200 and response.json()['available'] is False
    assert response.headers['cache-control']=='no-store'
    assert 'Collection health' in client.get('/').text
    client.portal.call(client.app.state.pool.close)
    assert client.get('/api/collection-summary').status_code==503


def test_browser_refresh_failure_and_local_expiry_clear_healthy_state(tmp_path):
    script=tmp_path/'daily-browser.cjs'
    script.write_text('''const fs=require('fs'),vm=require('vm'),assert=require('assert');
const nodes={};class Node{constructor(){this.children=[];this.textContent='';this.dataset={};}querySelectorAll(){return []}append(...x){this.children.push(...x)}replaceChildren(){this.children=[]}addEventListener(event,fn){this[event]=fn}set innerHTML(x){throw Error('Unsafe HTML')}}
for(const id of ['#collection-daily','#collection-daily-state','#collection-daily-freshness','#collection-daily-days','#collection-daily-verdict','#collection-daily-actions','#collection-daily-metrics','#collection-daily-comparison','#collection-daily-checks','#collection-daily-context','#collection-daily-details'])nodes[id]=new Node();
let now=0,fail=false,timeout,interval;
const data=JSON.parse(fs.readFileSync('tests/fixtures/collection_summary.json','utf8'));
const context={document:{querySelector:k=>nodes[k],createElement:()=>new Node()},Date,Number,performance:{now:()=>now},AbortSignal:{timeout:()=>null},
location:{assign:()=>{}},fetch:async()=>{if(fail)throw Error('lost reply');return {ok:true,status:200,json:async()=>data}},
window:{setTimeout:f=>{timeout=f},setInterval:f=>{interval=f}}};
vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);
async function settle(){for(let i=0;i<8;i++)await Promise.resolve()}
(async()=>{await settle();assert.equal(nodes['#collection-daily-state'].textContent,'WORKING');
assert.equal(nodes['#collection-daily-days'].children.length,0);
nodes['#collection-daily-details'].open=true;nodes['#collection-daily-details'].toggle();assert(nodes['#collection-daily-days'].children.length>0);
nodes['#collection-daily-details'].open=false;
now=150001;interval();assert.equal(nodes['#collection-daily-state'].textContent,'UNAVAILABLE');
now=0;await timeout();await settle();assert.equal(nodes['#collection-daily-state'].textContent,'WORKING');
fail=true;await timeout();await settle();assert.equal(nodes['#collection-daily-state'].textContent,'UNAVAILABLE');
assert.match(nodes['#collection-daily-freshness'].textContent,/refresh failed/);
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    node=Path('/home/ubuntu/peritus/local_work/runtime/node24/node-v24.22.1-linux-x64/bin/node')
    result=subprocess.run([str(node),str(script),'src/peritus/web/static/daily.js'],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr


def test_summary_distinguishes_history_recovery_current_failure_and_day_rollover(tmp_path):
    script=tmp_path/'summary-model.cjs'
    script.write_text("""const fs=require('fs'),vm=require('vm'),assert=require('assert');
const ctx={document:{querySelector:()=>null}};
vm.runInNewContext(fs.readFileSync('src/peritus/web/static/daily.js','utf8'),ctx);
const base=JSON.parse(fs.readFileSync('tests/fixtures/collection_summary.json','utf8'));
const copy=()=>JSON.parse(JSON.stringify(base)), summarize=data=>ctx.collectionSummary(data);
let d=copy(),m=summarize(d);assert.equal(m.label,'WORKING');assert.equal(m.actions.length,0);
d.state='degraded';d.days[1].missing_minutes=999;d.days[0].last_observation.checks_failed=['monitor_unrecovered_gaps','monitor_overdue_verifications'];
d.days[0].incidents=[{code:'archive_failure',summary:'Recovered',severity:'critical',resolved_at:base.as_of,events:[]}];
m=summarize(d);assert.equal(m.title,'Collection is running');assert.equal(m.label,'NEEDS REVIEW');assert.equal(m.actions.length,0);assert.equal(m.recoveries(m.today),1);assert.match(m.context,/Historical missing/);assert.match(m.context,/receipt queue status unavailable/);
d.days[0].last_observation.services.push({name:'chain_verifier',state:'observing',updated_at:base.as_of,details:{fetch_queue:0,retained_unverified:100,exhausted_without_receipt:50}});
m=summarize(d);assert.match(m.context,/0 pending fetch; 100 retained for review; 50 exhausted/);assert(!m.context.includes('quota-paused'));
d.days[0].last_observation.services.at(-1).state='paused';m=summarize(d);assert.match(m.context,/quota-paused/);assert(!m.context.includes('0 pending fetch'));
d.days[0].incidents[0].resolved_at=null;d.days[0].incidents[0].action='Review archive';
d.days[0].incidents[0].events=[{message:'Issue resolved.',created_at:base.as_of}];
m=summarize(d);assert.equal(m.recoveries(m.today),1);assert.equal(m.actions[0].group,'archive');
d=copy();d.days[0].resources.last_at='2026-10-27T00:00:00Z';m=summarize(d);assert.equal(m.actions[0].group,'resources');assert.equal(m.metrics.disk_free,undefined);
d=copy();d.days[0].last_actual_success='2026-10-27T02:00:00Z';m=summarize(d);assert.equal(m.title,'Collection needs attention');assert.equal(m.label,'CHECK NOW');assert.equal(m.actions[0].group,'capture');
d=copy();d.days[0].last_observation.checks_failed=['monitor_disk','monitor_clock','monitor_memory','monitor_backup'];
m=summarize(d);assert.equal(m.title,'Collection timing needs attention');assert.equal(m.actions.length,3);assert.equal(m.actions[0].group,'clock');
d=copy();d.capacity={recorded_at:base.as_of,headroom_above_floor_before_further_db_backups:1.65*1073741824};m=summarize(d);assert.equal(m.actions[0].group,'capacity');assert.equal(m.label,'NEEDS REVIEW');
d.capacity.recorded_at='2026-10-20T00:00:00Z';m=summarize(d);assert.equal(m.actions.length,0);
d=copy();d.as_of=d.expires_at;m=summarize(d);assert.equal(m.label,'UNAVAILABLE');assert.equal(m.collecting,false);
d=copy();d.available=false;assert.equal(summarize(d).label,'UNAVAILABLE');
d=copy();d.days[0].last_observation.observed_at='2026-10-27T00:00:00Z';assert.equal(summarize(d).label,'UNAVAILABLE');
// First check after Shanghai midnight may still retain only yesterday's sample.
d=copy();d.as_of='2026-10-27T16:00:20Z';d.expires_at='2026-10-27T16:02:00Z';d.days[0].last_observation.observed_at='2026-10-27T15:59:50Z';d.days[0].last_observation.services[0].updated_at='2026-10-27T15:59:50Z';d.days[0].last_actual_success='2026-10-27T15:59:00Z';d.days[0].resources.last_at='2026-10-27T15:59:50Z';
m=summarize(d);assert.equal(m.collecting,true);assert.equal(m.today,undefined);assert.equal(m.yesterday.date,'2026-10-27');assert.match(m.context,/first scheduled check/);
d.days=[];m=summarize(d);assert.equal(m.label,'UNAVAILABLE');
""")
    node=Path('/home/ubuntu/peritus/local_work/runtime/node24/node-v24.22.1-linux-x64/bin/node')
    result=subprocess.run([str(node),str(script)],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr


@pytest.mark.asyncio
@pytest.mark.parametrize('failure,attempts,available',[
    ('transient',2,True),('persistent',2,False),('canceled',1,False),('invalid',1,False)])
async def test_daily_timeout_retries_only_a_rolled_back_projection(settings,monkeypatch,failure,attempts,available):
    original=daily.incidents
    observed=[]
    execute=psycopg.AsyncConnection.execute
    async def observe(conn,query,*args,**kwargs):
        if isinstance(query,str) and query.startswith('SELECT collection_daily_evidence('):
            observed.append((await (await execute(conn,'SHOW statement_timeout')).fetchone())['statement_timeout'])
        return await execute(conn,query,*args,**kwargs)
    monkeypatch.setattr(psycopg.AsyncConnection,'execute',observe)
    seen=[]
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        await status(pool,'collection_monitor','unavailable','Previous unavailable check')
        async def inject(conn,start,end):
            assert (await (await conn.execute('SHOW statement_timeout')).fetchone())['statement_timeout']=='5s'
            if not seen or failure=='persistent':
                # Check isolation through a separate connection before allowing a
                # successful retry. Neither a partial report nor a healthy status
                # may escape from the canceled transaction.
                async with pool.connection() as observer:
                    assert (await (await observer.execute("SELECT state FROM service_status WHERE name='collection_monitor'")).fetchone())['state']=='unavailable'
                seen.append('attempt')
                if failure=='invalid':raise ValueError('permanent fixture error')
                if failure=='canceled':raise psycopg.errors.QueryCanceled('operator cancellation')
                await conn.execute("SET LOCAL statement_timeout='10ms'")
                await conn.execute("SELECT pg_sleep(0.2)")
            if len(seen)==1:seen.append('retry')
            return await original(conn,start,end)
        monkeypatch.setattr(daily,'incidents',inject)
        report=await monitor.monitor(settings,host=HOST)
        data=await daily.read(pool)
        assert observed==['5s']+(['15s']*(2 if available else 1) if attempts==2 else [])
        assert len(seen)==attempts and data['available']==available
        assert ('monitor_daily_summary' in report['checks_failed'])!=available
        assert (report.get('daily_projection_retry')=='statement_timeout')==(attempts==2)
        if available:
            assert report['state']=='healthy' and data['days'][0]['resources']['observed_minutes']==1
        else:
            assert report['state']=='unavailable' and not report['funded_monitoring_ready']
