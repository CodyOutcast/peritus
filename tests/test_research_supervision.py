from datetime import datetime,timezone
import pytest
from peritus.operations import monitor
from peritus.settings import load_settings
from test_collection_monitor import healthy,HOST


@pytest.mark.parametrize('fault',[None,'broker_down','timer_disabled','job_failed','unknown_systemd'])
def test_enabled_research_requires_brokers_persistent_timers_and_known_job_health(fault):
    now=datetime.now(timezone.utc)
    services={name:dict(updated_at=now,state=state) for name,(_,state) in monitor.SERVICES.items()}
    services['collection_integrity']=dict(updated_at=now,state='ready')
    units=[dict(Id='peritus-'+name,LoadState='loaded',ActiveState='active' if name in (*monitor.REQUIRED_ACTIVE,*monitor.RESEARCH_ACTIVE) else 'inactive',
        UnitFileState='enabled' if name.endswith('.timer') else 'static',Result='success')
        for name in set((*monitor.REQUIRED_ACTIVE,*monitor.REQUIRED_JOBS,*monitor.RESEARCH_ACTIVE,*monitor.RESEARCH_JOBS))]
    if fault=='broker_down':next(u for u in units if u['Id']=='peritus-inference.service')['ActiveState']='failed'
    if fault=='timer_disabled':next(u for u in units if u['Id']=='peritus-research.timer')['UnitFileState']='disabled'
    if fault=='job_failed':next(u for u in units if u['Id']=='peritus-research-job.service')['Result']='oom-kill'
    host=HOST|{'systemd':dict(observed_at=None if fault=='unknown_systemd' else now.isoformat(),units=units)}
    state=healthy(now)|{'research_running':True}
    bad=monitor.failures(load_settings(),state,services,host,now)
    research={k:v for k,v in bad.items() if k=='monitor_research_supervision' or any(name.replace('.','_') in k for name in (*monitor.RESEARCH_ACTIVE,*monitor.RESEARCH_JOBS))}
    assert bool(research)==(fault is not None)
    assert all(value[0]=='critical' for value in research.values())
    state['research_running']=False
    bad=monitor.failures(load_settings(),state,services,host,now)
    assert not any(k in research for k in bad)
