"""Preflight prevents a paid call through a process with stale loaded code."""
import importlib.util
import os
from pathlib import Path

import pytest

SPEC=importlib.util.spec_from_file_location('broker_freshness',Path('deploy/research-brokers-current.py'))
MODULE=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(MODULE)


def fixture(tmp_path):
    for name in ('src/peritus/research/tool_contracts.py','config/research/models.json','config/application.toml','pyproject.toml','uv.lock'):
        path=tmp_path/name;path.parent.mkdir(exist_ok=True,parents=True);path.write_text('labeled source fixture')
        os.utime(path,ns=(1_000_000_000,1_000_000_000))
    services={name:{'ActiveState':'active','ExecMainStartTimestamp':'@2'} for name in MODULE.BROKERS}
    return services


def test_both_brokers_must_be_current_before_a_turn_can_start(tmp_path):
    services=fixture(tmp_path)
    assert MODULE.assess(tmp_path,services,now_ns=3_000_000_000)['state']=='ready'
    changed=tmp_path/'src/peritus/research/tool_contracts.py';os.utime(changed,ns=(2_500_000_000,2_500_000_000))
    result=MODULE.assess(tmp_path,services,now_ns=3_000_000_000)
    assert result['state']=='waiting' and result['stale_brokers']==list(MODULE.BROKERS)
    services[MODULE.BROKERS[0]]['ExecMainStartTimestamp']='@2.6'
    assert MODULE.assess(tmp_path,services,now_ns=3_000_000_000)['stale_brokers']==[MODULE.BROKERS[1]]
    services[MODULE.BROKERS[1]]['ExecMainStartTimestamp']='@2.7'
    assert MODULE.assess(tmp_path,services,now_ns=3_000_000_000)['state']=='ready'


@pytest.mark.parametrize('change',[{'ActiveState':'inactive'},{'ExecMainStartTimestamp':''},
    {'ExecMainStartTimestamp':'malformed'},{'ExecMainStartTimestamp':'@4'},{'ExecMainStartTimestamp':'NaN'}])
def test_missing_inactive_invalid_or_future_broker_evidence_is_unavailable(tmp_path,change):
    services=fixture(tmp_path);services[MODULE.BROKERS[0]].update(change)
    assert MODULE.assess(tmp_path,services,now_ns=3_000_000_000)['state']=='waiting'


def test_preflight_is_key_free_read_only_and_is_wired_before_research(tmp_path):
    text=Path('deploy/research-brokers-current.py').read_text()
    assert 'load_settings' not in text and 'psycopg' not in text and 'httpx' not in text
    unit=Path('deploy/peritus-research.service').read_text()
    assert unit.index('ExecStartPre=')<unit.index('ExecStart=')
    assert 'research-brokers-current.py' in unit


def test_planner_yields_successfully_to_serial_worker(monkeypatch):
    spec=importlib.util.spec_from_file_location('priority',Path('deploy/research-worker-priority.py'))
    priority=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(priority)
    monkeypatch.setattr(priority,'load_settings',lambda:None)
    calls=[]
    monkeypatch.setattr(os,'execv',lambda path,args:calls.append(args))
    monkeypatch.setattr(priority,'pending',lambda settings:True)
    assert priority.main()==0 and not calls
    unit=Path('deploy/peritus-research.service').read_text()
    assert 'research-worker-priority.py' in unit.split('ExecStart=',1)[1].splitlines()[0]
    assert 'ExecCondition=' not in unit
    monkeypatch.setattr(priority,'pending',lambda settings:False)
    priority.main()
    assert len(calls)==1 and calls[0][1:]==['research-step']
