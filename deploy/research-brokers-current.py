#!/usr/bin/env python3
"""Refuse a research turn if a broker predates its installed source/config.

Read-only engineering preflight: no settings/env file, database, model, provider
request, control mutation or service restart. Operators restart reviewed brokers
before resuming; source-bound enablement and all other gates remain independent.
"""
from decimal import Decimal,InvalidOperation
import json
from pathlib import Path
import subprocess
import time

BROKERS=('peritus-inference.service','peritus-research-tools.service')


def required_files(project):
    project=Path(project)
    return sorted([*(project/'src/peritus').rglob('*.py'),*(project/'config').rglob('*.json'),
        project/'config/application.toml',project/'pyproject.toml',project/'uv.lock'])


def assess(project,services,*,now_ns=None):
    now_ns=time.time_ns() if now_ns is None else now_ns
    files=required_files(project)
    if not files or any(not p.is_file() for p in files):raise ValueError('Reviewed source inputs unavailable')
    newest=max(p.stat().st_mtime_ns for p in files)
    stale=[]
    for unit in BROKERS:
        row=services[unit]
        try:started=int(Decimal(row['ExecMainStartTimestamp'].removeprefix('@'))*10**9)
        except (KeyError,ValueError,InvalidOperation,OverflowError):started=0
        if row.get('ActiveState')!='active' or not 0<newest<=started<=now_ns:stale.append(unit)
    return {'state':'waiting' if stale else 'ready','reason':'reviewed_broker_restart_required' if stale else None,
        'stale_brokers':stale,'latest_source_mtime_ns':newest,'provider_io_performed':False,
        'trading_authorized':False,'qualification_eligible':False}


def inspect(project):
    services={}
    for unit in BROKERS:
        output=subprocess.check_output(['systemctl','show',unit,'-p','ActiveState','-p','ExecMainStartTimestamp','--timestamp=unix'],
            text=True,timeout=5)
        services[unit]=dict(line.split('=',1) for line in output.splitlines() if '=' in line)
    return assess(project,services)


def main():
    try:result=inspect(Path(__file__).resolve().parents[1])
    except (OSError,ValueError,subprocess.SubprocessError):
        result={'state':'waiting','reason':'broker_preflight_unavailable','provider_io_performed':False,
            'trading_authorized':False,'qualification_eligible':False}
    print(json.dumps(result))
    return 0 if result['state']=='ready' else 1


if __name__=='__main__':raise SystemExit(main())
