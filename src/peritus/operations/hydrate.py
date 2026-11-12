"""Operator-only restoration of one content-verified local cache copy."""
import hashlib
from contextlib import contextmanager
import json
import os
from pathlib import Path
import pwd
import grp
import subprocess
import selectors
import signal
import uuid

from peritus.operations.cos import client
from peritus.settings import load_settings

DB_CODE='''import json,sys,psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
with psycopg.connect('dbname=peritus user=postgres host=/var/run/postgresql',row_factory=dict_row) as c:
 locked=c.execute('SELECT pg_try_advisory_lock(71933506) AS locked').fetchone()['locked'];c.commit()
 print(json.dumps({'locked':locked}),flush=True)
 if not locked:sys.exit(3)
 for line in sys.stdin:
  v=json.loads(line)
  if v.get('release'):
   from peritus.research.releases import verify
   row=c.execute('SELECT * FROM strategy_release WHERE id=%s',(v['id'],)).fetchone()
   if row is None:raise ValueError('No eligible immutable release')
   verify(row)
  elif v.get('history'):
   from peritus.research.historical_acceptance import restore_plan
   if v['action']=='lookup':row=restore_plan(c,v['id'],v['name'])
   else:
    c.execute('UPDATE historical_artifact SET private_pruned_at=NULL WHERE export_hash=%s AND name=%s',(v['id'],v['name']));row={'updated':True}
  elif v.get('shadow'):
   from peritus.operations.shadow_archive import restore_plan
   if v['action']=='lookup':row=restore_plan(c,v['id'],v['name'])
   else:
    c.execute('UPDATE shadow_artifact SET private_pruned_at=NULL WHERE book_id=%s AND name=%s',(v['id'],v['name']));row={'updated':True}
  elif v.get('job'):
   from peritus.operations.job_archive import restore_plan
   if v['action']=='lookup':row=restore_plan(c,v['id'],v['phase'],v['name'])
   else:
    c.execute('UPDATE research_job_archive SET original_pruned_at=NULL WHERE job_id=%s AND phase=%s AND name=%s',(v['id'],v['phase'],v['name']));row={'updated':True}
  elif v.get('evaluation'):
   from peritus.operations.evaluation_cache import restore_plan
   if v['action']=='lookup':row=restore_plan(c,v['id'],v['name'],v['private'])
   else:
    column='private_pruned_at' if v['private'] else 'local_pruned_at'
    c.execute('UPDATE evaluation_artifact SET '+column+'=NULL WHERE run_id=%s AND name=%s',(v['id'],v['name']));row={'updated':True}
  elif v['name'] is None:
   if v['action']=='lookup': row=c.execute('SELECT relative_path,sha256,byte_size,remote_key,verified_remote_at FROM artifact WHERE id=%s',(v['id'],)).fetchone()
   else: c.execute('UPDATE artifact SET local_pruned_at=NULL WHERE id=%s',(v['id'],));row={'updated':True}
  else:
   if v['action']=='lookup': row=c.execute('SELECT relative_path,sha256,byte_size,remote_key,verified_remote_at FROM research_artifact WHERE run_id=%s AND name=%s',(v['id'],v['name'])).fetchone()
   else: c.execute('UPDATE research_artifact SET local_pruned_at=NULL WHERE run_id=%s AND name=%s',(v['id'],v['name']));row={'updated':True}
  if v['action']!='lookup': c.execute("INSERT INTO activity_log(importance,service,message,details) VALUES('routine','cache_hydration','Verified cache copy is available.',%s)",(Jsonb({'identity':v['id'],'name':v['name'],'private':v.get('private',False) or v.get('job',False),'job':v.get('job',False),'phase':v.get('phase')}),))
  c.commit();print(json.dumps(row,default=str),flush=True)
'''


@contextmanager
def database_session():
    """One key-free postgres child holds the singleton throughout transfer."""
    child=subprocess.Popen(['runuser','-u','postgres','--','/opt/peritus/app/.venv/bin/python','-c',DB_CODE],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,start_new_session=True)
    def response():
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout,selectors.EVENT_READ)
            if not selector.select(15):raise RuntimeError('Hydration database helper timed out')
        line=child.stdout.readline()
        if not line:raise RuntimeError('Hydration database helper failed')
        return json.loads(line)
    def request(identity,name,action,*,evaluation=False,private=False,job=False,phase=None,shadow=False,history=False,release=False):
        child.stdin.write(json.dumps({'id':str(identity),'name':name,'action':action,'evaluation':evaluation,'private':private,'job':job,'phase':phase,'shadow':shadow,'history':history,'release':release})+'\n')
        child.stdin.flush()
        return response()
    try:
        if not response()['locked']:raise RuntimeError('Another serial research or retention task is active')
        yield request
    finally:
        child.stdin.close()
        try:child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=5)
        child.stdout.close()


def restore_file(settings,row,allowed,owner=None,*,private=False,private_root=None,store=None):
    root=settings.data_dir.resolve();path=root/row['relative_path']
    group='peritus_evaluator' if private else 'peritus_capture' if owner=='peritus_collector' else 'peritus_data'
    directory_mode=0o700 if private else 0o2750
    file_mode=0o400 if private else 0o440 if owner=='peritus_evaluator' else 0o640
    def permissions(target,mode):
        if owner:os.chown(target,pwd.getpwnam(owner).pw_uid,grp.getgrnam(group).gr_gid)
        os.chmod(target,mode)
    if not row['verified_remote_at'] or not row['remote_key'] or not row['remote_key'].startswith('peritus/'):
        raise ValueError('No verified remote copy')
    if path.is_symlink() or not any(path.resolve().is_relative_to(root/name) for name in allowed):
        raise ValueError('Restore escapes assigned cache')
    for parent in path.parents:
        if parent==root:break
        if parent.is_symlink():raise ValueError('Restore parent is a symlink')
    if private:
        anchor=root/private_root if private_root else root
        if private_root and (not path.resolve().is_relative_to(anchor) or not anchor.parent.is_dir() or anchor.parent.is_symlink()):
            raise ValueError('Private job restore requires its installed parent layout')
        for parent in path.parents:
            if parent==root or (private_root and parent==anchor.parent):break
            if parent.exists():permissions(parent,directory_mode)
    if path.exists():
        with path.open('rb') as source:digest=hashlib.file_digest(source,'sha256').hexdigest()
        if path.stat().st_size!=row['byte_size'] or digest!=row['sha256']:
            raise ValueError('Existing local evidence is corrupt; preserve it for inspection')
        permissions(path,file_mode)
        os.utime(path,None)
        return False
    missing=[parent for parent in path.parents if parent!=root and parent.is_relative_to(root) and not parent.exists()]
    # Create/chmod each level, including intermediate parents (mkdir(parents=True)
    # would otherwise give those parents the process umask's broader permissions).
    for parent in reversed(missing):
        parent.mkdir(mode=0o700);permissions(parent,directory_mode)
        descriptor=os.open(parent.parent,os.O_DIRECTORY)
        try:os.fsync(descriptor)
        finally:os.close(descriptor)
    temporary=path.parent/('.hydrate-'+uuid.uuid4().hex)
    stream=None
    try:
        store=store or client(settings)
        stream=store.get_object(Bucket=settings.cos_bucket,Key=row['remote_key'])['Body'].get_raw_stream()
        digest=hashlib.sha256();size=0
        descriptor=os.open(temporary,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o640)
        with os.fdopen(descriptor,'wb') as target:
            while chunk:=stream.read(1024*1024):
                size+=len(chunk)
                if size>row['byte_size']:raise ValueError('Remote object exceeds its registered length')
                digest.update(chunk);target.write(chunk)
            if size!=row['byte_size'] or digest.hexdigest()!=row['sha256']:raise ValueError('Remote content checksum/length mismatch')
            target.flush();os.fsync(target.fileno())
        permissions(temporary,file_mode)
        os.replace(temporary,path)
        descriptor=os.open(path.parent,os.O_DIRECTORY)
        try:os.fsync(descriptor)
        finally:os.close(descriptor)
        return True
    finally:
        if stream:stream.close()
        temporary.unlink(missing_ok=True)


def hydrate(identity,name=None,*,evaluation=False,private=False):
    if os.geteuid()!=0:raise PermissionError('Cache hydration requires root')
    if private and not evaluation:raise ValueError('Private hydration requires an evaluation identity')
    settings=load_settings(Path('/etc/peritus/backup.env'))
    with database_session() as db:
        row=db(identity,name,'lookup',evaluation=evaluation,private=private)
        if row is None:raise ValueError('Unknown archive identity')
        allowed=('evaluation/runs',) if private else ('research/evaluations',) if evaluation else ('raw','normalized') if name is None else ('research/runs',)
        restored=restore_file(settings,row,allowed,'peritus_evaluator' if evaluation or name else 'peritus_collector',private=private)
        db(identity,name,'restored',evaluation=evaluation,private=private)
    return {'verified':True,'restored':restored,'identity':str(identity),'name':name,
            'private':private,
            'note':'Original market/evidence clocks unchanged; restored cache is pinned by its new local mtime for 24 hours.'}


def hydrate_history(export_hash,name):
    if os.geteuid()!=0:raise PermissionError('Historical hydration requires root')
    from peritus.research.historical_acceptance import FILES
    from peritus.research.historical import HASH
    if name not in FILES or not HASH.fullmatch(export_hash):raise ValueError('Unknown original historical packet file')
    settings=load_settings(Path('/etc/peritus/backup.env'))
    with database_session() as db:
        row=db(export_hash,name,'lookup',history=True)
        restored=restore_file(settings,row,('evaluation/history',),'peritus_evaluator',private=True)
        db(export_hash,name,'restored',history=True)
    return {'export_sha256':export_hash,'name':name,'verified':True,'restored':restored,'private':True}


def publish_release(identity):
    """Root writes exact eligible public artifacts; no key or network credential."""
    if os.geteuid()!=0:raise PermissionError('Immutable release publication requires root')
    from peritus.research.releases import publish_files
    root=Path('/var/lib/peritus/releases')
    for path in (root,*root.parents):
        info=path.lstat()
        if path.is_symlink() or not path.is_dir() or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError('Administrator-owned immutable release hierarchy required')
    settings=load_settings()  # Environment/config only; no bootstrap/key/backup file.
    with database_session() as db:
        row=db(identity,None,'lookup',release=True)
        written=publish_files(settings,row,root)
    return {'release_id':str(identity),'published':written,'manifest_hash':row['manifest_hash'],
        'trading_authorized':False,'operator_activation_required':True}


def hydrate_job(identity,phase,name):
    if os.geteuid()!=0:raise PermissionError('Job cache hydration requires root')
    if phase not in ('source','assignment','input','output'):raise ValueError('Unknown job archive phase')
    settings=load_settings(Path('/etc/peritus/backup.env'))
    with database_session() as db:
        row=db(identity,name,'lookup',job=True,phase=phase)
        anchor='research/requests' if phase=='source' else 'research/jobs'
        restored=restore_file(settings,row,(anchor,),'peritus_evaluator',private=True,private_root=anchor)
        db(identity,name,'restored',job=True,phase=phase)
    return {'verified':True,'restored':restored,'identity':str(identity),'phase':phase,'name':name,
        'trading_authorized':False,'note':'Original job, source, dataset, attempts and result stay unchanged.'}


def hydrate_shadow(identity,name):
    if os.geteuid()!=0:raise PermissionError('Shadow packet hydration requires root')
    from peritus.execution.shadow_publication import FILES
    if name not in FILES:raise ValueError('Unknown original shadow packet file')
    settings=load_settings(Path('/etc/peritus/backup.env'))
    with database_session() as db:
        row=db(identity,name,'lookup',shadow=True,private=True)
        restored=restore_file(settings,row,('evaluation/shadow',),'peritus_evaluator',private=True,private_root='evaluation/shadow')
        db(identity,name,'restored',shadow=True,private=True)
    return {'verified':True,'restored':restored,'identity':str(identity),'name':name,
        'qualification_eligible':False,'trading_authorized':False,'note':'Original shadow source, dates, journal and verdict unchanged.'}
