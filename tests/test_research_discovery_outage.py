"""Fresh confirmed discovery-only outages outside frozen data do not discard historical work.
Labelled DB fixtures only; no providers, trading or financial acceptance.
"""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import copy
import hashlib

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.operations.research_control import identities
from peritus.operations.monitor import funded_ready
from test_research_controls import approve,health
from test_research_operational_monitor import WARNINGS

SUMMARY='Disconnected; waiting for bounded reconnect. Missing observations remain a coverage gap.'

def outage(database):
    source,auditor=identities(Path.cwd());approve(database,source,auditor)
    data=health(database,auditor);now=datetime.now(timezone.utc)
    data['history_exception']={'version':'near_complete_discovery_v2','eligible':True,
        'policy_sha256':hashlib.sha256(Path('config/research/observed_cohort_policy.json').read_bytes()).hexdigest(),
        'development_dates':data['development_dates'],'begins_at':data['development_begins_at'],'ends_at':data['development_ends_at'],
        'complete_history_accepted':False,'qualification_eligible':False,'trading_authorized':False}
    details={'version':'peritus_heartbeat_v1','checks_failed':WARNINGS+['monitor_collector'],
        'health':{'snapshot_minutes':60,'shadow_protection_required':False,'execution_protection_required':False}}
    with psycopg.connect(database) as c:
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
        c.execute("UPDATE service_status SET state='degraded',details=%s WHERE name='collection_monitor'",(Jsonb(details),))
        c.execute("INSERT INTO service_status(name,state,summary) VALUES('collector','degraded',%s)",(SUMMARY,))
        c.execute("INSERT INTO coverage_gap(source,started_at,reason) VALUES('pumpportal',%s,'stream_disconnect; backfill required')",(now-timedelta(minutes=2),))
    return source,data,details


def result(c):return c.execute('SELECT research_graph_health()').fetchone()[0]


def test_known_current_discovery_reconnect_preserves_frozen_research_but_not_live_or_funded_health(database):
    source,_,_=outage(database)
    with psycopg.connect(database) as c:
        before=c.execute('SELECT source,pool,started_at,ended_at,reason FROM coverage_gap').fetchall()
        v=result(c)
        assert v['frozen_scope_discovery_outage'] and v['monitor_state']=='healthy'
        assert v['monitor_overall_state']=='degraded' and 'monitor_collector' in v['monitor_checks_failed']
        assert not v['qualification_eligible'] and not v['trading_authorized']
        assert c.execute('SELECT research_enable_blockers(%s,%s)',(source,v['data']['auditor_hash'])).fetchone()[0]==[]
        assert not c.execute("SELECT has_function_privilege('peritus_model','research_frozen_discovery_available_v1()','EXECUTE')").fetchone()[0]
        assert c.execute('SELECT source,pool,started_at,ended_at,reason FROM coverage_gap').fetchall()==before
        row=c.execute("SELECT state,updated_at,details FROM service_status WHERE name='collection_monitor'").fetchone()
        assert not funded_ready(dict(zip(('state','updated_at','details'),row)),datetime.now(timezone.utc))
        assert c.execute('SELECT count(*) FROM strategy_trial').fetchone()==(0,)


@pytest.mark.parametrize('fault',['stale_collector','unknown_collector','unknown_gap','pool_gap','overlap_gap','no_gap',
    'snapshot_missing','shadow','funded','stale_capture','stale_monitor','stale_integrity',
    'wrong_policy','wrong_auditor','ineligible','future_scope','malformed_scope','wrong_dates','true_history',
    'bad_data','bad_monitor_version','unknown_check','disk','memory','clock','archive','capture'])
def test_only_exact_fresh_out_of_window_discovery_outage_is_available(database,fault):
    _,data,details=outage(database)
    with psycopg.connect(database) as c:
        if fault=='stale_collector':c.execute("UPDATE service_status SET updated_at=now()-interval '91 seconds' WHERE name='collector'")
        elif fault=='unknown_collector':c.execute("UPDATE service_status SET summary='unknown disconnect' WHERE name='collector'")
        elif fault=='unknown_gap':c.execute("UPDATE coverage_gap SET reason='unknown'")
        elif fault=='pool_gap':c.execute("UPDATE coverage_gap SET pool='labeled-unknown-pool'")
        elif fault=='overlap_gap':c.execute('UPDATE coverage_gap SET started_at=%s',(datetime.fromisoformat(data['development_ends_at'])-timedelta(seconds=1),))
        elif fault=='no_gap':c.execute('DELETE FROM coverage_gap')
        elif fault=='snapshot_missing':details['health']['snapshot_minutes']=59
        elif fault=='shadow':details['health']['shadow_protection_required']=True
        elif fault=='funded':details['health']['execution_protection_required']=True
        elif fault in ('stale_capture','stale_monitor','stale_integrity'):
            name={'stale_capture':'snapshot_collector','stale_monitor':'collection_monitor','stale_integrity':'collection_integrity'}[fault]
            c.execute("UPDATE service_status SET updated_at=now()-interval '151 seconds' WHERE name=%s",(name,))
        elif fault=='wrong_policy':data['history_exception']['policy_sha256']='f'*64
        elif fault=='wrong_auditor':data['auditor_hash']='f'*64
        elif fault=='ineligible':data['history_exception']['eligible']=False
        elif fault=='future_scope':data['development_ends_at']=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        elif fault=='malformed_scope':data['development_ends_at']='unknown'
        elif fault=='wrong_dates':data['development_dates']=[]
        elif fault=='true_history':data['history_exception']['complete_history_accepted']=True
        elif fault=='bad_data':data['integrity_failure_rounds']=1
        elif fault=='bad_monitor_version':details['version']='unknown'
        else:details['checks_failed'].append({'disk':'monitor_disk','memory':'monitor_memory','clock':'monitor_clock',
            'archive':'monitor_overdue_archives','capture':'monitor_snapshot_minutes','unknown_check':'unknown_check'}[fault])
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_monitor'",(Jsonb(details),))
        v=result(c)
        assert not v['frozen_scope_discovery_outage'] and v['monitor_state']=='degraded'


def recover(c,details,*,gap_ended=None):
    now=datetime.now(timezone.utc);details['as_of']=(now-timedelta(seconds=45)).isoformat()
    c.execute("UPDATE coverage_gap SET ended_at=%s",(gap_ended or now-timedelta(seconds=30),))
    c.execute("UPDATE service_status SET state='observing',summary=%s,updated_at=now() WHERE name='collector'",
        ('Free migration discovery connected. Canonical verification and minute snapshots run without a paid trade stream.',))
    c.execute("UPDATE service_status SET details=%s WHERE name='collection_monitor'",(Jsonb(details),))


def test_fresh_confirmed_recovery_supersedes_only_the_preceding_monitor_observation(database):
    source,_,details=outage(database)
    with psycopg.connect(database) as c:
        recover(c,details);v=result(c)
        assert v['frozen_scope_discovery_outage'] and v['monitor_state']=='healthy'
        assert v['monitor_overall_state']=='degraded' and not v['trading_authorized']
        assert c.execute('SELECT research_enable_blockers(%s,%s)',(source,v['data']['auditor_hash'])).fetchone()[0]==[]


@pytest.mark.parametrize('fault',['missing_asof','malformed_asof','stale_asof','future_asof','old_recovery',
    'unconfirmed_heartbeat','unknown_recovery','outstanding_gap','overlapping_recovery'])
def test_recovery_lag_requires_fresh_known_gap_and_connected_confirmation(database,fault):
    _,data,details=outage(database)
    with psycopg.connect(database) as c:
        recover(c,details)
        if fault=='missing_asof':details.pop('as_of')
        elif fault=='malformed_asof':details['as_of']='unknown'
        elif fault=='stale_asof':details['as_of']=(datetime.now(timezone.utc)-timedelta(seconds=151)).isoformat()
        elif fault=='future_asof':details['as_of']=(datetime.now(timezone.utc)+timedelta(seconds=10)).isoformat()
        elif fault=='old_recovery':c.execute("UPDATE coverage_gap SET ended_at=now()-interval '60 seconds'")
        elif fault=='unconfirmed_heartbeat':c.execute("UPDATE coverage_gap SET ended_at=now()+interval '1 second'")
        elif fault=='unknown_recovery':c.execute("UPDATE service_status SET summary='unknown recovery' WHERE name='collector'")
        elif fault=='outstanding_gap':c.execute("UPDATE coverage_gap SET ended_at=NULL")
        elif fault=='overlapping_recovery':c.execute('UPDATE coverage_gap SET started_at=%s',(datetime.fromisoformat(data['development_ends_at'])-timedelta(seconds=1),))
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_monitor'",(Jsonb(details),))
        v=result(c);assert not v['frozen_scope_discovery_outage'] and v['monitor_state']=='degraded'


def test_durable_known_gap_closure_covers_only_the_short_connected_status_commit_transition(database):
    source,_,details=outage(database)
    with psycopg.connect(database) as c:
        details['as_of']=(datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat()
        c.execute("UPDATE coverage_gap SET ended_at=clock_timestamp()")
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_monitor'",(Jsonb(details),))
        v=result(c);assert v['frozen_scope_discovery_outage'] and v['monitor_state']=='healthy'
        assert v['monitor_overall_state']=='degraded'
        assert c.execute('SELECT research_enable_blockers(%s,%s)',(source,v['data']['auditor_hash'])).fetchone()[0]==[]


@pytest.mark.parametrize('fault',['expired','future','unrelated_gap'])
def test_unconfirmed_connected_status_needs_a_just_closed_known_gap(database,fault):
    _,_,details=outage(database)
    with psycopg.connect(database) as c:
        details['as_of']=(datetime.now(timezone.utc)-timedelta(seconds=45)).isoformat()
        c.execute("UPDATE service_status SET updated_at=now()-interval '30 seconds' WHERE name='collector'")
        if fault=='expired':c.execute("UPDATE coverage_gap SET ended_at=now()-interval '6 seconds'")
        elif fault=='future':c.execute("UPDATE coverage_gap SET ended_at=now()+interval '1 second'")
        else:c.execute("UPDATE coverage_gap SET ended_at=clock_timestamp(),reason='unknown closure'")
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_monitor'",(Jsonb(details),))
        v=result(c);assert not v['frozen_scope_discovery_outage'] and v['monitor_state']=='degraded'
