"""Owner-reviewed exact replay compatibility; no book/authority reset or I/O.

The only review bypass is scoped to one already owner-authenticated connection
while it replays every immutable historical event. No financial check is skipped.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib

from peritus.research.files import canonical

_REPLAY=ContextVar('owner_original_source_replay',default=None)
ZERO='0'*64


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def guards(conn):
    row=conn.execute('''SELECT count(*) AS n FROM pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A')
      AND ((tgrelid='execution_source_review'::regclass AND tgname IN ('execution_source_review_guard','execution_source_review_permanent'))
        OR (tgrelid='execution_control_event'::regclass AND tgname IN ('execution_control_event_guard','execution_control_event_permanent')))''').fetchone()
    if row['n']!=4:raise ValueError('source_review_original_guards_required')


def owner(conn):
    allowed=conn.execute('''SELECT current_user=pg_get_userbyid(relowner)
      AND (session_user=current_user OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user)) AS allowed
      FROM pg_class WHERE oid='execution_source_review'::regclass''').fetchone()['allowed']
    if not allowed:raise ValueError('source_review_database_owner_required')


@contextmanager
def owner_replay(conn):
    owner(conn);token=_REPLAY.set(conn)
    try:yield
    finally:_REPLAY.reset(token)


def history(conn,wallet):
    with conn.cursor(name='execution_source_review_history') as cursor:
        cursor.execute('SELECT * FROM execution_source_review WHERE wallet=%s ORDER BY sequence',(wallet,))
        while rows:=cursor.fetchmany(16):yield from rows


def latest(conn,wallet):
    guards(conn)
    head=ZERO;sequence=0;last=None
    for row in history(conn,wallet):
        sequence+=1
        packet=row['packet']
        if (row['sequence']!=sequence or row['previous_hash']!=head
            or canonical(packet).decode()!=row['canonical_packet'] or digest(packet)!=row['packet_hash']
            or packet['request']['id']!=str(row['id']) or packet['request']['wallet']!=wallet
            or packet['request']['expected_review_sequence']!=sequence-1 or packet['request']['previous_review_hash']!=head):
            raise ValueError('source_review_original_chain_changed')
        control=conn.execute('SELECT * FROM execution_control_event WHERE id=%s',(row['id'],)).fetchone()
        body={key:(str(control[key]) if key=='id' else control[key]) for key in
            ('id','wallet','revision','previous_hash','command','evidence','state')} if control else None
        if (control is None or control['command']!=packet['request'] or control['evidence']!={'source_review_hash':row['packet_hash']}
            or canonical(body).decode()!=control['canonical_event'] or digest(body)!=control['event_hash']
            or control['revision']!=packet['request']['expected_revision']+1 or control['wallet']!=wallet
            or control['state']['engineering_hash']!=packet['request']['engineering_hash']
            or control['created_at']<row['created_at']):raise ValueError('source_review_original_owner_event_required')
        if last and any(packet['from_'+kind+'_review']!=last['packet']['to_'+kind+'_review'] for kind in ('wallet','risk')):
            raise ValueError('source_review_original_predecessor_changed')
        head=row['packet_hash'];last=row
    return last


def require(conn,root,kind,current):
    if _REPLAY.get() is conn:
        guards(conn);owner(conn);return
    receipt=latest(conn,root['wallet'])
    if receipt is None:
        if root['manifest']['review_hash']!=current:raise ValueError(kind+'_root_missing_changed_or_unreviewed')
        return
    p=receipt['packet']
    if (p['to_'+kind+'_review']!=current or p[kind+'_manifest_hash']!=root['manifest_hash']
        or p[kind+'_sequence']>root['sequence']):raise ValueError('source_review_current_original_compatibility_required')
    sequence=p[kind+'_sequence'];expected=p['request'][kind+'_head_hash']
    if sequence:
        # Both table names are fixed internal literals, never caller SQL.
        table='execution_wallet_event' if kind=='wallet' else 'execution_risk_event'
        row=conn.execute('SELECT event_hash,state FROM '+table+' WHERE wallet=%s AND sequence=%s',(root['wallet'],sequence)).fetchone()
        if row is None or row['event_hash']!=expected or digest(row['state'])!=p[kind+'_state_hash']:
            raise ValueError('source_review_original_prefix_changed')
    elif expected!=root['manifest_hash']:raise ValueError('source_review_original_opening_changed')


def status(conn,wallet):
    """Original metadata for a review request, never a fresh financial verdict."""
    from peritus.execution.wallet_ledger_store import review_identity as wallet_review
    from peritus.execution.wallet_risk_store import review_identity as risk_review
    owner(conn);last=latest(conn,wallet)
    result={'review_sequence':last['sequence'] if last else 0,'previous_review_hash':last['packet_hash'] if last else ZERO,
        'wallet':None,'risk':None,'historical_replay_verified':False}
    for kind,table,current in (('wallet','execution_wallet_book',wallet_review()),('risk','execution_risk_book',risk_review())):
        row=conn.execute('SELECT * FROM '+table+' WHERE wallet=%s',(wallet,)).fetchone()
        if row:
            result[kind]={'manifest_hash':row['manifest_hash'],'head_hash':row['head_hash'],'sequence':row['sequence'],
                'original_review_hash':row['manifest']['review_hash'],'current_review_hash':current,
                'accepted_review_hash':last['packet']['to_'+kind+'_review'] if last else row['manifest']['review_hash']}
    return result


def review(dsn,request,config):
    from peritus.execution import activation
    from peritus.execution.wallet_ledger_store import LedgerStore,review_identity as wallet_review
    from peritus.execution.wallet_risk_store import RiskStore,review_identity as risk_review
    from psycopg.types.json import Jsonb
    command=request.model_dump(mode='json');wallet=request.wallet
    with RiskStore(dsn).transaction(wallet) as conn:
        owner(conn);root=activation.ActivationStore.root(conn,lock=True)
        prior=activation.ActivationStore.old(conn,request.id,command)
        if prior:
            latest(conn,wallet)
            return prior
        if (root['execution_wallet']!=wallet or root['execution_revision']!=request.expected_revision
            or root['execution_mode'] not in ('disabled','shadow','halted')):
            raise ValueError('source_review_original_restricted_authority_required')
        if request.engineering_hash!=activation.engineering_identity(config.parent):raise ValueError('source_review_exact_engineering_required')
        last=latest(conn,wallet);sequence=last['sequence'] if last else 0;previous=last['packet_hash'] if last else ZERO
        if request.expected_review_sequence!=sequence or request.previous_review_hash!=previous:
            raise ValueError('source_review_predecessor_changed')
        with owner_replay(conn):
            w,balances=LedgerStore(dsn).load(conn,wallet)
            r,state=RiskStore(dsn).load(conn,wallet)
        if w['head_hash']!=request.wallet_head_hash or r['head_hash']!=request.risk_head_hash:
            raise ValueError('source_review_original_book_heads_changed')
        if RiskStore.missing_original(conn,wallet):raise ValueError('source_review_original_risk_counts_required')
        targets={'wallet':wallet_review(),'risk':risk_review()}
        if (root['execution_engineering_hash']==request.engineering_hash
            and all((last['packet']['to_'+kind+'_review'] if last else book['manifest']['review_hash'])==targets[kind]
                for kind,book in (('wallet',w),('risk',r)))):raise ValueError('source_review_already_current')
        packet={'version':'execution_source_review_v1','request':command}
        for kind,book,value in (('wallet',w,balances),('risk',r,state)):
            packet.update({kind+'_manifest_hash':book['manifest_hash'],kind+'_sequence':book['sequence'],
                kind+'_state_hash':digest(value),'to_'+kind+'_review':targets[kind],
                'from_'+kind+'_review':last['packet']['to_'+kind+'_review'] if last else book['manifest']['review_hash']})
        h=digest(packet)
        conn.execute('''INSERT INTO execution_source_review(id,wallet,sequence,previous_hash,packet,canonical_packet,packet_hash)
          VALUES(%s,%s,%s,%s,%s,%s,%s)''',(request.id,wallet,sequence+1,previous,Jsonb(packet),canonical(packet).decode(),h))
        envelope=dict(root['execution_envelope']);envelope['engineering_hash']=request.engineering_hash
        value=activation.ActivationStore.state(root)|{'engineering_hash':request.engineering_hash,'envelope':envelope}
        return activation.ActivationStore.append(conn,root,request.id,command,value,{'source_review_hash':h})
