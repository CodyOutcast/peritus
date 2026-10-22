"""Private native forward decisions. No provider, signer or qualification I/O.

Arming and immutable receipts bind the exact finalist's future dates. This module
does not expose protected capture to research/model callers or backfill a missed
decision. Quotes/position protection and full-period acceptance are separate.
"""
import asyncio
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import time
import uuid

from psycopg.types.json import Jsonb
from polars.exceptions import PolarsError

from peritus.data.solana import Decoder
from peritus.engine.screen import form_decision,index_round
from peritus.execution import shadow,shadow_operations as ops,accounts
from peritus.research.calendar import entry_cutoff
from peritus.research.dataset import extract_round
from peritus.research.evaluate import audit_compatible
from peritus.research.files import checksum,private_artifact
from peritus.research.run import pinned_kernel


def utc(value):return accounts.stamp(value.isoformat() if isinstance(value,datetime) else value)


async def compatible(settings,book,source):
    project=settings.config_file.parent.parent
    async with pinned_kernel(project,source,book['source_hash'],settings.data_dir) as frozen:
        audit_compatible(project,frozen)
        for name in ('engine/screen.py','engine/allocation.py','engine/amm.py','research/spec.py'):
            path=Path('src/peritus')/name
            if checksum(project/path)!=checksum(frozen/path):raise shadow.ShadowError('shadow_frozen_strategy_changed')


async def arm(pool,settings,finalist_id):
    """Explicit private call before the window; never manufacture future dates."""
    async with pool.connection() as conn:
        finalist=await (await conn.execute('SELECT * FROM finalist_commitment WHERE id=%s',(finalist_id,))).fetchone()
        if finalist is None:raise shadow.ShadowError('shadow_finalist_required')
        existing=await (await conn.execute('SELECT * FROM shadow_session WHERE finalist_id=%s',(finalist_id,))).fetchone()
        if existing:
            book,_=await ops.recover(conn,existing['book_id'],lock=True)
            if book['wallet']!=settings.trading_wallet_address:raise shadow.ShadowError('shadow_wallet_binding')
            return book|{'finalist_id':str(finalist_id),'armed_at':existing['armed_at'].isoformat(),'deduplicated':True}
        enabled=await (await conn.execute('SELECT research_running FROM control WHERE singleton')).fetchone()
        if not enabled['research_running']:raise shadow.ShadowError('shadow_research_not_enabled')
        book=await ops.open_in_transaction(conn,settings,finalist['source_run_id'],finalist['variant_id'])
        await compatible(settings,book,private_artifact(settings.data_dir,finalist['relative_path']))
        book,current=await ops.recover(conn,uuid.UUID(book['id']),lock=True)
        old=await (await conn.execute('SELECT * FROM shadow_session WHERE book_id=%s',(book['id'],))).fetchone()
        if old:
            if old['finalist_id']!=finalist_id:raise shadow.ShadowError('shadow_session_identity_immutable')
            return book|{'finalist_id':str(finalist_id),'armed_at':old['armed_at'].isoformat(),'deduplicated':True}
        await conn.execute('INSERT INTO shadow_session(book_id,finalist_id) VALUES(%s,%s)',(book['id'],finalist_id))
        row=await (await conn.execute('SELECT armed_at FROM shadow_session WHERE book_id=%s',(book['id'],))).fetchone()
        return book|{'finalist_id':str(finalist_id),'armed_at':row['armed_at'].isoformat(),'deduplicated':False}


def computed(book,history,refs,when,*,blocked=None):
    """The same frozen feature function/ranking is used by the research engine."""
    when=utc(when);spec=shadow.specification(book['spec'])
    decision=(form_decision(history,when,spec) if blocked is None else
        {'decision_at':when.isoformat(),'status':'skipped','reason':blocked,'cohort':[],'feature_available_at':None})
    evidence={'version':'native_shadow_decision_v1','book_hash':book['book_hash'],'source_hash':book['source_hash'],
        'config_hash':book['config_hash'],'review_hash':book['review_hash'],'decision_at':when.isoformat(),
        'input_refs':refs,'decision':decision,'engine_features_computed':blocked is None,
        'qualification_eligible':False,'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False}
    target=None
    if decision['status']=='formed':
        selected=sorted((p for p in decision['cohort'] if p['selected']),key=lambda p:(-p['score'],p['mint']))
        ranked=[shadow.Ranked(mint=p['mint'],pool=p['pool'],score=format(Decimal(str(p['score'])),'f')) for p in selected]
        target=shadow.Target(id=uuid.uuid5(uuid.UUID(book['id']),'decision:'+when.isoformat()),book_hash=book['book_hash'],
            feature_evidence_hash=shadow.digest(evidence),decision_at=when,available_at=utc(decision['feature_available_at']),ranked=ranked)
    return evidence,target


async def native_inputs(conn,when,spec):
    start=when-timedelta(minutes=spec.warmup_minutes+6)
    records=await (await conn.execute('''SELECT s.id,s.due_at,s.decided_at,s.policy_version,s.selected_pools,
        collection_round_identity(s.id) AS input_hash,row_to_json(r) AS raw,
        coalesce((SELECT json_agg(a ORDER BY a.kind,a.id) FROM artifact a WHERE a.first_received=r.first_received
          AND a.kind IN ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')),'[]') AS derived
        FROM snapshot_round s JOIN artifact r ON r.id=s.id WHERE s.due_at>=%s AND s.due_at<=%s AND s.decided_at<=%s
        ORDER BY s.due_at LIMIT %s''',(start,when,when,spec.warmup_minutes+8))).fetchall()
    if len(records)>spec.warmup_minutes+7:raise shadow.ShadowError('shadow_native_history_bound')
    gaps=await (await conn.execute('''SELECT 1 FROM coverage_gap WHERE started_at<%s AND coalesce(ended_at,%s)>=%s
        AND recovered_at IS NULL LIMIT 1''',(when,when,start))).fetchone()
    return records,bool(gaps)


def feature_history(settings,records,deadline=None):
    decoder=Decoder(settings.config_file.parent);history=[]
    fields=('mint','pool','selected','valid','controls_reviewed','spot_quote','quote_reserve','graduated_at')
    for record in records:
        if deadline is not None and time.monotonic()>deadline:raise TimeoutError('shadow_feature_compute_deadline')
        row,_,_=extract_round(settings.data_dir,record,decoder)
        # Audit the complete native state; retain only the existing feature
        # function's inputs across the bounded warmup, not verbose quote state.
        row['observations']=[{key:p[key] for key in fields} for p in row['observations']]
        history.append(index_round(row))
    return history


def check_receipt(book,row):
    proof=row['evidence'];when=utc(row['decision_at'])
    if (proof.get('version')!='native_shadow_decision_v1'
        or proof.get('decision',{}).get('status') not in ('formed','skipped')
        or type(proof.get('engine_features_computed')) is not bool
        or row['id']!=uuid.uuid5(uuid.UUID(book['id']),'decision:'+when.isoformat())
        or row['book_id']!=uuid.UUID(book['id']) or row['evidence_hash']!=shadow.digest(proof)
        or any(proof.get(key)!=book[key] for key in ('book_hash','source_hash','config_hash','review_hash'))
        or utc(proof['decision_at'])!=when or utc(proof['decision']['decision_at'])!=when
        or any(proof.get(key) is not False for key in ('qualification_eligible','quote_shadow_accepted','fill_authorized','trading_authorized'))):
        raise shadow.ShadowError('shadow_decision_evidence_changed')


async def decide(pool,settings,book_id,when):
    """One original decision, atomic evidence/target commit, no retrospective fill."""
    when=utc(when)
    async with pool.connection() as conn:
        book,current=await ops.recover(conn,book_id,lock=True)
        if book['wallet']!=settings.trading_wallet_address:raise shadow.ShadowError('shadow_wallet_binding')
        identity=uuid.uuid5(book_id,'decision:'+when.isoformat())
        old=await (await conn.execute('SELECT * FROM shadow_decision WHERE book_id=%s AND decision_at=%s',(book_id,when))).fetchone()
        if old:
            check_receipt(book,old)
            if old['target_event_id']:
                target=await (await conn.execute('SELECT * FROM shadow_event WHERE id=%s',(old['target_event_id'],))).fetchone()
                if (not target or target['book_id']!=book_id or target['command'].get('kind')!='target'
                    or target['command']['target']['id']!=str(old['id'])
                    or target['command']['target']['feature_evidence_hash']!=old['evidence_hash']):
                    raise shadow.ShadowError('shadow_decision_target_changed')
            return old|{'deduplicated':True}
        session=await (await conn.execute('''SELECT c.* FROM shadow_session s JOIN finalist_commitment c ON c.id=s.finalist_id
            WHERE s.book_id=%s''',(book_id,))).fetchone()
        now=datetime.now(timezone.utc);spec=shadow.specification(book['spec'])
        if session is None:raise shadow.ShadowError('shadow_session_required')
        if not session['begins_at']<=when<session['ends_at']:raise shadow.ShadowError('shadow_decision_outside_window')
        if when.timestamp()%(60*spec.decision_minutes) or not timedelta()<=now-when<=timedelta(seconds=spec.observation_max_age_seconds):
            raise shadow.ShadowError('shadow_decision_clock_or_cadence')
        enabled=await (await conn.execute('SELECT research_running FROM control WHERE singleton')).fetchone()
        if not enabled['research_running']:raise shadow.ShadowError('shadow_research_not_enabled')
        await compatible(settings,book,private_artifact(settings.data_dir,session['relative_path']))
        records,gaps=await native_inputs(conn,when,spec)
        refs=[{'id':str(r['id']),'input_hash':r['input_hash'],'due_at':utc(r['due_at']).isoformat(),
            'available_at':utc(r['decided_at']).isoformat()} for r in records]
        blocked='capture_gap' if gaps else 'period_entry_cutoff' if when>=entry_cutoff(session['ends_at'],spec) else None
        history=[]
        if blocked is None:
            try:history=await asyncio.to_thread(feature_history,settings,records,time.monotonic()+10)
            except TimeoutError:blocked='feature_compute_timeout'
            except (OSError,EOFError,ValueError,KeyError,TypeError,ArithmeticError,PolarsError):blocked='invalid_native_evidence'
        evidence,target=computed(book,history,refs,when,blocked=blocked)
        recorded=datetime.now(timezone.utc);event_id=None
        if target:
            event_id=uuid.uuid5(target.id,'target-event')
            await ops.append(conn,book,current,event_id,{'kind':'target','target':shadow.target_manifest(book,target,now=recorded,state=current['state'])},recorded)
        row=await (await conn.execute('''INSERT INTO shadow_decision(id,book_id,decision_at,recorded_at,evidence_hash,evidence,target_event_id)
            VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *''',(identity,book_id,when,recorded,shadow.digest(evidence),Jsonb(evidence),event_id))).fetchone()
        return row|{'deduplicated':False}
