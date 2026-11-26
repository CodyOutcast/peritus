"""Prospective holdout reservations; no sealed evaluator or qualification.

Commit the already counted variant and its completed source evidence. Reserving
dates prevents approved development catalogs from exporting them. Native capture
is still plaintext to trusted operators; this is not a full sealing boundary.
"""
from contextlib import asynccontextmanager
import uuid
from datetime import datetime, timezone
from peritus.research.gates import forward_shadow_window
from psycopg import sql
from psycopg.types.json import Jsonb

from peritus.db import make_pool
from peritus.research.files import checksum, private_artifact
from peritus.research.calendar import future_window,batch_windows,serialized

WINDOW_LOCK=71933509


@asynccontextmanager
async def window_lock(conn):
    """Acquire before taking a catalog snapshot; always release pooled sessions."""
    try:
        await conn.execute('SELECT pg_advisory_lock(%s)',(WINDOW_LOCK,))
        await conn.commit()
        yield
    finally:
        try:
            await conn.rollback()
            await conn.execute('SELECT pg_advisory_unlock(%s)',(WINDOW_LOCK,))
            await conn.commit()
        except BaseException:
            # Never return a potentially still-locked session to the pool.
            await conn.close()
            raise


async def disclose(conn,begins_at,ends_at):
    await conn.execute('''INSERT INTO research_disclosure(id,begins_at,ends_at,kind)
        VALUES(%s,%s,%s,'development_catalog')''',(uuid.uuid4(),begins_at,ends_at))


async def commit(conn,root,batch_id,variant_id,run_id,*,stage='holdout'):
    """Caller transaction must commit before reporting a successful reservation."""
    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
    await conn.execute('SELECT pg_advisory_xact_lock(%s)',(WINDOW_LOCK,))
    if stage not in ('holdout','validation'):raise ValueError('Unknown evaluation stage')
    table=sql.Identifier('finalist_commitment' if stage=='holdout' else 'validation_commitment')
    existing=await (await conn.execute(sql.SQL('SELECT * FROM {} WHERE batch_id=%s').format(table),(batch_id,))).fetchone()
    if existing:
        if existing['variant_id']!=variant_id or existing['source_run_id']!=run_id:
            raise ValueError('This batch already has an immutable finalist')
        dates=({'begins_at':existing['begins_at'].isoformat(),'ends_at':existing['ends_at'].isoformat(),
            'frozen_at':existing['committed_at'].isoformat()} if existing['numeric_gate'] is not None else {})
        return {'id':str(existing['id']),'deduplicated':True,'scope':'reservation_only',**dates}
    row=await (await conn.execute('''SELECT b.calendar_version,b.development_end,b.validation_end,b.holdout_end,b.policy_hash,b.policy,b.program_id,
        p.validation_begins_at AS sealed_validation_begin,p.validation_ends_at AS sealed_validation_end,
        p.policy->>'version' AS program_version,research_program_validation_windows(b.program_id) AS validation_windows,
        v.config,v.config_hash,r.source_hash,r.kind,r.summary,
        a.relative_path,a.byte_size FROM research_batch b JOIN strategy_variant v ON v.id=%s
        LEFT JOIN LATERAL research_effective_program(b.program_id) p ON p.id=b.program_id
        JOIN research_run r ON r.id=%s JOIN research_artifact a ON a.run_id=r.id AND a.name='source.tar.gz'
        WHERE b.id=%s''',(variant_id,run_id,batch_id))).fetchone()
    if not row:raise ValueError('Finalist requires completed frozen source evidence')
    # Large cached rounds may have been evicted. The small permanent source
    # bundle remains local and is independently checksum-verified here.
    path=private_artifact(root,row['relative_path'])
    if path.stat().st_size!=row['byte_size'] or checksum(path)!=row['source_hash']:
        raise ValueError('Finalist source artifact checksum mismatch')
    begins=row['validation_end' if stage=='holdout' else 'development_end']
    ends=row['holdout_end' if stage=='holdout' else 'validation_end']
    gate=None
    if row['calendar_version']=='prospective_v2':
        from peritus.research.gates import assess,development_coverage
        from peritus.research.policy import ResearchPolicy
        policy=ResearchPolicy.model_validate(row['policy'])
        expected=await batch_windows(conn,batch_id,'development' if stage=='validation' else 'calibration')
        data=row['summary'].get('data',{})
        if data.get('evidence_windows')!=serialized(expected):raise ValueError('Freeze requires the exact observed development/calibration windows')
        metrics=(row['summary']['replay'] if row['kind']=='portfolio_replay' else
            row['summary']['study']['cases']['baseline']['books'][row['config'].get('selection_role','candidate')]['summary'])
        gate=assess(metrics,'development',policy,coverage_complete=development_coverage(data,policy)
            and not metrics.get('counts',{}).get('unresolved_evidence_boundary',0),config_hash=row['config_hash'])
        if gate['outcome']!='passed':raise ValueError('Freeze requires a passing trusted development/calibration gate')
        now=(await (await conn.execute('SELECT clock_timestamp() AS now')).fetchone())['now']
        if expected[-1]['ends_at']>now:raise ValueError('Freeze requires complete observed evidence')
        actual=future_window(now,7 if stage=='validation' else 3)
        if row['program_id'] and stage=='validation':
            if row['program_version']=='historical_oos_program_v2' and not row['validation_windows']:
                raise ValueError('Seven eligible untouched OOS days are required before candidate freeze')
            actual={'begins_at':row['sealed_validation_begin'],'ends_at':row['sealed_validation_end']}
        begins,ends=actual['begins_at'],actual['ends_at']
    elif stage=='holdout' and row['policy'].get('version')=='sol-sqn-v2' and row['config'].get('cost_model')=='native_sol_rank_budget_v2':
        now=datetime.now(timezone.utc)
        if now<row['validation_end']:raise ValueError('Final calibration follows the complete seven-day validation')
        window=forward_shadow_window(row['validation_end'],now)
        begins,ends=window['begins_at'],window['ends_at']
    identity=uuid.uuid5(batch_id,'finalist_holdout_v1' if stage=='holdout' else 'validation_v1')
    await conn.execute(sql.SQL('''INSERT INTO {}(id,batch_id,variant_id,source_run_id,config_hash,
        source_hash,policy_hash,relative_path,begins_at,ends_at,numeric_gate) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''').format(table),
        (identity,batch_id,variant_id,run_id,row['config_hash'],row['source_hash'],row['policy_hash'],
         row['relative_path'],begins,ends,Jsonb(gate) if gate else None))
    dates={}
    if gate:
        saved=await (await conn.execute(sql.SQL('SELECT committed_at FROM {} WHERE id=%s').format(table),(identity,))).fetchone()
        dates={'begins_at':begins.isoformat(),'ends_at':ends.isoformat(),'frozen_at':saved['committed_at'].isoformat()}
    return {'id':str(identity),'deduplicated':False,'scope':'reservation_only',**dates}


async def abandon(conn,identity,*,stage='holdout'):
    """Explicit evaluator/owner operation consumes the entire reserved period."""
    await conn.execute('SELECT pg_advisory_xact_lock(%s)',(WINDOW_LOCK,))
    if stage not in ('holdout','validation'):raise ValueError('Unknown evaluation stage')
    table=sql.Identifier('finalist_commitment' if stage=='holdout' else 'validation_commitment')
    column=sql.Identifier('commitment_id' if stage=='holdout' else 'validation_id')
    kind='abandoned_finalist' if stage=='holdout' else 'abandoned_validation'
    row=await (await conn.execute(sql.SQL('SELECT * FROM {} WHERE id=%s').format(table),(identity,))).fetchone()
    if not row:raise ValueError('Unknown finalist commitment')
    existing=await (await conn.execute(sql.SQL('SELECT id,kind FROM research_disclosure WHERE {}=%s').format(column),(identity,))).fetchone()
    if existing and existing['kind']!=kind:raise ValueError('Published evaluation cannot be relabeled abandoned')
    if not existing:
        await conn.execute(sql.SQL('''INSERT INTO research_disclosure(id,begins_at,ends_at,kind,{})
            VALUES(%s,%s,%s,%s,%s)''').format(column),(uuid.uuid4(),row['begins_at'],row['ends_at'],kind,identity))
    return {'id':str(identity),'deduplicated':bool(existing),'state':'abandoned','window_consumed':True}


async def manage(settings,operation,*identities):
    async with make_pool(settings.database_dsn) as pool:
        await pool.wait(timeout=5)
        async with pool.connection() as conn:
            if operation in ('commit','commit-validation'):
                batch_id,variant_id,run_id=identities
                source=await (await conn.execute('SELECT r.kind,r.config,b.calendar_version,b.program_id FROM research_run r JOIN research_batch b ON b.id=r.batch_id WHERE r.id=%s',(run_id,))).fetchone()
                existing_table='finalist_commitment' if operation=='commit' else 'validation_commitment'
                existing=await (await conn.execute(f'SELECT id FROM {existing_table} WHERE batch_id=%s',(batch_id,))).fetchone()
                if not existing and source and not (source['program_id'] and operation=='commit') and source['calendar_version']=='prospective_v2' and source['kind']=='replay_study' and source['config'].get('study_version')=='matched_replay_stability_v2':
                    from peritus.research.batch_selection import freeze
                    selected=await freeze(conn,settings,batch_id,'calibration' if operation=='commit' else 'development')
                    if selected['state']=='waiting':return selected
                    if selected['outcome']!='selected':return selected
                    if (selected['winner_variant_id'],selected['winner_run_id'])!=(str(variant_id),str(run_id)):
                        # Commit the original population/decision even if the
                        # operator named a weaker candidate. No future dates
                        # are consumed; retry with the exact stored winner.
                        return {'state':'selected_other_candidate','selection':selected,'trading_authorized':False}
            if operation=='commit':return await commit(conn,settings.data_dir,*identities)
            if operation=='abandon':return await abandon(conn,*identities)
            if operation=='commit-validation':return await commit(conn,settings.data_dir,*identities,stage='validation')
            if operation=='abandon-validation':return await abandon(conn,*identities,stage='validation')
            raise ValueError('Unknown finalist operation')
