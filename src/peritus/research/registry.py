"""Append-only idea/configuration memory and bounded research-batch reservations."""
from datetime import datetime,timedelta,timezone,date
import hashlib
import json
from pathlib import Path
import unicodedata
import uuid

from psycopg.types.json import Jsonb
from pydantic import BaseModel,ConfigDict,Field

from peritus.research.files import canonical
from peritus.research.policy import load_policy,split_plan

NAMESPACE=uuid.UUID('685e8f51-6774-4fd1-88fa-0bf99f2e9fb6')


def normalized(value):
    value=unicodedata.normalize('NFKC',value).casefold()
    return ' '.join(''.join(c if c.isalnum() else ' ' for c in value).split())


class IdeaSpec(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    title: str=Field(min_length=5,max_length=200)
    mechanism_key: str=Field(min_length=5,max_length=120)
    feature_family: str=Field(pattern=r'^[a-z][a-z0-9_]{1,63}$')
    universe: str=Field(pattern=r'^[a-z][a-z0-9_]{1,63}$')
    mechanism: str=Field(min_length=30,max_length=4000)
    falsifier: str=Field(min_length=30,max_length=4000)

    @property
    def digest(self):
        # Stable mechanism key, never display title or parameter configuration.
        return hashlib.sha256(canonical({'key':normalized(self.mechanism_key),
            'feature_family':self.feature_family,'universe':self.universe})).hexdigest()


def load_idea(config,path=None):
    return IdeaSpec.model_validate_json((path or config/'research/momentum_idea.json').read_text())


async def register_idea(conn,idea):
    identity=uuid.uuid5(NAMESPACE,idea.digest)
    await conn.execute('''INSERT INTO alpha_idea(id,dedup_hash,mechanism_key,title,feature_family,universe,mechanism,falsifier)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(dedup_hash) DO NOTHING''',
        (identity,idea.digest,normalized(idea.mechanism_key),idea.title,idea.feature_family,idea.universe,idea.mechanism,idea.falsifier))
    return identity


async def register_variant(conn,idea_id,config,config_hash,legacy=False):
    calculated=hashlib.sha256(json.dumps(config,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if calculated!=config_hash:raise ValueError('Variant configuration hash mismatch')
    identity=uuid.uuid5(idea_id,config_hash)
    await conn.execute('''INSERT INTO strategy_variant(id,idea_id,config_hash,config,legacy) VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(idea_id,config_hash) DO NOTHING''',(identity,idea_id,config_hash,Jsonb(config),legacy))
    return identity


async def create_batch(conn,idea_id,start,policy,now=None,*,calendar_version=None):
    now=now or datetime.now(timezone.utc);plan=split_plan(start,policy)
    calendar_version=calendar_version or ('prospective_v2' if policy.version=='sol-sqn-v2' else 'fixed_v1')
    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
    existing=await (await conn.execute('SELECT * FROM research_batch WHERE idea_id=%s AND starts_at=%s',
        (idea_id,plan['starts_at']))).fetchone()
    if existing:
        if existing['policy_hash']!=policy.digest:raise ValueError('Existing batch policy is immutable')
        if existing['calendar_version']!=calendar_version:raise ValueError('Existing batch calendar is immutable')
        return existing
    if calendar_version=='fixed_v1' and plan['validation_end']<=now:raise ValueError('New holdout must begin in the future')
    prior=await (await conn.execute('SELECT * FROM research_batch WHERE idea_id=%s ORDER BY starts_at DESC LIMIT 1',(idea_id,))).fetchone()
    if prior and plan['starts_at']<prior['starts_at']+timedelta(days=policy.minimum_batch_step_days):
        raise ValueError('New batch cannot reset a search budget inside the weekly step')
    overlap=await (await conn.execute('''SELECT 1 FROM research_batch WHERE idea_id=%s
        AND validation_end<%s AND holdout_end>%s''',(idea_id,plan['holdout_end'],plan['validation_end']))).fetchone()
    if overlap and calendar_version=='fixed_v1':raise ValueError('Holdout overlaps an earlier consumed or reserved batch')
    identity=uuid.uuid5(idea_id,plan['starts_at'].isoformat()+policy.digest)
    await conn.execute('''INSERT INTO research_batch(id,idea_id,starts_at,development_end,validation_end,holdout_end,policy_hash,policy,calendar_version)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,idea_id,plan['starts_at'],plan['development_end'],
        plan['validation_end'],plan['holdout_end'],policy.digest,Jsonb(policy.model_dump()),calendar_version))
    return await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(identity,))).fetchone()


async def prepare(conn,settings,spec,idea_file=None,now=None):
    now=now or datetime.now(timezone.utc);config=settings.config_file.parent
    idea=load_idea(config,idea_file);policy=load_policy(config)
    if idea_file is None and spec.name!='liquidity_age_residual_momentum_v1':
        raise ValueError('A different research program requires an explicit idea specification')
    idea_id=await register_idea(conn,idea)
    batch=await (await conn.execute('SELECT * FROM research_batch WHERE idea_id=%s ORDER BY starts_at DESC LIMIT 1',(idea_id,))).fetchone()
    if batch is None:
        first=await (await conn.execute('SELECT min(due_at) AS first FROM snapshot_round')).fetchone()
        first=(first['first'] or now).astimezone(timezone.utc)
        # Start the nominal validation calendar at the first complete UTC day.
        start=(first+timedelta(days=bool(first.time()!=datetime.min.time()))).date()
        # Prefer the deliberate startup's audited development interval. Missing
        # history remains a planned/waiting batch; it cannot pass the freeze gate.
        native_v2=policy.version=='sol-sqn-v2' and getattr(spec,'cost_model',None)=='native_sol_rank_budget_v2'
        if native_v2:
            ready=await (await conn.execute("SELECT details,updated_at,state FROM service_status WHERE name='collection_integrity'")).fetchone()
            if ready and ready['state']=='ready' and timedelta(0)<=now-ready['updated_at']<timedelta(minutes=5) and ready['details'].get('development_data_ready'):
                start=datetime.fromisoformat(ready['details']['development_begins_at']).date()
        batch=await create_batch(conn,idea_id,start,policy,now,calendar_version='prospective_v2' if native_v2 else 'fixed_v1')
    if batch['policy_hash']!=policy.digest:raise ValueError('Active batch policy differs; explicitly plan a fresh versioned batch')
    variant=await register_variant(conn,idea_id,spec.model_dump(),spec.digest)
    prior=await (await conn.execute('SELECT 1 FROM strategy_trial WHERE batch_id=%s AND variant_id=%s',(batch['id'],variant))).fetchone()
    if not prior:
        native_v2=policy.version=='sol-sqn-v2' and getattr(spec,'cost_model',None)=='native_sol_rank_budget_v2'
        if native_v2:
            frozen=await (await conn.execute('SELECT 1 FROM finalist_commitment WHERE batch_id=%s',(batch['id'],))).fetchone()
            if frozen:raise ValueError('Finalist is frozen; no further batch configurations')
            if batch['calendar_version']=='prospective_v2':
                validation=await (await conn.execute('SELECT 1 FROM validation_commitment WHERE batch_id=%s',(batch['id'],))).fetchone()
                if validation:
                    from peritus.research.calendar import batch_windows
                    await batch_windows(conn,batch['id'],'calibration')
        elif now>=batch['validation_end']:raise ValueError('Final calibration is closed; plan a fresh batch for new configurations')
        count=await (await conn.execute('SELECT count(*) AS n FROM strategy_trial WHERE batch_id=%s',(batch['id'],))).fetchone()
        if count['n']>=min(spec.maximum_trials,policy.maximum_trials,batch['policy']['maximum_trials']):
            raise ValueError('Research configuration allowance exhausted')
    await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(batch['id'],variant))
    return {'idea_id':idea_id,'variant_id':variant,'batch_id':batch['id'],'policy_hash':policy.digest}


async def seed_history(conn,settings):
    """Attach original facts; never relabel a legacy report as a modern pass."""
    config=settings.config_file.parent;idea=load_idea(config);policy=load_policy(config)
    idea_id=await register_idea(conn,idea)
    rows=await (await conn.execute("SELECT * FROM research_run WHERE search_family='liquidity_age_residual_momentum_v1' AND variant_id IS NULL ORDER BY created_at")).fetchall()
    for row in rows:
        legacy=row['config'].get('direction')!='long_only' or row['config'].get('maximum_trials',20)>10
        variant=await register_variant(conn,idea_id,row['config'],row['config_hash'],legacy)
        await conn.execute('UPDATE research_run SET variant_id=%s WHERE id=%s',(variant,row['id']))
    return idea_id


async def library(conn,limit=100):
    # Development screens and simulated books cannot certify a strategy. No
    # agent label, gross return or past success grants current eligibility.
    return await (await conn.execute('''SELECT v.id,v.idea_id,v.config_hash,v.config,v.legacy,i.title,i.mechanism_key,
        i.feature_family,i.universe,r.id AS latest_run,r.kind,r.state,r.outcome,r.finished_at,r.summary,
        CASE WHEN r.variant_id=v.id THEN 'candidate' ELSE v.config->>'selection_role' END AS evidence_role,
        CASE WHEN v.legacy THEN 'legacy_research'
             WHEN r.id IS NULL THEN 'untested'
             WHEN r.state='technical_failure' THEN 'technical_failure'
             ELSE 'research_only' END AS eligibility
        FROM strategy_variant v JOIN alpha_idea i ON i.id=v.idea_id
        LEFT JOIN LATERAL(SELECT run.* FROM research_run run WHERE run.variant_id=v.id OR EXISTS(
            SELECT FROM research_run_reference ref WHERE ref.run_id=run.id AND ref.variant_id=v.id)
            ORDER BY run.created_at DESC LIMIT 1) r ON true
        ORDER BY i.created_at,v.created_at LIMIT %s''',(limit,))).fetchall()
