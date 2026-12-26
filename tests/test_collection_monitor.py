from datetime import datetime,timedelta,timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.operations import monitor as subject
from peritus.operations.records import issue,resolve,status
from test_capture_boundary import install_grants,ROLE


HOST={'disk_free':20*1024**3,'memory_available':1024**3,'clock_synchronized':True}


def healthy(now):
    return {'database_at':now.isoformat(),'snapshot_minutes':60,'future_rounds':False,
        'overdue_archives':0,'unrecovered_gaps':0,'overdue_verifications':0,'rpc_daily':0,'rpc_monthly':0,
        'verification_backlog':{'retained':0,'missing_signature':0,'exhausted':0,'fetchable':0,'oldest_fetchable_seconds':None},
        'shadow_protection_required':False,'execution_protection_required':False}


@pytest.mark.parametrize('change,expected',[
    ('stale','monitor_collector'),('future','monitor_clock'),('unsynced','monitor_clock'),
    ('missing_minute','monitor_snapshot_minutes'),('disk','monitor_disk'),('quota','monitor_rpc'),
    ('archive','monitor_overdue_archives'),('paused','monitor_snapshot_collector')])
def test_independent_health_rejects_fresh_but_paused_stale_or_incomplete_capture(change,expected):
    from peritus.settings import load_settings
    settings=load_settings();now=datetime.now(timezone.utc);h=healthy(now);host=dict(HOST)
    services={name:{'updated_at':now,'state':state} for name,(_,state) in subject.SERVICES.items()}
    services['collection_integrity']={'updated_at':now,'state':'waiting'}
    assert subject.failures(settings,h,services,host,now)=={}
    if change=='stale':services['collector']['updated_at']=now-timedelta(seconds=90,microseconds=1)
    elif change=='future':h['database_at']=(now+timedelta(seconds=6)).isoformat()
    elif change=='unsynced':host['clock_synchronized']=False
    elif change=='missing_minute':h['snapshot_minutes']=59
    elif change=='disk':host['disk_free']=settings.policy['collection']['local_disk_floor_bytes']-1
    elif change=='quota':h['rpc_monthly']=settings.policy['capture']['rpc_monthly_limit']*9//10
    elif change=='archive':h['overdue_archives']=1
    elif change=='paused':services['snapshot_collector']['state']='paused'
    assert expected in subject.failures(settings,h,services,host,now)


@pytest.mark.parametrize('change,severity',[('fresh','warning'),('stale','critical'),('unknown','critical'),('expired','critical')])
def test_budget_pause_is_distinguished_from_failed_or_stale_supervision(change,severity):
    from peritus.settings import load_settings
    now=datetime.now(timezone.utc)
    services={name:dict(updated_at=now,state=state) for name,(_,state) in subject.SERVICES.items()}
    services['collection_integrity']=dict(updated_at=now,state='waiting')
    row=services['chain_verifier'];row.update(state='paused',details=dict(reason='rpc_budget',
        budget_scope='verification',resumes_at=(now+timedelta(hours=1)).isoformat()))
    if change=='stale':row['updated_at']=now-timedelta(seconds=91)
    if change=='unknown':row['details']['reason']='unknown'
    if change=='expired':row['details']['resumes_at']=(now-timedelta(seconds=1)).isoformat()
    bad=subject.failures(load_settings(),healthy(now),services,HOST,now)
    assert bad['monitor_chain_verifier'][0]==severity
    assert subject.funded_ready({'state':'degraded','updated_at':now,'details':{}},now) is False


async def seed_health(pool):
    async with pool.connection() as conn:
        now=(await (await conn.execute('SELECT now() AS now')).fetchone())['now']
        # Supply the next settling minute too. The database clock can roll
        # over between seeding and the second independent monitor check.
        for offset in range(1,62):
            due=now.replace(second=0,microsecond=0)-timedelta(minutes=offset);identity=uuid.uuid4()
            await conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,verified_remote_at)
                VALUES(%s,'fixture',%s,%s,0,0,now())''',(identity,str(identity),'0'*64))
            await conn.execute('''INSERT INTO snapshot_round(id,decided_at,due_at,policy_version,selected_pools,candidate_count,refreshed_count)
                VALUES(%s,%s,%s,'labeled-monitor-fixture','{}',0,0)''',(identity,due,due))
    for name,(_,state) in subject.SERVICES.items():await status(pool,name,state,'Labeled monitor fixture only')
    await status(pool,'collection_integrity','waiting','Labeled monitor fixture only')


@pytest.mark.asyncio
async def test_actual_aggregate_window_and_guarded_health_do_not_accept_uptime_as_data(settings):
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        report=await subject.inspect(pool,settings,HOST,datetime.now(timezone.utc))
        assert report['state']=='healthy'
        assert report['health']['snapshot_minutes']==60
        assert report['research_data_accepted'] is False and report['trading_authorized'] is False
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM snapshot_round WHERE due_at=date_trunc('minute',now())-interval '30 minutes'")
        report=await subject.inspect(pool,settings,HOST,datetime.now(timezone.utc))
        assert report['checks_failed']==['monitor_snapshot_minutes']
        async with pool.connection() as conn:
            assert (await (await conn.execute("SELECT resolved_at FROM issue WHERE code='monitor_snapshot_minutes'")).fetchone())['resolved_at'] is None


@pytest.mark.asyncio
async def test_delayed_monitor_start_ages_fresh_heartbeats_at_observation_and_probes_current_database_clock(settings):
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        started=datetime.now(timezone.utc)-timedelta(seconds=20)
        report=await subject.inspect(pool,settings,HOST,started)
        assert report['checks_failed']==[]
        sample=report['health']['clock_observation']
        observed=datetime.fromisoformat(report['as_of'])
        assert observed>started+timedelta(seconds=19)
        assert datetime.fromisoformat(sample['begins_at'])<=datetime.fromisoformat(sample['database_at'])<=observed
        await status(pool,'collector','observing','Labeled stale fixture')
        async with pool.connection() as conn:
            await conn.execute("UPDATE service_status SET updated_at=clock_timestamp()-interval '91 seconds' WHERE name='collector'")
        assert 'monitor_collector' in (await subject.inspect(pool,settings,HOST,started))['checks_failed']


@pytest.mark.parametrize('skew,elapsed,failed',[(0,0.1,False),(6,0.1,True),(-6,0.1,True),(0,6,True),(4.9,0.4,True)])
def test_clock_probe_retains_five_second_limit_and_rejects_uncertain_or_slow_observation(skew,elapsed,failed):
    from peritus.settings import load_settings
    now=datetime.now(timezone.utc)
    services={name:{'updated_at':now,'state':state} for name,(_,state) in subject.SERVICES.items()}
    services['collection_integrity']={'updated_at':now,'state':'ready'}
    sample={'begins_at':(now-timedelta(seconds=elapsed)).isoformat(),'ends_at':now.isoformat(),
        'database_at':(now-timedelta(seconds=elapsed/2)+timedelta(seconds=skew)).isoformat()}
    bad=subject.failures(load_settings(),healthy(now-timedelta(seconds=20)),services,HOST,now,clock_sample=sample)
    assert ('monitor_clock' in bad)==failed


@pytest.mark.asyncio
async def test_lost_delivery_reply_restore_and_recovery_preserve_original_revision_and_retry(settings,tmp_path):
    sent=[];fail=True;now=datetime.now(timezone.utc)
    async def handler(request):
        sent.append(json.loads(request.content))
        if fail:raise httpx.ReadTimeout('private receiver token must never escape',request=request)
        return httpx.Response(204)
    async with make_pool(settings.database_dsn) as pool:
        await issue(pool,'fixture_outage','Reviewed fixture outage','Inspect fixture','critical')
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await subject.deliver(pool,client,'https://receiver.invalid/private-token',now)=={'delivered':0,'failed':1}
        await issue(pool,'fixture_outage','Reviewed fixture outage','Inspect fixture','critical')
    dump=tmp_path/'monitor.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=20)
    fail=False
    async with make_pool(settings.database_dsn) as pool:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await subject.deliver(pool,client,'https://receiver.invalid/private-token',now+timedelta(seconds=299))=={'delivered':0,'failed':0}
            assert len(sent)==1
            assert await subject.deliver(pool,client,'https://receiver.invalid/private-token',now+timedelta(seconds=301))=={'delivered':1,'failed':0}
            assert sent[0]==sent[1]
            await resolve(pool,'fixture_outage')
            assert await subject.deliver(pool,client,'https://receiver.invalid/private-token',now+timedelta(seconds=602))=={'delivered':1,'failed':0}
            assert sent[-1]['state']=='resolved' and sent[-1]['revision']==2
            assert sent[-1]['delivery_id']!=sent[0]['delivery_id']
            await issue(pool,'fixture_outage','Reviewed fixture outage','Inspect fixture','critical')
            assert await subject.deliver(pool,client,'https://receiver.invalid/private-token',now+timedelta(seconds=903))=={'delivered':1,'failed':0}
            assert sent[-1]['state']=='open' and sent[-1]['revision']==3


@pytest.mark.asyncio
async def test_changed_incident_during_delivery_cannot_acknowledge_new_revision(settings):
    now=datetime.now(timezone.utc)
    async with make_pool(settings.database_dsn) as pool:
        await issue(pool,'fixture','Original reviewed incident','Original action')
        async def handler(request):
            await issue(pool,'fixture','Revised reviewed incident','New action','critical')
            return httpx.Response(204)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await subject.deliver(pool,client,'https://receiver.invalid',now)
        async with pool.connection() as conn:
            row=await (await conn.execute("SELECT * FROM issue WHERE code='fixture'")).fetchone()
            assert row['alert_revision']==2 and row['alert_delivered_revision'] is None


@pytest.mark.asyncio
async def test_database_loss_still_posts_explicit_unavailable_heartbeat_without_secrets(settings):
    posts=[]
    def handler(request):posts.append(json.loads(request.content));return httpx.Response(204)
    settings=settings.model_copy(update={'database_dsn':'dbname=peritus_test user=ubuntu host=/nonexistent/fixture/socket connect_timeout=1',
        'monitor_heartbeat_url':SecretStr('https://receiver.invalid/private-token')})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        report=await subject.monitor(settings,client=client,host=HOST)
    assert report['state']=='unavailable' and report['heartbeat_delivered'] is True
    assert len(posts)==1 and posts[0]['checks_failed']==['monitor_database']
    assert 'private-token' not in json.dumps(report) and 'nonexistent' not in json.dumps(posts)


@pytest.mark.asyncio
async def test_collection_monitor_uses_dashboard_without_destinations_and_busy_duplicate_cannot_emit_false_heartbeat(settings):
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        report=await subject.monitor(settings,host=HOST)
        assert report['state']=='healthy' and 'monitor_delivery' not in report['checks_failed']
        assert report['notification_policy']=='daily_dashboard' and report['funded_monitoring_ready'] is False
        assert report['alerts_configured'] is False and report['heartbeat_configured'] is False
        async with pool.connection() as conn:
            assert not await (await conn.execute("SELECT code FROM issue WHERE code='monitor_delivery' AND resolved_at IS NULL")).fetchone()
        async with pool.connection() as conn:
            await conn.execute('SELECT pg_advisory_lock(%s)',(subject.LOCK,));await conn.commit()
            report=await subject.monitor(settings,host=HOST)
            assert report=={'state':'busy'}
            await conn.execute('SELECT pg_advisory_unlock(%s)',(subject.LOCK,));await conn.commit()


@pytest.mark.asyncio
async def test_removing_optional_receivers_resolves_old_delivery_issues_and_keeps_history(settings):
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        for code in ('monitor_delivery','monitor_alert_delivery','monitor_heartbeat_delivery'):
            await issue(pool,code,'Labeled previous delivery incident','Inspect previous receiver')
        report=await subject.monitor(settings,host=HOST)
        assert report['state']=='healthy' and not subject.funded_ready(
            {'state':report['state'],'details':report,'updated_at':datetime.now(timezone.utc)},datetime.now(timezone.utc))
        async with pool.connection() as conn:
            rows=await (await conn.execute("SELECT code,resolved_at FROM issue WHERE code LIKE 'monitor_%%delivery'")).fetchall()
            assert len(rows)==3 and all(row['resolved_at'] is not None for row in rows)
            assert (await (await conn.execute("SELECT count(*) AS n FROM activity_log WHERE message='Issue resolved.'")).fetchone())['n']==3


def test_funded_monitoring_requires_current_external_delivery_evidence():
    now=datetime.now(timezone.utc)
    details={'version':'peritus_heartbeat_v1','alerts_configured':True,'heartbeat_configured':True,
        'heartbeat_delivered':True,'funded_monitoring_ready':True,'checks_failed':[]}
    row={'state':'healthy','updated_at':now,'details':details}
    assert subject.funded_ready(row,now)
    assert not subject.funded_ready(None,now)
    assert not subject.funded_ready(row,now+timedelta(seconds=151))
    assert not subject.funded_ready(row,now-timedelta(seconds=1))
    assert not subject.funded_ready(row|{'state':'degraded'},now)
    for key in details:
        assert not subject.funded_ready(row|{'details':{k:v for k,v in details.items() if k!=key}},now)


@pytest.mark.asyncio
@pytest.mark.parametrize('destination',['monitor_alert_url','monitor_heartbeat_url'])
async def test_one_optional_receiver_does_not_require_the_other(settings,destination):
    settings=settings.model_copy(update={destination:SecretStr('https://receiver.invalid/fixture')})
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(204))) as client:
            report=await subject.monitor(settings,client=client,host=HOST)
        assert report['state']=='healthy' and report['funded_monitoring_ready'] is False
        assert 'monitor_delivery' not in report['checks_failed']


@pytest.mark.asyncio
async def test_required_funded_monitoring_still_reports_absent_receivers(settings,monkeypatch):
    original=subject.inspect
    async def exposed(*args):
        report=await original(*args)
        report['health']['execution_protection_required']=True
        return report
    monkeypatch.setattr(subject,'inspect',exposed)
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        report=await subject.monitor(settings,host=HOST)
        assert report['state']=='degraded' and 'monitor_delivery' in report['checks_failed']
        async with pool.connection() as conn:
            assert (await (await conn.execute("SELECT resolved_at FROM issue WHERE code='monitor_delivery'")).fetchone())['resolved_at'] is None


@pytest.mark.asyncio
async def test_receivers_cannot_redirect_or_receive_non_https_and_raw_response_never_escapes():
    seen=[]
    def handler(request):seen.append(request.url);return httpx.Response(302,headers={'Location':'https://other.invalid'},text='private-error')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError,match='HTTPS'):await subject.post(client,'http://receiver.invalid',{})
        with pytest.raises(ValueError,match='refused') as exc:await subject.post(client,'https://receiver.invalid',{})
        assert len(seen)==1 and 'private-error' not in str(exc.value)


def test_monitor_aggregate_and_incident_delivery_work_with_actual_check_grants_only(database):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,'peritus_check');conn.execute(f'SET LOCAL ROLE {ROLE}')
            health=conn.execute('SELECT collection_health() AS health').fetchone()['health']
            assert set(health)==set(healthy(datetime.now(timezone.utc)))
            conn.execute("INSERT INTO issue(code,severity,summary,action) VALUES('fixture','warning','Reviewed fixture','Inspect')")
            conn.execute("UPDATE issue SET alert_attempt_revision=alert_revision,alert_attempted_at=now() WHERE code='fixture'")
            conn.execute("UPDATE issue SET resolved_at=now() WHERE code='fixture'")
            assert conn.execute("SELECT alert_revision FROM issue WHERE code='fixture'").fetchone()['alert_revision']==2
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT * FROM snapshot_round')
        finally:conn.rollback()


def test_monitor_environment_allowlist_does_not_inherit_provider_or_storage_keys():
    spec=importlib.util.spec_from_file_location('peritus_monitor_configure',Path('deploy/configure.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    common={'PERITUS_CONFIG_FILE':'/fixture/config','PERITUS_DATA_DIR':'/fixture/data','DEEPINFRA_API_KEY':'private-fixture'}
    values={'HELIUS_API_KEY':'private-fixture','DEEPSEEK_API_KEY':'private-fixture','COS_SECRET_KEY':'private-fixture',
        'PERITUS_ALERT_WEBHOOK_URL':'https://receiver.invalid/fixture'}
    environment=module.monitor_environment(common,values)
    assert set(environment)=={'PERITUS_CONFIG_FILE','PERITUS_DATA_DIR','PERITUS_DATABASE_DSN',
        'PERITUS_ALERT_WEBHOOK_URL','PERITUS_HEARTBEAT_URL'}
    assert 'private-fixture' not in json.dumps(environment)


@pytest.mark.asyncio
async def test_failed_alert_delivery_stays_degraded_during_original_retry_wait(settings):
    settings=settings.model_copy(update={'monitor_alert_url':SecretStr('https://alerts.invalid/private-token'),
        'monitor_heartbeat_url':SecretStr('https://heartbeat.invalid/private-token')})
    posts=[]
    def handler(request):
        posts.append(request)
        return httpx.Response(503 if request.url.host=='alerts.invalid' else 204,text='private fixture response')
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        await issue(pool,'fixture','Reviewed fixture','Inspect fixture')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first=await subject.monitor(settings,client=client,host=HOST)
        assert first['state']=='degraded' and 'monitor_alert_delivery' in first['checks_failed']
        second=await subject.monitor(settings,client=client,host=HOST)
        assert second['state']=='degraded'
        assert 'monitor_alert_delivery' in second['checks_failed']
        assert 'private-token' not in json.dumps(second) and 'private fixture' not in json.dumps(second)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            row=await (await conn.execute("SELECT alert_revision,resolved_at FROM issue WHERE code='monitor_alert_delivery'")).fetchone()
            assert row['resolved_at'] is None and row['alert_revision']==1


@pytest.mark.asyncio
async def test_collection_only_maintenance_retains_incidents_without_running_strategy_review(settings,monkeypatch):
    from peritus.operations import maintenance
    from peritus.research import revalidation
    async def forbidden(*args):raise AssertionError('Optional research must stay off in collection-only mode')
    monkeypatch.setattr(maintenance,'seed_history',forbidden)
    monkeypatch.setattr(revalidation,'review',forbidden)
    result=await maintenance.maintain(settings)
    assert result['scope']=='collection_only'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_review')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_heartbeat_failure_is_visible_in_persisted_health_and_recovery_resolves_original_incident(settings):
    settings=settings.model_copy(update={'monitor_alert_url':SecretStr('https://alerts.invalid/private-token'),
        'monitor_heartbeat_url':SecretStr('https://heartbeat.invalid/private-token')})
    fail=True
    def handler(request):
        return httpx.Response(503 if fail and request.url.host=='heartbeat.invalid' else 204,
            text='private fixture receiver error')
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first=await subject.monitor(settings,client=client,host=HOST)
            assert first['state']=='degraded' and first['heartbeat_delivered'] is False
            assert 'monitor_heartbeat_delivery' in first['checks_failed']
            async with pool.connection() as conn:
                stored=await (await conn.execute("SELECT state,details FROM service_status WHERE name='collection_monitor'")).fetchone()
                assert stored['state']=='degraded' and stored['details']==first
                incident=await (await conn.execute("SELECT * FROM issue WHERE code='monitor_heartbeat_delivery'")).fetchone()
                assert incident['resolved_at'] is None and incident['alert_revision']==1
            fail=False
            recovered=await subject.monitor(settings,client=client,host=HOST)
            assert recovered['state']=='healthy' and recovered['heartbeat_delivered'] is True
            async with pool.connection() as conn:
                incident=await (await conn.execute("SELECT * FROM issue WHERE code='monitor_heartbeat_delivery'")).fetchone()
                assert incident['resolved_at'] is not None and incident['alert_revision']==2
                stored=await (await conn.execute("SELECT state,details FROM service_status WHERE name='collection_monitor'")).fetchone()
                assert stored['state']=='healthy' and stored['details']==recovered
            assert 'private-token' not in json.dumps(first) and 'private fixture' not in json.dumps(first)


@pytest.mark.asyncio
async def test_overdue_categories_partition_backlog_and_fetch_alert_is_independent(settings):
    async with make_pool(settings.database_dsn) as pool:
        await seed_health(pool)
        async with pool.connection() as conn:
            linked=(await (await conn.execute('SELECT id FROM artifact LIMIT 1')).fetchone())['id']
            for i,(artifact,attempts,signature,minutes) in enumerate([
                    (linked,8,None,20),(None,8,'seen',20),(None,1,None,24),
                    (None,1,'seen',21),(None,7,'seen',27),(None,0,'seen',12)],1):
                await conn.execute("""INSERT INTO market(mint,source,first_seen,last_seen,migration_signature,
                    verification_artifact,verification_attempts) VALUES(%s,'fixture',now()-%s*interval '1 minute',now(),%s,%s,%s)""",
                    (str(i)*32,minutes,signature,artifact,attempts))
        report=await subject.inspect(pool,settings,HOST,datetime.now(timezone.utc))
        health=report['health'];q=health['verification_backlog']
        assert health['overdue_verifications']==5==sum(q[k] for k in ('retained','missing_signature','exhausted','fetchable'))
        assert q['fetchable']==2 and 1620<=q['oldest_fetchable_seconds']<1680
        assert q['retained']==q['missing_signature']==q['exhausted']==1
        assert set(report['checks_failed'])=={'monitor_overdue_verifications','monitor_verification_fetch'}
        async with pool.connection() as conn:
            await conn.execute("UPDATE market SET verification_attempts=8 WHERE migration_signature IS NOT NULL")
        report=await subject.inspect(pool,settings,HOST,datetime.now(timezone.utc))
        assert report['checks_failed']==['monitor_overdue_verifications']
        assert report['health']['verification_backlog']['oldest_fetchable_seconds'] is None
