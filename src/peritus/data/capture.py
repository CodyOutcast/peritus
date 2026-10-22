"""One bounded capture round: protect outcomes, scout broadly, admit on fresh state."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import math
import time

from peritus.data.activity import activity_excluded,activity_rows,fetch_activity,quiet_since
from peritus.data.solana import AMM,SOL,USDC,GLOBAL_CONFIG,FEE_CONFIG,DecodeError,account_bytes,token_account
from peritus.data.token_extensions import review_pool
from peritus.operations.jupiter_requests import Requests,JupiterDeferred


def iso(value):return value.isoformat() if isinstance(value,datetime) else value


class RoundRPC:
    def __init__(self,rpc,limit):self.rpc,self.limit,self.calls=rpc,limit,0
    async def call(self,method,params):
        if self.calls>=self.limit:raise ValueError('Capture round request budget exceeded')
        self.calls+=1
        return await self.rpc.call(method,params)


def protected(row,now):
    return bool((row.get('admitted_at') and not row.get('removed_at')) or
        (row.get('follow_until') and row['follow_until']>=now))


def activity_targets(cache,held,now,policy):
    age_limit=now-timedelta(days=policy['maximum_age_days'])
    targets=[r for r in cache if datetime.fromisoformat(r['graduated_at'])>=age_limit
        and (r in held or int(r.get('scout_quote_reserve') or 0)>=policy['minimum_quote_sol']*10**9)
        and (not r.get('activity_checked_at') or (now-r['activity_checked_at']).total_seconds()>=policy['activity_refresh_seconds'])]
    # Research must keep its target cadence as the broader scout set grows.
    # Within each priority class, refresh oldest observations first.
    targets.sort(key=lambda r:(not bool(r.get('admitted_at') and not r.get('removed_at')),
        iso(r.get('activity_checked_at')) or '',r['mint']))
    return targets


def scout_rows(markets,batches,discovery,decoder):
    addresses={}
    for batch in discovery:
        for key,account in zip(batch['keys'],batch['response']['value'],strict=True):
            try:
                state=decoder.pool(account_bytes(account,AMM))
                addresses[key]={'base_vault':state['pool_base_token_account'],'quote_vault':state['pool_quote_token_account']}
            except (DecodeError,ValueError,KeyError):pass
    result=[]
    for market in markets:
        metadata=addresses.get(market['pool'],market.get('metadata') or {})
        vault=metadata.get('quote_vault');found=False
        for batch in batches:
            if vault not in batch['keys']:continue
            found=True;account=batch['response']['value'][batch['keys'].index(vault)]
            row={k:market[k] for k in ('pool','mint','quote_mint')}
            row.update(available_at=batch['received_at'],slot=batch['response']['context']['slot'],
                valid=False,quote_reserve=None,error=None,metadata=metadata)
            try:
                quote=token_account(account,market['quote_mint'],market['pool'])
                if quote['frozen']:raise DecodeError('Frozen quote vault')
                row.update(valid=True,quote_reserve=quote['amount'])
            except (DecodeError,ValueError,KeyError,TypeError):row['error']='invalid_quote_vault'
            result.append(row);break
        if not found:
            result.append({**{k:market[k] for k in ('pool','mint','quote_mint')},
                'available_at':market['scout_attempt_at'],'slot':None,'valid':False,
                'quote_reserve':None,'error':'missing_quote_vault','metadata':metadata})
    return result


async def fetch_round(settings,pool,rpc,client,due_at,decoder):
    from peritus.data.snapshots import policy_record,decode_batches
    policy=policy_record(settings);now=datetime.now(timezone.utc)
    optional_deadline=time.monotonic()+settings.policy['capture']['maximum_round_seconds']-2
    rpc=RoundRPC(rpc,policy['maximum_snapshot_rpc_calls'])
    async with pool.connection() as conn:
        cache=await (await conn.execute('''SELECT m.mint,m.pool,m.quote_mint,
            m.verified_graduation_at AS graduated_at,t.metadata,t.admitted_at,t.removed_at,
            t.follow_until,t.checked_at,t.scouted_at,t.scout_quote_reserve,t.scout_error,
            t.activity_checked_at,t.activity,t.quiet_since FROM market m
            LEFT JOIN pool_tracking t ON t.pool=m.pool
            WHERE m.verification_state='verified' AND m.quote_mint=%s
              AND (m.verified_graduation_at>=%s OR t.follow_until>=%s)
            ORDER BY m.mint''',(policy['quote'],now-timedelta(days=policy['maximum_age_days']),now))).fetchall()
    cache=[dict(r) for r in cache]
    for row in cache:
        row['graduated_at']=iso(row['graduated_at'])
    held=[r for r in cache if protected(r,now)]
    if len(held)>policy['maximum_full_pools']:raise ValueError('Protected outcome capacity exceeded')
    age_limit=now-timedelta(days=policy['maximum_age_days'])
    due=[r for r in cache if r not in held and datetime.fromisoformat(r['graduated_at'])>=age_limit
        and (not r.get('scouted_at') or (now-r['scouted_at']).total_seconds()>=policy['untracked_refresh_seconds'])]
    due.sort(key=lambda r:(iso(r.get('scouted_at')) or '',r['graduated_at'],r['mint']))
    missing_held=[r for r in held if not (r.get('metadata') or {}).get('quote_vault')]
    unknown=[r for r in due if not (r.get('metadata') or {}).get('quote_vault')][:policy['snapshot_batch']]
    initial=missing_held+unknown
    # Reserve complete full-state reads and shared config first. Scouting yields
    # under pressure; known outcome observations never lose their reserved slot.
    full_bound=min(policy['maximum_full_pools'],len(held)+policy['snapshot_batch'])
    discovery_calls=math.ceil(len(initial)/100)
    scout_calls=max(0,policy['maximum_snapshot_rpc_calls']-math.ceil(full_bound/25)-1-discovery_calls)
    known=[r for r in due if (r.get('metadata') or {}).get('quote_vault')]
    scouts=(unknown+known)[:min(policy['scout_batch'],scout_calls*100)]
    initial=missing_held+[r for r in unknown if r in scouts]
    discovery=[]
    for offset in range(0,len(initial),100):
        keys=[m['pool'] for m in initial[offset:offset+100]]
        response=await rpc.call('getMultipleAccounts',[keys,{'encoding':'base64','commitment':'confirmed'}])
        discovery.append({'keys':keys,'response':response})
        for market,account in zip(initial[offset:offset+100],response['value'],strict=True):
            try:
                state=decoder.pool(account_bytes(account,AMM))
                market['metadata']={'base_vault':state['pool_base_token_account'],'quote_vault':state['pool_quote_token_account']}
            except (DecodeError,ValueError,KeyError):market['metadata']={}
    scout_batches=[]
    readable=[m for m in scouts if (m.get('metadata') or {}).get('quote_vault')]
    for offset in range(0,len(readable),100):
        keys=[m['metadata']['quote_vault'] for m in readable[offset:offset+100]]
        response=await rpc.call('getMultipleAccounts',[keys,{'encoding':'base64','commitment':'confirmed'}])
        scout_batches.append({'keys':keys,'response':response,'received_at':datetime.now(timezone.utc).isoformat()})
    for row in scouts:row['scout_attempt_at']=datetime.now(timezone.utc).isoformat()
    observations=scout_rows(scouts,scout_batches,discovery,decoder)
    for row in cache:
        current=next((s for s in observations if s['pool']==row['pool']),None)
        if current:
            row.update(scouted_at=datetime.fromisoformat(current['available_at']),
                scout_quote_reserve=current['quote_reserve'],scout_error=current['error'])
    now=datetime.now(timezone.utc)
    additions=[r for r in cache if r not in held and datetime.fromisoformat(r['graduated_at'])>=age_limit
        and (not r.get('checked_at') or (now-r['checked_at']).total_seconds()>=policy['untracked_refresh_seconds'])
        and r.get('scouted_at') and 0<=(now-r['scouted_at']).total_seconds()<=policy['untracked_refresh_seconds']+60
        and not r.get('scout_error') and int(r.get('scout_quote_reserve') or 0)>=policy['minimum_quote_sol']*10**9
        and not activity_excluded(r,now.isoformat(),policy)]
    additions.sort(key=lambda r:(-int(r['scout_quote_reserve']),r['mint']))
    markets=held+additions[:min(policy['snapshot_batch'],policy['maximum_full_pools']-len(held))]
    batches=[]
    groups=[[m['pool'],m['metadata']['base_vault'],m['metadata']['quote_vault'],m['mint']]
        for m in markets if (m.get('metadata') or {}).get('base_vault') and m['metadata'].get('quote_vault')]
    for offset in range(0,len(groups),25):
        keys=[key for group in groups[offset:offset+25] for key in group]
        response=await rpc.call('getMultipleAccounts',[keys,{'encoding':'base64','commitment':'confirmed'}])
        batches.append({'keys':keys,'response':response,'received_at':datetime.now(timezone.utc).isoformat()})
    program_state=await rpc.call('getMultipleAccounts',[[GLOBAL_CONFIG,FEE_CONFIG],{'encoding':'base64','commitment':'confirmed'}])
    try:
        response=await Requests(settings,pool).get('price',client,{'ids':SOL+','+USDC})
        marks_body=response['body'].decode('utf-8')
    except (JupiterDeferred,UnicodeError):marks_body=None
    # Metrics are optional; their bounded requests cannot abort native observations.
    metric_markets=activity_targets(cache,held,now,policy)
    activity=await fetch_activity(client,metric_markets[:policy['activity_batch']],optional_deadline)
    updates={r['pool']:r for r in activity_rows(activity)}
    decided_at=datetime.now(timezone.utc).isoformat()
    states=decode_batches(markets,batches,decoder,decided_at);by_pool={s['pool']:s for s in states}
    accounts={k:a for b in batches for k,a in zip(b['keys'],b['response']['value'],strict=True)}
    candidates=[]
    for row in cache:
        current=by_pool.get(row['pool']);c={k:row[k] for k in ('pool','mint','quote_mint','graduated_at')}
        c.update({k:current.get(k) if current else None for k in ('valid','error','available_at','base_reserve','quote_reserve')})
        controls=False
        if current and current['valid']:
            m=current['metadata'];controls=review_pool(accounts,row['mint'],m['base_vault'],m['quote_vault'])['supported']
        observed=updates.get(row['pool']);metrics=observed or row.get('activity') or {}
        c.update(full_fresh=current is not None,controls_supported=controls,
            protected=row in held,was_selected=bool(row.get('admitted_at') and not row.get('removed_at')),
            follow_until=iso(row.get('follow_until')),scouted_at=iso(row.get('scouted_at')),
            scout_quote_reserve=str(row['scout_quote_reserve']) if row.get('scout_quote_reserve') is not None else None,
            scout_error=row.get('scout_error'),activity=metrics,
            quiet_since=quiet_since(row,observed,policy) if observed else iso(row.get('quiet_since')))
        candidates.append(c)
    slim=lambda m:{k:m[k] for k in ('mint','pool','quote_mint','graduated_at')}
    return {'due_at':due_at.isoformat(),'decided_at':decided_at,'policy':policy,
        'markets':[slim(m) for m in markets],'batches':batches,'discovery':discovery,
        'scout_markets':[slim(m)|{'metadata':m.get('metadata') or {},'scout_attempt_at':m['scout_attempt_at']} for m in scouts],
        'scout_batches':scout_batches,'activity_batches':activity,'program_state':program_state,
        'marks_body':marks_body,'candidates':candidates,
        'rpc_calls':rpc.calls,'quality':{'scout_due':len(due),'scouted':len(scouts),
            'scout_backlog':max(0,len(due)-len(scouts)),
            'full_admission_backlog':max(0,len(additions)-max(0,len(markets)-len(held))),
            'activity_due':len(metric_markets),'activity_attempted':sum(len(b['markets']) for b in activity)}}
