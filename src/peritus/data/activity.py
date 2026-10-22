"""Bounded public rolling metrics, matched to the exact authenticated pool."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import asyncio
import json
import time

import httpx

WINDOWS=('m5','h1','h6','h24')

def mapping(value):return value if isinstance(value,dict) else {}


def number(value, signed=False):
    if value is None or isinstance(value,bool):return None
    try:
        value=Decimal(str(value))
        return str(value) if value.is_finite() and (signed or value>=0) else None
    except (InvalidOperation,ValueError,TypeError):return None


def parse_activity(markets, body, available_at):
    """Missing fields stay null; other pools for the same mint never substitute."""
    try:
        pairs=json.loads(body,parse_float=str) if body is not None else []
        if not isinstance(pairs,list):raise ValueError()
    except (ValueError,TypeError):pairs=[]
    result=[]
    for market in markets:
        matches=[p for p in pairs if isinstance(p,dict) and p.get('chainId')=='solana'
            and p.get('pairAddress')==market['pool']
            and mapping(p.get('baseToken')).get('address')==market['mint']
            and mapping(p.get('quoteToken')).get('address')==market['quote_mint']]
        row={key:market[key] for key in ('pool','mint','quote_mint')}
        row.update(available_at=available_at,source='dexscreener',state='unavailable')
        for w in WINDOWS:
            for key in ('volume_'+w+'_usd','buys_'+w,'sells_'+w,'price_change_'+w+'_pct'):row[key]=None
        for key in ('price_usd','price_native','liquidity_usd','fdv_usd','market_cap_usd','pair_created_at_ms'):row[key]=None
        if len(matches)==1:
            p=matches[0];volume=mapping(p.get('volume'));txns=mapping(p.get('txns'))
            change=mapping(p.get('priceChange'))
            for w in WINDOWS:
                row['volume_'+w+'_usd']=number(volume.get(w))
                counts=mapping(txns.get(w))
                for side in ('buys','sells'):
                    value=counts.get(side)
                    row[side+'_'+w]=value if isinstance(value,int) and not isinstance(value,bool) and value>=0 else None
                row['price_change_'+w+'_pct']=number(change.get(w),signed=True)
            row.update(state='observed',price_usd=number(p.get('priceUsd')),
                price_native=number(p.get('priceNative')),liquidity_usd=number(mapping(p.get('liquidity')).get('usd')),
                fdv_usd=number(p.get('fdv')),market_cap_usd=number(p.get('marketCap')),
                pair_created_at_ms=p.get('pairCreatedAt') if isinstance(p.get('pairCreatedAt'),int) else None)
        result.append(row)
    return result


def low_activity(activity, policy):
    return (activity.get('state')=='observed' and activity.get('volume_h1_usd') is not None
        and activity.get('volume_m5_usd') is not None
        and Decimal(activity['volume_h1_usd'])<Decimal(policy['minimum_volume_h1_usd'])
        and Decimal(activity['volume_m5_usd'])<Decimal(policy['minimum_volume_m5_usd']))


def quiet_since(previous, activity, policy):
    if not low_activity(activity,policy):return None
    now=datetime.fromisoformat(activity['available_at'])
    old=previous.get('activity') or {}
    prior=previous.get('quiet_since')
    if prior and old.get('available_at') and low_activity(old,policy):
        elapsed=(now-datetime.fromisoformat(old['available_at'])).total_seconds()
        if 0<=elapsed<=policy['activity_max_age_seconds']:
            return prior.isoformat() if isinstance(prior,datetime) else prior
    return now.isoformat()


def activity_excluded(candidate, when, policy):
    activity=candidate.get('activity') or {};since=candidate.get('quiet_since')
    if not since or not activity.get('available_at') or not low_activity(activity,policy):return False
    now=datetime.fromisoformat(when)
    # Live projections use PostgreSQL timestamptz; archived admission evidence
    # uses ISO strings. Both represent the same recorded quiet-period clock.
    since=since if isinstance(since,datetime) else datetime.fromisoformat(since)
    age=now-datetime.fromisoformat(candidate['graduated_at'])
    return (age>=timedelta(minutes=policy['activity_minimum_age_minutes'])
        and timedelta(0)<=now-datetime.fromisoformat(activity['available_at'])<=timedelta(seconds=policy['activity_max_age_seconds'])
        and now-since>=timedelta(minutes=policy['activity_quiet_minutes']))


async def fetch_activity(client,markets,deadline=None):
    batches=[]
    for offset in range(0,len(markets),30):
        group=[{k:m[k] for k in ('pool','mint','quote_mint')} for m in markets[offset:offset+30]]
        body=None;code=None
        budget=min(2,deadline-time.monotonic()) if deadline is not None else 2
        if budget<0.1:break
        try:
            async with asyncio.timeout(budget):
                async with client.stream('GET','https://api.dexscreener.com/tokens/v1/solana/'+','.join(m['mint'] for m in group),timeout=budget) as response:
                    code=response.status_code;data=bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data)>2097152:raise ValueError('Oversized metrics response')
                    if code==200:body=data.decode('utf-8')
        except (httpx.HTTPError,ValueError,UnicodeError,TimeoutError):pass
        batches.append({'markets':group,'status':code,'body':body,
            'received_at':datetime.now(timezone.utc).isoformat()})
    return batches


def activity_rows(batches):
    return [row for batch in batches for row in parse_activity(batch['markets'],batch['body'],batch['received_at'])]


def same_activity(actual,expected):
    # Parquet materializes absent optional fields as null in mixed-coverage
    # batches. Older all-unavailable artifacts can omit those null columns.
    return len(actual)==len(expected) and all(not (set(a)-set(e))
        and all(a.get(k)==v for k,v in e.items()) for a,e in zip(actual,expected,strict=True))
