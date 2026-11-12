"""Minute account snapshots and point-in-time capture admission; no trade stream."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import hashlib
import json
import logging
import shutil
import time

import httpx
from psycopg import Error as DatabaseError
from psycopg.types.json import Jsonb
from psycopg_pool import PoolTimeout

from peritus.data.artifacts import parquet
from peritus.data.activity import activity_excluded, activity_rows, fetch_activity, quiet_since
from peritus.data.rpc import ReadOnlyRPC, RPCBudgetExceeded
from peritus.data.segments import Segments, register
from solders.pubkey import Pubkey

from peritus.data.solana import (AMM, PUMP, SOL, USDC, GLOBAL_CONFIG, FEE_CONFIG,
                                Decoder, DecodeError, account_bytes, token_account, token_mint)
from peritus.operations.records import issue, resolve, status
from peritus.data.token_extensions import review_pool

logger=logging.getLogger('peritus.snapshots')


def policy_record(settings):
    p=settings.policy['capture']
    record={'name':p['admission_policy'],'capacity':p['max_tracked_pools'],
            'quote':p['cohort_quote'],'maximum_age_days':p['maximum_pool_age_days'],
            'maximum_state_age_seconds':p['snapshot_max_age_seconds'],
            'untracked_refresh_seconds':p['untracked_refresh_seconds'],
            'snapshot_seconds':p['pool_snapshot_seconds'],'snapshot_batch':p['snapshot_batch'],
            'quote_mark_max_slot_lag':p['quote_mark_max_slot_lag']}
    for key in ('minimum_quote_sol','retention_quote_sol','followup_minutes','maximum_full_pools',
        'scout_batch','maximum_snapshot_rpc_calls','activity_batch','activity_refresh_seconds',
        'activity_max_age_seconds','activity_minimum_age_minutes','activity_quiet_minutes',
        'minimum_volume_h1_usd','minimum_volume_m5_usd'):
        record[key]=p[key]
    return record


def policy_hash(policy):
    return hashlib.sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()


def decode_state(market, accounts, slot, available_at, decoder):
    pool=market['pool']
    state=decoder.pool(account_bytes(accounts[pool],AMM))
    if state['base_mint']!=market['mint'] or state['quote_mint']!=market['quote_mint'] or state['index']!=0:
        raise DecodeError('Pool identity changed')
    authority=Pubkey.find_program_address([b'pool-authority',bytes(Pubkey.from_string(market['mint']))],Pubkey.from_string(PUMP))[0]
    expected=Pubkey.find_program_address([b'pool',bytes(2),bytes(authority),bytes(Pubkey.from_string(market['mint'])),
                                          bytes(Pubkey.from_string(market['quote_mint']))],Pubkey.from_string(AMM))[0]
    if state['creator']!=str(authority) or pool!=str(expected):raise DecodeError('Canonical pool authority mismatch')
    base=token_account(accounts[state['pool_base_token_account']],market['mint'],pool)
    quote=token_account(accounts[state['pool_quote_token_account']],market['quote_mint'],pool)
    mint=token_mint(accounts[market['mint']])
    if mint['decimals']>18:raise DecodeError('Unsupported decimals')
    if market['quote_mint']!=SOL:raise DecodeError('Quote outside initial snapshot cohort')
    effective=int(quote['amount'])+state['virtual_quote_reserves']
    spot=None
    if int(base['amount'])>0 and effective>0:
        with localcontext() as context:
            context.prec=50
            spot=str(Decimal(effective)/Decimal(base['amount'])*Decimal(10)**(mint['decimals']-9))
    metadata={'pool_state':state,'mint_controls':mint,'base_frozen':base['frozen'],
              'quote_frozen':quote['frozen'],'base_vault':state['pool_base_token_account'],
              'quote_vault':state['pool_quote_token_account']}
    return {'pool':pool,'mint':market['mint'],'quote_mint':market['quote_mint'],
            'slot':slot,'available_at':available_at,'valid':True,'error':None,
            'base_reserve':base['amount'],'quote_reserve':quote['amount'],
            'virtual_quote_reserve':str(state['virtual_quote_reserves']),
            'effective_quote_reserve':str(effective),'base_decimals':mint['decimals'],
            'spot_quote':spot,'metadata':metadata}


def choose_admissions(candidates, decided_at, policy):
    if policy['name']=='sol-physical-quote-depth-v1':
        return legacy_admissions(candidates,decided_at,policy)
    if policy['name']!='sol-depth-activity-followup-v2':raise ValueError('Unknown capture policy')
    now=datetime.fromisoformat(decided_at);eligible=[];reasons={}
    protected={r['pool'] for r in candidates if r.get('protected')}
    for row in candidates:
        pool=row['pool']
        threshold=policy['retention_quote_sol'] if row.get('was_selected') else policy['minimum_quote_sol']
        if row['quote_mint']!=policy['quote']:reason='outside_quote_cohort'
        elif not timedelta(0)<=now-datetime.fromisoformat(row['graduated_at'])<=timedelta(days=policy['maximum_age_days']):reason='outside_capture_age'
        elif not row.get('full_fresh'):reason='scout_only'
        elif not row.get('valid'):reason=row.get('error') or 'state_unavailable'
        elif not row.get('available_at') or not timedelta(0)<=now-datetime.fromisoformat(row['available_at'])<=timedelta(seconds=policy['maximum_state_age_seconds']):reason='stale_or_future_state'
        elif not row.get('controls_supported'):reason='unsupported_token_controls'
        elif int(row.get('base_reserve') or 0)<=0 or int(row.get('quote_reserve') or 0)<=0:reason='empty_reserves'
        elif int(row['quote_reserve'])<Decimal(str(threshold))*10**9:reason='below_capture_depth'
        elif activity_excluded(row,decided_at,policy):reason='persistently_quiet'
        else:eligible.append(row);reason='capacity'
        reasons[pool]=reason
    eligible.sort(key=lambda row:(-int(row['quote_reserve']),row['mint']))
    selected=[];new=0
    for row in eligible:
        if len(selected)>=policy['capacity']:break
        if row['pool'] not in protected:
            if len(protected)+new>=policy['maximum_full_pools']:
                reasons[row['pool']]='outcome_capacity';continue
            new+=1
        selected.append(row['pool']);reasons[row['pool']]='selected'
    return selected,reasons


def legacy_admissions(candidates, decided_at, policy):
    """Collection selection only: physical quote capital, then mint tie-break."""
    now=datetime.fromisoformat(decided_at)
    eligible=[]
    reasons={}
    for row in candidates:
        pool=row['pool']
        if row['quote_mint']!=policy['quote']:reason='outside_quote_cohort'
        elif not row.get('valid'):reason=row.get('error') or 'state_unavailable'
        elif not row.get('available_at'):reason='state_unavailable'
        elif not timedelta(0)<=now-datetime.fromisoformat(row['available_at'])<=timedelta(seconds=policy['maximum_state_age_seconds']):reason='stale_or_future_state'
        elif not timedelta(0)<=now-datetime.fromisoformat(row['graduated_at'])<=timedelta(days=policy['maximum_age_days']):reason='outside_capture_age'
        elif int(row.get('base_reserve') or 0)<=0 or int(row.get('quote_reserve') or 0)<=0:reason='empty_reserves'
        else:
            eligible.append(row);reason='capacity'
        reasons[pool]=reason
    eligible.sort(key=lambda row:(-int(row['quote_reserve']),row['mint']))
    selected=[row['pool'] for row in eligible[:policy['capacity']]]
    for pool in selected:reasons[pool]='selected'
    return selected,reasons


def quote_marks(body,slot,max_lag):
    """Reference conversion marks, never executable quotes or token risk scores."""
    if not body:return {'state':'unavailable'}
    try:
        response=json.loads(body,parse_float=str)
        result={}
        for mint in (SOL,USDC):
            value=response[mint]
            price=Decimal(str(value['usdPrice']))
            lag=slot-int(value['blockId'])
            if not price.is_finite() or price<=0 or not -30<=lag<=max_lag:
                return {'state':'stale_or_invalid'}
            result[mint]={'usd_price':str(price),'slot':int(value['blockId'])}
        return {'state':'valid','values':result,'sol_usdc':str(Decimal(result[SOL]['usd_price'])/Decimal(result[USDC]['usd_price']))}
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return {'state':'unavailable'}


async def fetch_round(settings,pool,rpc,client,due_at,decoder):
    from peritus.data.capture import fetch_round as capture_round
    return await capture_round(settings,pool,rpc,client,due_at,decoder)


def decode_batches(markets,batches,decoder,available_at):
    states={}
    market_by_pool={m['pool']:m for m in markets}
    for batch in batches:
        reply=batch['response']
        accounts=dict(zip(batch['keys'],reply['value'],strict=True))
        for pool,market in market_by_pool.items():
            if pool not in accounts:continue
            try:states[pool]=decode_state(market,accounts,reply['context']['slot'],available_at,decoder)
            except (DecodeError,ValueError,KeyError,TypeError) as exc:
                states[pool]={'pool':pool,'mint':market['mint'],'quote_mint':market['quote_mint'],
                    'slot':reply['context']['slot'],'available_at':available_at,'valid':False,
                    'error':type(exc).__name__,'metadata':{}}
    for pool,market in market_by_pool.items():
        states.setdefault(pool,{'pool':pool,'mint':market['mint'],'quote_mint':market['quote_mint'],
            'slot':None,'available_at':available_at,'valid':False,'error':'missing_pool_account','metadata':{}})
    return list(states.values())


def admission_rows(payload,selected,reasons,identity):
    rows=[];selected=set(selected);version=policy_hash(payload['policy'])
    for candidate in payload['candidates']:
        row=dict(candidate)
        if 'activity' in row:row['activity_json']=json.dumps(row.pop('activity'),sort_keys=True)
        rows.append(row|{'selected':row['pool'] in selected,'reason':reasons[row['pool']],
            'decided_at':payload['decided_at'],'policy_version':version,'raw_artifact':identity})
    return rows


def quantitative_fields(state,marks,graduated_at):
    """Reference quantities, never executable prices or circulating market cap."""
    metadata=state['metadata'];mint=metadata.get('mint_controls') or {}
    price=depth=fdv=None
    if state['valid'] and marks['state']=='valid':
        with localcontext() as context:
            context.prec=50
            sol_usdc=Decimal(marks['sol_usdc'])
            depth=str(Decimal(state['quote_reserve'])/10**9*sol_usdc)
            if state.get('spot_quote') is not None:
                price=str(Decimal(state['spot_quote'])*sol_usdc)
                fdv=str(Decimal(price)*Decimal(mint['supply'])/10**mint['decimals'])
    return {'mint_supply':mint.get('supply'),'spot_reference_usdc':price,
        'physical_quote_depth_usdc':depth,'fdv_reference_usdc':fdv,
        'age_seconds':int((datetime.fromisoformat(state['available_at'])-datetime.fromisoformat(graduated_at)).total_seconds())}


async def project_snapshot(conn,root,manifest,rows,decoder):
    if len(rows)!=1:raise ValueError('One closed evidence artifact per snapshot round is required')
    receipt=rows[0];payload=receipt['payload']
    decided_at=payload['decided_at'];policy=payload['policy'];version=policy_hash(policy)
    states=decode_batches(payload['markets'],payload['batches'],decoder,decided_at)
    selected,reasons=choose_admissions(payload['candidates'],decided_at,policy)
    due=datetime.fromisoformat(payload['due_at'])
    previous=await (await conn.execute('SELECT due_at FROM snapshot_round ORDER BY due_at DESC LIMIT 1')).fetchone()
    active=await (await conn.execute('SELECT pool FROM pool_tracking WHERE admitted_at IS NOT NULL AND removed_at IS NULL')).fetchall()
    active={row['pool'] for row in active}
    v2=policy['name']=='sol-depth-activity-followup-v2'
    if v2:
        from peritus.data.capture import scout_rows
        scouts=scout_rows(payload['scout_markets'],payload['scout_batches'],payload['discovery'],decoder)
        for scout in scouts:
            await conn.execute('''INSERT INTO pool_tracking(pool,mint,scouted_at,scout_slot,
                scout_quote_reserve,scout_error,metadata,policy_version,admission_reason)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'scout_only') ON CONFLICT(pool) DO UPDATE SET
                scouted_at=excluded.scouted_at,scout_slot=excluded.scout_slot,
                scout_quote_reserve=excluded.scout_quote_reserve,scout_error=excluded.scout_error,
                metadata=pool_tracking.metadata||excluded.metadata''',
                (scout['pool'],scout['mint'],scout['available_at'],scout['slot'],scout['quote_reserve'],scout['error'],Jsonb(scout['metadata']),version))
        for point in activity_rows(payload['activity_batches']):
            candidate=next(c for c in payload['candidates'] if c['pool']==point['pool'])
            await conn.execute('''UPDATE pool_tracking SET activity_checked_at=%s,activity=%s,quiet_since=%s
                WHERE pool=%s''',(point['available_at'],Jsonb(point|{'raw_artifact':manifest['id'],'raw_sha256':manifest['sha256']}),
                candidate['quiet_since'],point['pool']))
        await parquet(conn,root,manifest,'pool_scout',[{k:s[k] for k in ('pool','mint','quote_mint','slot','available_at','valid','quote_reserve','error')}|
            {'metadata_json':json.dumps(s['metadata'],sort_keys=True),'raw_artifact':manifest['id']} for s in scouts],version)
        await parquet(conn,root,manifest,'pool_activity',[p|{'raw_artifact':manifest['id']} for p in activity_rows(payload['activity_batches'])],version)
    if previous and due>previous['due_at']+timedelta(seconds=policy['snapshot_seconds']):
        await conn.execute('''INSERT INTO coverage_gap(source,started_at,ended_at,reason,evidence_artifact)
            VALUES('snapshots',%s,%s,'missed_sampling_round; historical account state unavailable',%s)''',
            (previous['due_at']+timedelta(seconds=policy['snapshot_seconds']),due,manifest['id']))
    for state in states:
        if not state['valid'] and state['pool'] in active:
            await conn.execute('''INSERT INTO coverage_gap(source,pool,started_at,reason,evidence_artifact)
                SELECT 'snapshots',%s,%s,'active_pool_state_unavailable',%s
                WHERE NOT EXISTS(SELECT 1 FROM coverage_gap WHERE source='snapshots' AND pool=%s AND ended_at IS NULL)''',
                (state['pool'],decided_at,manifest['id'],state['pool']))
        elif state['valid']:
            # Resuming observations ends a hole; it does not repair past states.
            await conn.execute("UPDATE coverage_gap SET ended_at=%s WHERE source='snapshots' AND pool=%s AND ended_at IS NULL",
                               (decided_at,state['pool']))
        metadata={**state['metadata'],'valid':state['valid'],'error':state['error'],'evidence_artifact':manifest['id']}
        await conn.execute('''INSERT INTO pool_tracking(pool,mint,latest_slot,latest_observed_at,
            base_reserve,quote_reserve,virtual_quote_reserve,checked_at,metadata,policy_version,admission_reason)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(pool) DO UPDATE SET
            latest_slot=excluded.latest_slot,latest_observed_at=excluded.latest_observed_at,
            base_reserve=excluded.base_reserve,quote_reserve=excluded.quote_reserve,
            virtual_quote_reserve=excluded.virtual_quote_reserve,checked_at=excluded.checked_at,
            metadata=pool_tracking.metadata||excluded.metadata,policy_version=excluded.policy_version''',
            (state['pool'],state['mint'],state['slot'],decided_at,state.get('base_reserve'),state.get('quote_reserve'),
             state.get('virtual_quote_reserve'),decided_at,Jsonb(metadata),version,reasons.get(state['pool'],'not_selected')))
    await conn.execute('''UPDATE pool_tracking SET removed_at=%s,admission_reason='not_selected'
        WHERE admitted_at IS NOT NULL AND removed_at IS NULL AND NOT(pool=ANY(%s))''',(decided_at,selected))
    for pool in selected:
        await conn.execute('''UPDATE pool_tracking SET admitted_at=CASE WHEN admitted_at IS NULL OR removed_at IS NOT NULL THEN %s ELSE admitted_at END,
            removed_at=NULL,policy_version=%s,admission_reason='selected' WHERE pool=%s''',(decided_at,version,pool))
        if v2:
            await conn.execute('UPDATE pool_tracking SET follow_until=%s WHERE pool=%s',
                (datetime.fromisoformat(decided_at)+timedelta(minutes=policy['followup_minutes']),pool))
    await conn.execute('''INSERT INTO snapshot_round(id,decided_at,due_at,policy_version,selected_pools,candidate_count,refreshed_count)
        VALUES(%s,%s,%s,%s,%s,%s,%s)''',(manifest['id'],decided_at,due,version,selected,len(payload['candidates']),len(states)))
    slot=max((state['slot'] or 0 for state in states),default=0)
    slot=max(slot,(payload.get('program_state') or {}).get('context',{}).get('slot',0))
    marks=quote_marks(payload['marks_body'],slot,policy['quote_mark_max_slot_lag'])
    graduated={m['pool']:m['graduated_at'] for m in payload['markets']}
    normalized=[]
    for state in states:
        point=({k:state.get(k) for k in ('pool','mint','quote_mint','slot','available_at','valid','error',
            'base_reserve','quote_reserve','virtual_quote_reserve','effective_quote_reserve','base_decimals','spot_quote')} |
            {'due_at':payload['due_at'],'selected':state['pool'] in selected,'raw_artifact':manifest['id'],
             'raw_sha256':manifest['sha256'],'decoder_version':decoder.version,'metadata_json':json.dumps(state['metadata'],sort_keys=True)})
        if v2:point.update(quantitative_fields(state,marks,graduated[state['pool']]))
        normalized.append(point)
    admissions=admission_rows(payload,selected,reasons,manifest['id'])
    await parquet(conn,root,manifest,'pool_snapshots',normalized,decoder.version)
    await parquet(conn,root,manifest,'capture_admission',admissions,version)
    await parquet(conn,root,manifest,'quote_marks',[{'available_at':decided_at,'raw_artifact':manifest['id'],
        'marks_json':json.dumps(marks,sort_keys=True)}],decoder.version)


async def snapshot_loop(settings,pool):
    decoder=Decoder(settings.config_file.parent)
    segments=Segments(settings.data_dir,source='helius_snapshot')
    rpc=ReadOnlyRPC(settings,pool,category='market')
    interval=settings.policy['capture']['pool_snapshot_seconds']
    last_attempt=None
    try:
        for manifest in await asyncio.to_thread(segments.recover):
            await register(pool,settings.data_dir,manifest,decoder)
        async with httpx.AsyncClient(timeout=10) as client:
            while True:
                now=datetime.now(timezone.utc)
                due=datetime.fromtimestamp(int(now.timestamp())//interval*interval,timezone.utc)
                async with pool.connection() as conn:
                    exists=await (await conn.execute('SELECT 1 FROM snapshot_round WHERE due_at=%s',(due,))).fetchone()
                if exists or due==last_attempt:
                    await asyncio.sleep(max(1,(due+timedelta(seconds=interval)-datetime.now(timezone.utc)).total_seconds()))
                    continue
                if shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']:
                    await status(pool,'snapshot_collector','paused','Low disk; no new snapshot requests or writes.')
                    await asyncio.sleep(30);continue
                evidence_pending=False
                try:
                    last_attempt=due
                    async with asyncio.timeout(settings.policy['capture']['maximum_round_seconds']):
                        payload=await fetch_round(settings,pool,rpc,client,due,decoder)
                    evidence_pending=True
                    await asyncio.to_thread(segments.append,payload,datetime.now(timezone.utc))
                    manifest=await asyncio.to_thread(segments.seal)
                    await register(pool,settings.data_dir,manifest,decoder)
                    selected,_=choose_admissions(payload['candidates'],payload['decided_at'],payload['policy'])
                    activity=activity_rows(payload['activity_batches'])
                    protected=sum(bool(c['protected']) for c in payload['candidates'])
                    active_candidates=[c for c in payload['candidates'] if c['pool'] in selected]
                    clock=datetime.fromisoformat(payload['decided_at'])
                    ages=[(clock-datetime.fromisoformat(c['activity']['available_at'])).total_seconds()
                        if c['activity'].get('available_at') else None for c in active_candidates]
                    overdue=sum(age is None or age>payload['policy']['activity_refresh_seconds']+60 for age in ages)
                    covered=sum(c['activity'].get('state')=='observed' and age is not None
                        and 0<=age<=payload['policy']['activity_max_age_seconds']
                        for c,age in zip(active_candidates,ages,strict=True))
                    volume_covered=sum(c['activity'].get('state')=='observed' and age is not None
                        and 0<=age<=payload['policy']['activity_max_age_seconds']
                        and c['activity'].get('volume_m5_usd') is not None
                        and c['activity'].get('volume_h1_usd') is not None
                        for c,age in zip(active_candidates,ages,strict=True))
                    await resolve(pool,'snapshot_capture')
                    await resolve(pool,'snapshot_allowance')
                    await status(pool,'snapshot_collector','observing',
                        f"{len(selected)} research pools; {len(payload['markets'])-len(selected)} outcome follow-ups; {len(payload['scout_markets'])} scouted; {sum(r['state']=='observed' for r in activity)} activity observations this round. Trading disabled.",
                        {'selected':len(selected),'refreshed':len(payload['markets']),'due_at':payload['due_at'],
                         'policy_version':policy_hash(payload['policy']),'interval_seconds':interval,
                         'rpc_calls':payload['rpc_calls'],'protected':protected,**payload['quality'],
                         'active_activity_covered':covered,'active_activity_unknown':len(selected)-covered,
                         'active_volume_covered':volume_covered,'active_volume_unknown':len(selected)-volume_covered,
                         'active_activity_overdue':overdue,
                         'oldest_active_activity_seconds':max((a for a in ages if a is not None),default=None)})
                    if overdue:
                        await issue(pool,'activity_backlog','Research activity refreshes are overdue',
                            'Inspect provider health and the recorded activity backlog. Missing or stale metrics cannot support a volume signal; native collection continues.')
                    else:await resolve(pool,'activity_backlog')
                    if payload['quality']['scout_backlog']:
                        await issue(pool,'scout_backlog','Some liquidity scouts are overdue',
                            'Outcome observations have priority. Inspect backlog and request headroom before expanding collection capacity.')
                    else:await resolve(pool,'scout_backlog')
                    if payload['quality']['full_admission_backlog']:
                        await issue(pool,'capture_capacity','Some liquid candidates await detailed capture',
                            'Review the recorded full-admission backlog and outcome reserve. Uncaptured history must not be assumed available in tests.')
                    else:await resolve(pool,'capture_capacity')
                    if activity and not any(r['state']=='observed' for r in activity):
                        await issue(pool,'activity_unavailable','Rolling activity metrics are unavailable',
                            'On-chain snapshots continue. Missing vendor volume stays unknown and cannot exclude a coin or support a volume signal.')
                    elif activity:await resolve(pool,'activity_unavailable')
                except RPCBudgetExceeded:
                    await issue(pool,'snapshot_allowance','Snapshot RPC allowance reached',
                        'Collection waits for UTC allowance reset. Inspect measured calls before changing caps or purchasing a plan.')
                    await status(pool,'snapshot_collector','paused','RPC allowance reached; missing rounds remain gaps.')
                    await asyncio.sleep(60)
                except (DatabaseError,PoolTimeout,asyncio.CancelledError):raise
                except Exception as exc:
                    if evidence_pending:
                        raise RuntimeError('Snapshot publication failed; recover retained evidence before another round') from None
                    logger.warning('snapshot_retry type=%s',type(exc).__name__)
                    await issue(pool,'snapshot_capture','A snapshot round could not complete',
                        'Inspect raw evidence/provider health. Error type: '+type(exc).__name__+'. Missed rounds are not interpolated.')
                    await status(pool,'snapshot_collector','degraded','Snapshot round failed; no partial round published.')
                    await asyncio.sleep(15)
    finally:
        manifest=await asyncio.to_thread(segments.seal)
        if manifest:await register(pool,settings.data_dir,manifest,decoder)
        await rpc.close()
