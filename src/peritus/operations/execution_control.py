"""Deliberate, key-free owner commands over the existing execution journals.

The public CLI reads a reviewed root-only JSON file once, then passes bounded
data to the installed interpreter as postgres. No environment file, caller DSN,
shell, provider, service start, key or transaction transport is accepted.
"""
from datetime import timedelta,timezone
import hashlib
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
from typing import Annotated,Literal
import uuid

import psycopg
from psycopg.rows import dict_row
from pydantic import Field,TypeAdapter

from peritus.execution import wallet_risk as risk
from peritus.execution.activation import ActivationStore,Envelope,daily,revision,engineering_identity
from peritus.execution.jupiter import Address,Identity,Record
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.research.files import canonical
from peritus.research.model_protocol import json_object

PROJECT=Path('/opt/peritus/app')
DATABASE="dbname=peritus user=postgres host=/var/run/postgresql options='-c role=peritus_owner'"
MAX_BYTES=65536


class Command(Record):
    version:Literal['owner_execution_command_v1']='owner_execution_command_v1'
    id:uuid.UUID
    engineering_hash:Identity
    wallet:Address


class Status(Command):
    action:Literal['status']


class SourceReviewStatus(Command):
    action:Literal['source_review_status']


class HandoverStatus(Command):
    action:Literal['handover_status']


class Change(Command):
    expected_revision:int=Field(strict=True,ge=0,lt=2**63-1)


class Approve(Change):
    action:Literal['approve_envelope']
    envelope:Envelope


class Activate(Change):
    action:Literal['activate']
    release_id:uuid.UUID
    capital_lamports:risk.Amount


class Restrict(Change):
    action:Literal['restrict']
    mode:Literal['disabled','shadow','reduce_only','halted']


class ReviewSource(Change):
    action:Literal['review_source']
    wallet_head_hash:Identity
    risk_head_hash:Identity
    expected_review_sequence:int=Field(strict=True,ge=0,lt=2**63-1)
    previous_review_hash:Identity
    review_evidence_hash:Identity
    reason:str=Field(min_length=1,max_length=1000,pattern=r'^[^\x00-\x1f\x7f]+$')


Clear=risk.ClearanceRequest
Adopt=risk.AdoptionRequest


REQUEST=TypeAdapter(Annotated[Status|SourceReviewStatus|HandoverStatus|Approve|Activate|Restrict|Clear|ReviewSource|Adopt,Field(discriminator='action')])


def parse(data):
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BYTES:raise ValueError('owner_command_byte_bound')
    return REQUEST.validate_json(canonical(json_object(data)))


def installed():
    """Verify the fixed source tree without reading credentials or .env files."""
    for path in (PROJECT,*PROJECT.parents):
        info=path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError('owner_installed_administrator_source_required')
    paths=[PROJECT/'pyproject.toml',PROJECT/'uv.lock',PROJECT/'.venv',PROJECT/'.venv/bin',
        *[PROJECT/'transactions'/name for name in ('package.json','package-lock.json','tsconfig.json','.npmrc')]]
    interpreter=(PROJECT/'.venv/bin/python').resolve(strict=True)
    paths.extend((interpreter,*interpreter.parents))
    for directory in ('src/peritus','config','db/migrations','transactions/src'):
        base=PROJECT/directory
        paths.append(base)
        # Walk directory entries, never following a linked directory or file.
        for parent,directories,files in os.walk(base,followlinks=False):
            paths.append(Path(parent));paths.extend(Path(parent)/name for name in directories)
            paths.extend(Path(parent)/name for name in files if Path(name).suffix in ('.py','.json','.toml','.sql','.ts'))
    for path in paths:
        info=path.lstat()
        if (not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
            or info.st_uid!=0 or info.st_mode&0o022):
            raise ValueError('owner_installed_administrator_source_required')
    if Path(__file__).resolve()!=PROJECT/'src/peritus/operations/execution_control.py':
        raise ValueError('owner_use_installed_command')
    return engineering_identity(PROJECT)


def read_request(path,sha256):
    risk.identity(sha256)
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    try:
        info=os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o077 or info.st_size>MAX_BYTES:
            raise ValueError('owner_root_only_regular_command_file_required')
        with os.fdopen(descriptor,'rb',closefd=False) as stream:data=stream.read(MAX_BYTES+1)
    finally:os.close(descriptor)
    if hashlib.sha256(data).hexdigest()!=sha256:raise ValueError('owner_reviewed_command_hash_changed')
    return parse(data)


def checked_receipt(request,data,prefix):
    try:result=json_object(data)
    except ValueError:raise RuntimeError(prefix+'_invalid_receipt') from None
    if (result.get('version')!='owner_execution_result_v1' or result.get('request_id')!=str(request.id)
        or result.get('action')!=request.action or result.get('engineering_hash')!=request.engineering_hash
        or result.get('signing_authorized') is not False or result.get('submission_authorized') is not False):
        raise RuntimeError(prefix+'_invalid_receipt')
    return result


def execute(path,sha256):
    if os.geteuid()!=0:raise PermissionError('Execution control requires root')
    request=read_request(path,sha256)
    if request.engineering_hash!=installed():raise ValueError('owner_installed_source_changed')
    try:
        done=subprocess.run(['/usr/sbin/runuser','-u','postgres','--',str(PROJECT/'.venv/bin/python'),'-I','-B','-m',
            'peritus.operations.execution_control'],input=canonical(request.model_dump(mode='json')),
            capture_output=True,timeout=30,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
    except (subprocess.TimeoutExpired,OSError):
        raise RuntimeError('owner_execution_receipt_uncertain_retry_same_request') from None
    if done.returncode or len(done.stdout)>MAX_BYTES:
        # Child stderr can contain DB diagnostics. Return a bounded category only.
        raise RuntimeError('owner_execution_command_denied_or_unavailable; inspect current source, revision, original wallet/risk and daily evidence')
    return checked_receipt(request,done.stdout,'owner_execution')


def owner(conn):
    allowed=conn.execute("""SELECT current_user=pg_get_userbyid(relowner)
      AND (session_user=current_user OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user)) AS allowed
      FROM pg_class WHERE oid='execution_control_event'::regclass""").fetchone()['allowed']
    if not allowed:raise PermissionError('owner_execution_database_identity_required')


def clear_stop(dsn,request):
    """Only an explicit owner request can reset an epoch, with a fresh flat book.

    The original risk event carries the exact command digest. Its stable request
    UUID returns the old receipt on recovery; it does not repeat the clearance.
    """
    store=RiskStore(dsn)
    original=request.model_dump(mode='json')
    command={'kind':'clear_stop','clearance_hash':digest(original),'owner_request':original}
    with store.transaction(request.wallet) as conn:
        owner(conn)
        prior=conn.execute('SELECT * FROM execution_risk_event WHERE id=%s',(request.id,)).fetchone()
        if prior:
            body=store.body(prior)
            if (prior['wallet']!=request.wallet or prior['command']!=command or not prior['operator_authorized']
                or canonical(body).decode()!=prior['canonical_event'] or digest(body)!=prior['event_hash']):
                raise ValueError('owner_clearance_request_identity_reused_or_changed')
            return {'event_id':str(prior['id']),'state':prior['state'],'head_hash':prior['event_hash'],'deduplicated':True}
        root=ActivationStore.root(conn,lock=True)
        if (root['execution_wallet']!=request.wallet or root['execution_revision']!=revision(request.expected_revision)
            or root['execution_mode'] not in ('disabled','shadow','reduce_only','halted')):
            raise ValueError('owner_clearance_restrict_current_authority_first')
        row,state=store.load(conn,request.wallet);wallet,balances=LedgerStore(dsn).load(conn,request.wallet)
        if row['head_hash']!=request.risk_head_hash or wallet['head_hash']!=request.wallet_head_hash:
            raise ValueError('owner_clearance_original_heads_changed')
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        o=risk.observation(state['observation']) if state['observation'] else None
        if (o is None or o.wallet_event_id is None or o.ledger_head_hash!=wallet['head_hash'] or not o.complete
            or state['reconciliation_required'] or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
            or not balances['history_complete'] or balances['reconciliation_required'] or balances['pending']
            or any(int(p['units']) for p in balances['positions'].values()) or o.holdings or o.pending
            or any(e['outcome']=='unresolved' for e in state['submissions'])
            or conn.execute("SELECT 1 FROM execution_intent WHERE wallet=%s AND phase NOT IN ('finalized','cancelled')",(request.wallet,)).fetchone()):
            raise ValueError('owner_clearance_fresh_flat_original_wallet_required')
        if not state['latched_reasons']:raise ValueError('owner_clearance_no_persistent_stop')
        return store.write(conn,row,state,request.id,command,operator=True,at=at)


def status(dsn,request):
    with RiskStore(dsn).transaction(request.wallet) as conn:
        owner(conn);root=ActivationStore.root(conn,lock=True)
        result={'authority':ActivationStore.state(root),'revision':root['execution_revision'],
            'control_head_hash':root['execution_head_hash'],'wallet':None,'risk':None,'daily':None}
        if root['execution_wallet'] not in (None,request.wallet):raise ValueError('owner_status_original_wallet_required')
        if conn.execute('SELECT 1 FROM execution_wallet_book WHERE wallet=%s',(request.wallet,)).fetchone():
            book,s=LedgerStore(dsn).load(conn,request.wallet)
            result['wallet']={'head_hash':book['head_hash'],'sequence':book['sequence'],
                'history_complete':s['history_complete'],'reconciliation_required':s['reconciliation_required'],
                'native_wallet_lamports':s['wallet_lamports'],'pending_count':len(s['pending']),
                'positions':{k:{'units':v['units'],'basis_lamports':v['basis_lamports'],'release_id':v['release_id']}
                    for k,v in s['positions'].items() if int(v['units'])},
                'observed_at':s['reconciled']['observed_at'] if s.get('reconciled') else None}
        if conn.execute('SELECT 1 FROM execution_risk_book WHERE wallet=%s',(request.wallet,)).fetchone():
            book,s=RiskStore(dsn).load(conn,request.wallet)
            # Status needs heads, stops and amounts, not a copy of the complete
            # observation/submission history that could exceed the wire bound.
            result['risk']={'head_hash':book['head_hash'],'sequence':book['sequence'],
                'state':{k:v for k,v in s.items() if k not in ('observation','submissions')},
                'observed_at':s['observation']['observed_at'] if s['observation'] else None,
                'wallet_event_id':s['observation'].get('wallet_event_id') if s['observation'] else None,
                'submissions_retained':len(s['submissions']),
                'unresolved_submissions':sum(e['outcome']=='unresolved' for e in s['submissions'])}
        if root['execution_release_id']:
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
            try:result['daily']={'eligible':True,**daily(conn,root['execution_release_id'],at)}
            except ValueError:result['daily']={'eligible':False,'reason':'current_original_daily_evidence_unavailable'}
        return result


def run_request(dsn,request,config):
    """Trusted installed worker; DSN is fixed by main, injected only in tests."""
    if request.engineering_hash!=engineering_identity(Path(config).parent):raise ValueError('owner_installed_source_changed')
    # Owner-check even for queries/old receipts, before any private projection.
    with RiskStore(dsn).transaction(request.wallet) as conn:owner(conn)
    store=ActivationStore(dsn,config)
    if isinstance(request,Approve):
        if request.wallet!=request.envelope.wallet or request.engineering_hash!=request.envelope.engineering_hash:
            raise ValueError('owner_command_envelope_identity')
        receipt=store.approve(request.id,request.expected_revision,request.envelope.model_dump(mode='json'))
    elif isinstance(request,Activate):receipt=store.activate(request.wallet,request.id,request.expected_revision,request.release_id,request.capital_lamports)
    elif isinstance(request,Restrict):receipt=store.restrict(request.wallet,request.id,request.expected_revision,request.mode)
    elif isinstance(request,Clear):receipt=clear_stop(dsn,request)
    elif isinstance(request,ReviewSource):
        from peritus.execution.source_review import review
        receipt=review(dsn,request,Path(config))
    elif isinstance(request,SourceReviewStatus):
        from peritus.execution.source_review import status as review_status
        with RiskStore(dsn).transaction(request.wallet) as conn:receipt=review_status(conn,request.wallet)
    elif isinstance(request,(HandoverStatus,Adopt)):
        from peritus.execution.handover import execute
        receipt=execute(dsn,request,Path(config))
    else:receipt=status(dsn,request)
    return {'version':'owner_execution_result_v1','request_id':str(request.id),'action':request.action,
        'engineering_hash':request.engineering_hash,'receipt':receipt,'signing_authorized':False,'submission_authorized':False}


def dashboard_request(data):
    """Strict transient proof around the same typed command, never a new token."""
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BYTES:raise ValueError('dashboard_command_byte_bound')
    value=json_object(data)
    if set(value)!={'session_token','password_fingerprint','command'}:raise ValueError('dashboard_command_fields')
    token=value['session_token'];password_identity=value['password_fingerprint']
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{64}',token):raise ValueError('dashboard_session_required')
    risk.identity(password_identity)
    request=parse(canonical(value['command']))
    if not isinstance(request,(Status,HandoverStatus,SourceReviewStatus,Activate,Restrict,Adopt)):
        raise PermissionError('dashboard_action_requires_separate_root_review')
    return request,token,password_identity


def run_dashboard_request(dsn,data,config):
    request,token,password_identity=dashboard_request(data)
    with psycopg.connect(dsn,row_factory=dict_row,connect_timeout=3) as conn:
        owner(conn)
        conn.execute("SET LOCAL statement_timeout='5s'")
        conn.execute("SET LOCAL lock_timeout='3s'")
        # Lock through the action: logout/password-session revocation serializes
        # with this operation, instead of racing a detached authorization check.
        session=conn.execute('''SELECT token_hash FROM dashboard_session
            WHERE execution_token_hash=%s AND password_fingerprint=%s
              AND expires_at>clock_timestamp() AND last_seen<=clock_timestamp()
              AND last_seen>clock_timestamp()-interval '30 minutes' FOR UPDATE''',
            (hashlib.sha256(token.encode()).hexdigest(),password_identity)).fetchone()
        if not session:raise PermissionError('dashboard_current_owner_session_required')
        return run_request(dsn,request,config)


def execute_dashboard(data):
    """Fixed short-lived owner worker; no shell, caller DSN or environment."""
    request,token,_=dashboard_request(data)
    try:
        done=subprocess.run(['/usr/bin/sudo','-n','-u','postgres','--',str(PROJECT/'.venv/bin/python'),
            '-I','-B','-m','peritus.operations.execution_control','--dashboard'],input=data,
            capture_output=True,timeout=30,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
    except (subprocess.TimeoutExpired,OSError):
        raise RuntimeError('dashboard_execution_receipt_uncertain_retry_same_request') from None
    if done.returncode or len(done.stdout)>MAX_BYTES or token.encode() in done.stdout:
        raise RuntimeError('dashboard_execution_denied_or_unavailable')
    return checked_receipt(request,done.stdout,'dashboard_execution')


def main():
    try:
        dashboard=sys.argv[1:]==['--dashboard']
        if os.geteuid()!=pwd.getpwnam('postgres').pw_uid or (len(sys.argv)!=1 and not dashboard):raise PermissionError()
        source=installed();data=sys.stdin.buffer.read(MAX_BYTES+1)
        request=dashboard_request(data)[0] if dashboard else parse(data)
        if source!=request.engineering_hash:raise ValueError()
        result=run_dashboard_request(DATABASE,data,PROJECT/'config') if dashboard else run_request(DATABASE,request,PROJECT/'config')
        data=canonical(result)
        if len(data)>MAX_BYTES:raise ValueError()
        sys.stdout.buffer.write(data+b'\n')
    except Exception:
        sys.stderr.write('Owner execution command denied or unavailable.\n')
        raise SystemExit(2) from None


if __name__=='__main__':main()
