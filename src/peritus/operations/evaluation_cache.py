"""Verified copies and recovery plans for already released evaluations only."""
from pathlib import Path

from peritus.research.files import checksum

BULK=('rounds.jsonl.gz','decisions.jsonl.gz')
INPUTS=('catalog.json','manifest.json','rounds.jsonl.gz','source.tar.gz','spec.json')
OUTPUTS=('acceptance.json','decisions.jsonl.gz','report.json')


def cache_path(root,relative,allowed):
    """Do not resolve away symlinks before checking every path component."""
    root=Path(root).resolve();path=root/relative
    if path.is_symlink() or not any(path.resolve().is_relative_to(root/name) for name in allowed):
        raise ValueError('Evaluation cache path escapes its assigned tree')
    for parent in path.parents:
        if parent==root:break
        if parent.is_symlink():raise ValueError('Evaluation cache parent is a symlink')
    return path


def verify_copy(root,relative,expected,allowed):
    path=cache_path(root,relative,allowed)
    if not path.is_file() or path.stat().st_size!=expected['byte_size'] or checksum(path)!=expected['sha256']:
        raise ValueError('Evaluation cache integrity failed; preserve existing evidence')
    return path


async def published_receipt(conn,settings,run,attempt):
    release=await (await conn.execute('SELECT * FROM evaluation_release WHERE run_id=%s',(run['id'],))).fetchone()
    if not release:return None
    artifacts=await (await conn.execute('SELECT * FROM evaluation_artifact WHERE run_id=%s',(run['id'],))).fetchall()
    if len(artifacts)!=8:return None  # Delivery has not completed; private data stays pinned.
    expected=run['inputs']|attempt['outputs']
    if (release['attempt_id']!=attempt['id'] or release['summary']!=attempt['result']['summary']
        or set(a['name'] for a in artifacts)!=set(expected)):
        raise ValueError('Released evaluation receipt conflicts with its completed attempt')
    for artifact in artifacts:
        name=artifact['name'];identity=expected[name]
        relative=f"research/evaluations/{run['id']}/{name}"
        if artifact['relative_path']!=relative or any(artifact[k]!=identity[k] for k in ('sha256','byte_size')):
            raise ValueError('Released artifact metadata changed')
        path=cache_path(settings.data_dir,relative,('research/evaluations',))
        if path.exists():verify_copy(settings.data_dir,relative,identity,('research/evaluations',))
        elif not (name in BULK and artifact['local_pruned_at'] is not None and artifact['verified_remote_at'] is not None
                  and artifact['remote_key']=='peritus/research/objects/'+identity['sha256']):
            raise ValueError('Released evaluation cache needs verified operator hydration')
    return {'run_id':str(run['id']),'stage':release['stage'],'outcome':release['outcome'],'deduplicated':True}


def restore_plan(conn,identity,name,private=False):
    if name not in (*INPUTS,*OUTPUTS):raise ValueError('Unknown evaluation artifact')
    row=conn.execute('''SELECT a.*,r.relative_path AS private_base,r.inputs,t.outputs,t.ordinal
        FROM evaluation_artifact a JOIN evaluation_release p ON p.run_id=a.run_id
        JOIN evaluation_run r ON r.id=p.run_id JOIN evaluation_attempt t ON t.id=p.attempt_id
        WHERE a.run_id=%s AND a.name=%s''',(identity,name)).fetchone()
    if row is None:raise ValueError('Unknown released evaluation artifact')
    expected=(row['inputs']|row['outputs'])[name]
    canonical=f'research/evaluations/{identity}/{name}'
    if (row['relative_path']!=canonical or any(row[key]!=expected[key] for key in ('sha256','byte_size'))
        or row['remote_key']!='peritus/research/objects/'+row['sha256'] or row['verified_remote_at'] is None):
        raise ValueError('Evaluation has no matching verified archive')
    target=canonical
    if private:
        if row['private_base']!=f'evaluation/runs/{identity}':raise ValueError('Private evaluation base is invalid')
        target=row['private_base']+('/input/' if name in INPUTS else f"/attempts/{row['ordinal']}/output/")+name
    return {key:row[key] for key in ('sha256','byte_size','remote_key','verified_remote_at')}|{'relative_path':target}
