"""Key-free owner source approval; runtime research enablement is separate.

Never installs a timer, starts research, contacts a provider or enables trading.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import uuid


def identities(project):
    from peritus.research.graph_spec import identity
    from peritus.operations.integrity import auditor_hash
    project=Path(project)
    return identity(project),auditor_hash(project)


def approve_source(source_hash,expected_revision,request_id):
    if os.geteuid()!=0:raise PermissionError('Research source approval requires root')
    if not isinstance(source_hash,str) or not re.fullmatch('[0-9a-f]{64}',source_hash):raise ValueError('Exact source hash required')
    if type(expected_revision) is not int or expected_revision<0:raise ValueError('Current research revision required')
    request_id=uuid.UUID(str(request_id));project=Path('/opt/peritus/app')
    for path in (project,*project.parents):
        info=path.lstat()
        if path.is_symlink() or not path.is_dir() or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError('Installed administrator-owned source required')
    source,auditor=identities(project)
    if source!=source_hash:raise ValueError('Reviewed source differs from the installed runtime')
    # All interpolated values are restricted hex, UUID or nonnegative integer;
    # no shell, arbitrary DSN, environment/key file or untrusted SQL is accepted.
    query=("SET ROLE peritus_owner;SELECT research_approve_source('"+str(request_id)+"'::uuid,'"+source+"','"+auditor+"',"+str(expected_revision)+")::text;")
    done=subprocess.run(['/usr/sbin/runuser','-u','postgres','--','/usr/bin/psql','-X','-qAt','--set','ON_ERROR_STOP=1','--dbname','peritus','--command',query],
        capture_output=True,text=True,timeout=15,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
    if done.returncode or len(done.stdout)>32768:raise RuntimeError('Research source approval failed; inspect revision, installed source and database owner permissions')
    result=json.loads(done.stdout)
    if result.get('enabled') is not False or result.get('trading_authorized') is not False:raise RuntimeError('Invalid source approval receipt')
    return result
