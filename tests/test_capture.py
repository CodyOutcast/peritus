import base64
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path

import httpx
import polars as pl
from pydantic import SecretStr
import pytest

from peritus.data.activity import parse_activity,quiet_since,activity_excluded,same_activity
from peritus.data.capture import fetch_round,RoundRPC,activity_targets
from peritus.data.rpc import ReadOnlyRPC,RPCBudgetExceeded
from peritus.data.segments import Segments,register
from peritus.data.snapshots import choose_admissions,policy_record
from peritus.data.solana import Decoder,SOL,GLOBAL_CONFIG,FEE_CONFIG
from peritus.db import make_pool
from peritus.research.dataset import catalog,extract_round

NOW=datetime(2026,10,20,12,tzinfo=timezone.utc)


def candidate(pool='p',depth=10,**extra):
    return {'pool':pool,'mint':pool,'quote_mint':SOL,'graduated_at':(NOW-timedelta(hours=3)).isoformat(),
        'valid':True,'available_at':NOW.isoformat(),'full_fresh':True,'base_reserve':'100000',
        'quote_reserve':str(int(depth*1e9)),'controls_supported':True,'activity':{},**extra}


def test_depth_hysteresis_outcome_capacity_age_and_unsupported_controls(settings):
    p=policy_record(settings)|{'capacity':3,'maximum_full_pools':3}
    rows=[candidate('a',depth=4,was_selected=True,protected=True),candidate('b',depth=4),
        candidate('c',depth=100,protected=True,graduated_at=(NOW-timedelta(days=8)).isoformat()),
        candidate('d',depth=20,controls_supported=False),candidate('e',depth=7),candidate('f',depth=6)]
    selected,reasons=choose_admissions(rows,NOW.isoformat(),p)
    assert selected==['e','a']
    assert reasons['b']=='below_capture_depth' and reasons['c']=='outside_capture_age'
    assert reasons['d']=='unsupported_token_controls' and reasons['f']=='outcome_capacity'
    fresh=candidate('new',depth=30,full_fresh=False)
    assert choose_admissions([fresh],NOW.isoformat(),p)[0]==[]


def test_large_scout_set_cannot_starve_research_activity_refresh(settings):
    p=policy_record(settings)
    core=[candidate('core-'+str(i),admitted_at=NOW-timedelta(hours=1),removed_at=None,
        activity_checked_at=NOW-timedelta(minutes=6)) for i in range(70)]
    scouts=[candidate('scout-'+str(i),admitted_at=None,removed_at=None,
        scout_quote_reserve=str(10*10**9),activity_checked_at=None) for i in range(500)]
    ordered=activity_targets(scouts+core,core,NOW,p)
    assert all(r in core for r in ordered[:p['activity_batch']])
    for r in ordered[:60]:r['activity_checked_at']=NOW
    following=activity_targets(scouts+core,core,NOW+timedelta(minutes=1),p)
    assert len([r for r in following[:10] if r in core])==10
    assert following[10] in scouts


def test_vendor_pool_matching_missing_fields_and_quiet_dwell(settings):
    p=policy_record(settings);market={'pool':'pool','mint':'mint','quote_mint':SOL}
    pair={'chainId':'solana','pairAddress':'pool','baseToken':{'address':'mint'},
        'quoteToken':{'address':SOL},'volume':{'h1':100,'m5':10},'txns':{'m5':{'buys':1,'sells':2}}}
    metrics=parse_activity([market],json.dumps([pair]),NOW.isoformat())[0]
    assert metrics['volume_h1_usd']=='100' and metrics['buys_m5']==1
    assert metrics['volume_h6_usd'] is None and metrics['sells_h1'] is None
    previous={'activity':metrics,'quiet_since':(NOW-timedelta(minutes=35)).isoformat()}
    newer=metrics|{'available_at':(NOW+timedelta(minutes=5)).isoformat()}
    assert quiet_since(previous,newer,p)==previous['quiet_since']
    assert activity_excluded(candidate(activity=newer,quiet_since=previous['quiet_since']),
        (NOW+timedelta(minutes=5)).isoformat(),p)
    assert not activity_excluded(candidate(activity=newer,quiet_since=previous['quiet_since'],
        graduated_at=(NOW-timedelta(minutes=30)).isoformat()),(NOW+timedelta(minutes=5)).isoformat(),p)
    assert not activity_excluded(candidate(activity=newer,quiet_since=previous['quiet_since']),
        (NOW+timedelta(minutes=30)).isoformat(),p)
    missing=parse_activity([market],json.dumps([pair|{'pairAddress':'different'}]),NOW.isoformat())[0]
    assert missing['state']=='unavailable' and quiet_since(previous,missing,p) is None
    malformed=parse_activity([market],json.dumps([pair|{'baseToken':[]}]),NOW.isoformat())[0]
    assert malformed['state']=='unavailable'
    # An observed pair without volume is unknown, not a zero-activity token.
    partial=parse_activity([market],json.dumps([pair|{'volume':{}}]),NOW.isoformat())[0]
    assert quiet_since(previous,partial,p) is None
    assert quiet_since(previous,newer|{'available_at':(NOW+timedelta(hours=1)).isoformat()},p)==(NOW+timedelta(hours=1)).isoformat()


@pytest.mark.asyncio
async def test_database_quiet_clock_matches_archived_clock_at_dwell_and_freshness_boundaries(settings):
    p=policy_record(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            since=(await (await conn.execute('SELECT %s::timestamptz AS since',
                (NOW-timedelta(minutes=30),))).fetchone())['since']
    assert isinstance(since,datetime)
    metrics={'state':'observed','available_at':NOW.isoformat(),'volume_h1_usd':'100','volume_m5_usd':'10'}
    for when,expected in ((NOW-timedelta(seconds=1),False),(NOW,True),
        (NOW+timedelta(seconds=p['activity_max_age_seconds']),True),
        (NOW+timedelta(seconds=p['activity_max_age_seconds']+1),False)):
        for clock in (since,since.isoformat()):
            assert activity_excluded(candidate(activity=metrics,quiet_since=clock),when.isoformat(),p) is expected


def test_mixed_vendor_coverage_survives_parquet_and_absence_is_not_zero(tmp_path):
    known={'pool':'p','mint':'m','quote_mint':SOL};unknown=known|{'pool':'other','mint':'other'}
    pair={'chainId':'solana','pairAddress':'p','baseToken':{'address':'m'},'quoteToken':{'address':SOL},'volume':{'h1':123}}
    rows=parse_activity([known,unknown],json.dumps([pair]),NOW.isoformat())
    path=tmp_path/'activity.parquet';pl.DataFrame(rows).write_parquet(path)
    result=pl.read_parquet(path).to_dicts()
    assert same_activity(result,rows) and result[1]['volume_h1_usd'] is None
    legacy=[{k:v for k,v in row.items() if v is not None} for row in result]
    assert same_activity(legacy,rows)
    result[1]['volume_h1_usd']='0'
    assert not same_activity(result,rows)


@pytest.mark.asyncio
async def test_round_capture_keeps_old_exit_tail_scouts_dust_and_archives_activity(settings):
    fixture=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    decoder=Decoder(Path('config'));now=datetime.now(timezone.utc)
    accounts={k:a for b in fixture['batches'] for k,a in zip(b['keys'],b['response']['value'],strict=True)}
    slot=max(b['response']['context']['slot'] for b in fixture['batches'])
    calls=[]
    class RPC:
        async def call(self,method,params):
            calls.append((method,params));keys=params[0]
            return {'context':{'slot':slot},'value':[accounts.get(k) for k in keys]}
    market=fixture['markets'][2]
    body=[{'chainId':'solana','pairAddress':market['pool'],'baseToken':{'address':market['mint']},
        'quoteToken':{'address':SOL},'volume':{'m5':500,'h1':5000},'txns':{'m5':{'buys':20,'sells':10}}}]
    def respond(request):
        if request.url.host=='api.jup.ag':return httpx.Response(200,text=fixture['marks_body'])
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for i,m in enumerate(fixture['markets']):
                age=timedelta(days=7,minutes=1) if i==0 else timedelta(hours=1)
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                    verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'fixture',%s,%s,'verified',%s,1,%s,%s)''',
                    (m['mint'],now,now,now-age,m['pool'],SOL))
                if i==0:
                    await conn.execute('''INSERT INTO pool_tracking(pool,mint,admitted_at,removed_at,follow_until,
                        metadata,policy_version,admission_reason) VALUES(%s,%s,%s,%s,%s,'{}','legacy','tail')''',
                        (m['pool'],m['mint'],now-timedelta(hours=2),now-timedelta(minutes=2),now+timedelta(minutes=88)))
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            payload=await fetch_round(settings,pool,RPC(),client,now.replace(second=0,microsecond=0),decoder)
        assert len(calls)==payload['rpc_calls']<=settings.policy['capture']['maximum_snapshot_rpc_calls']
        assert {m['pool'] for m in payload['markets']}=={fixture['markets'][0]['pool'],market['pool']}
        selected,_=choose_admissions(payload['candidates'],payload['decided_at'],payload['policy'])
        assert selected==[market['pool']]
        segment=Segments(settings.data_dir,source='helius_snapshot');segment.append(payload,datetime.now(timezone.utc))
        manifest=segment.seal();await register(pool,settings.data_dir,manifest,decoder)
        await register(pool,settings.data_dir,manifest,decoder)
        async with pool.connection() as conn:
            rows=await (await conn.execute('SELECT * FROM pool_tracking ORDER BY pool')).fetchall()
        detail=next(r for r in rows if r['pool']==market['pool'])
        assert detail['activity']['volume_h1_usd']=='5000'
        assert detail['follow_until']==datetime.fromisoformat(payload['decided_at'])+timedelta(minutes=90)
        dust=next(r for r in rows if r['pool']==fixture['markets'][1]['pool'])
        assert dust['admitted_at'] is None and dust['scouted_at'] is not None
        records,_=await catalog(pool,1,now+timedelta(minutes=4))
        row,proofs,_=extract_round(settings.data_dir,records[0],decoder)
        assert row['selected_pools']==[market['pool']]
        assert any(r['kind']=='pool_activity' for r in proofs)
        point=next(r for r in row['observations'] if r['pool']==market['pool'])
        assert point['mint_supply'] and point['physical_quote_depth_usdc']
        assert point['activity']['buys_m5']==20
        # A liquid pool probed but not admitted must yield to other candidates,
        # rather than consume the full-state candidate budget every minute.
        async with pool.connection() as conn:
            await conn.execute('UPDATE pool_tracking SET admitted_at=NULL,removed_at=NULL,follow_until=NULL WHERE pool=%s',(market['pool'],))
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            next_payload=await fetch_round(settings,pool,RPC(),client,now.replace(second=0,microsecond=0),decoder)
        assert market['pool'] not in {m['pool'] for m in next_payload['markets']}
        # A removed liquid pool with a live timestamptz quiet clock must not
        # abort every native round until its optional metrics become stale.
        from psycopg.types.json import Jsonb
        async with pool.connection() as conn:
            await conn.execute('UPDATE market SET verified_graduation_at=%s WHERE pool=%s',
                (now-timedelta(hours=3),market['pool']))
            await conn.execute('''UPDATE pool_tracking SET checked_at=NULL,scouted_at=%s,
                quiet_since=%s,activity=%s WHERE pool=%s''',
                (now,now-timedelta(minutes=35),Jsonb({'state':'observed','available_at':now.isoformat(),
                 'volume_h1_usd':'100','volume_m5_usd':'10'}),market['pool']))
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            quiet_payload=await fetch_round(settings,pool,RPC(),client,now.replace(second=0,microsecond=0),decoder)
        assert fixture['markets'][0]['pool'] in {m['pool'] for m in quiet_payload['markets']}
        assert market['pool'] not in {m['pool'] for m in quiet_payload['markets']}
        # Mutating a normalized financial quantity is caught even with an updated file checksum.
        source=next(s for s in records[0]['derived'] if s['kind']=='pool_snapshots')
        path=settings.data_dir/source['relative_path'];frame=pl.read_parquet(path)
        frame.with_columns(pl.lit('1').alias('fdv_reference_usdc')).write_parquet(path)
        from peritus.research.files import checksum
        source.update(sha256=checksum(path),byte_size=path.stat().st_size)
        with pytest.raises(ValueError,match='Quantitative'):extract_round(settings.data_dir,records[0],decoder)


@pytest.mark.asyncio
async def test_background_budget_cannot_consume_reserved_market_requests(settings):
    policy=copy.deepcopy(settings.policy);policy['capture']['verification_daily_limit']=1
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture')})
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r:httpx.Response(200,json={'result':123}))) as client:
        assert await ReadOnlyRPC(settings,pool,client).call('getSlot',[])==123
        with pytest.raises(RPCBudgetExceeded):await ReadOnlyRPC(settings,pool,client).call('getSlot',[])
        assert await ReadOnlyRPC(settings,pool,client,category='market').call('getSlot',[])==123
        limited=RoundRPC(ReadOnlyRPC(settings,pool,client,category='market'),1)
        assert await limited.call('getSlot',[])==123
        with pytest.raises(ValueError,match='budget'):await limited.call('getSlot',[])
