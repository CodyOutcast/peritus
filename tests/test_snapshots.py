import copy
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path

import polars as pl
import pytest

from peritus.data.segments import Segments,register
from peritus.data.snapshots import decode_batches,choose_admissions,policy_record,quote_marks
from peritus.data.solana import Decoder
from peritus.db import make_pool


@pytest.fixture
def evidence():return json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())


def test_real_snapshot_reserves_decimals_and_reference_mark_freshness(settings,evidence):
    states=decode_batches(evidence['markets'],evidence['batches'],Decoder(Path('config')),'2026-10-20T12:00:00+00:00')
    assert all(s['valid'] for s in states)
    for s in states:
        expected=Decimal(s['effective_quote_reserve'])/Decimal(s['base_reserve'])*Decimal(10)**(s['base_decimals']-9)
        assert abs(Decimal(s['spot_quote'])-expected)<Decimal('1e-25')
        assert s['metadata']['mint_controls']['token_program']
    slot=max(s['slot'] for s in states)
    assert quote_marks(evidence['marks_body'],slot,300)['state']=='valid'
    assert quote_marks(evidence['marks_body'],slot+10000,300)['state']=='stale_or_invalid'
    damaged=copy.deepcopy(evidence['batches'])
    damaged[0]['response']['value'][1]['owner']='11111111111111111111111111111111'
    states=decode_batches(evidence['markets'],damaged,Decoder(Path('config')),'2026-10-20T12:00:00+00:00')
    assert not states[0]['valid'] and states[0]['error']=='DecodeError'
    damaged[0]['response']['value'][1]=None
    states=decode_batches(evidence['markets'],damaged,Decoder(Path('config')),'2026-10-20T12:00:00+00:00')
    assert not states[0]['valid'] and states[1]['valid']


def test_admission_blocks_stale_future_empty_and_preserves_nonselected_reasons(settings):
    policy=policy_record(settings)|{'capacity':1,'name':'sol-physical-quote-depth-v1'}
    now=datetime(2026,10,20,12,tzinfo=timezone.utc)
    base={'valid':True,'quote_mint':policy['quote'],'available_at':now.isoformat(),
          'graduated_at':(now-timedelta(hours=1)).isoformat(),'base_reserve':'100','quote_reserve':'50'}
    candidates=[base|{'pool':'p1','mint':'b'},base|{'pool':'p2','mint':'a'},
                base|{'pool':'stale','mint':'c','available_at':(now-timedelta(minutes=3)).isoformat()},
                base|{'pool':'future','mint':'d','available_at':(now+timedelta(seconds=1)).isoformat()},
                base|{'pool':'empty','mint':'e','quote_reserve':'0'}]
    selected,reasons=choose_admissions(candidates,now.isoformat(),policy)
    assert selected==['p2'] and reasons['p1']=='capacity'
    assert reasons['stale']==reasons['future']=='stale_or_future_state'
    assert reasons['empty']=='empty_reserves'


def test_signed_virtual_quote_reserves_are_used_for_price_without_inflating_physical_depth(evidence):
    decoder=Decoder(Path('config'))
    original=decode_batches(evidence['markets'],evidence['batches'],decoder,'2026-10-20T12:00:00+00:00')[0]
    batches=copy.deepcopy(evidence['batches'])
    account=batches[0]['response']['value'][0]
    data=bytearray(base64.b64decode(account['data'][0]))
    fields=next(t['type']['fields'] for t in decoder.amm['types'] if t['name']=='Pool')
    offset=8
    sizes={'u8':1,'u16':2,'u64':8,'i128':16,'bool':1,'pubkey':32}
    for field in fields:
        if field['name']=='virtual_quote_reserves':break
        offset+=sizes[field['type']]
    virtual=-int(original['quote_reserve'])//2
    data[offset:offset+16]=virtual.to_bytes(16,'little',signed=True)
    account['data'][0]=base64.b64encode(data).decode()
    changed=decode_batches(evidence['markets'],batches,decoder,'2026-10-20T12:00:00+00:00')[0]
    assert changed['valid'] and int(changed['virtual_quote_reserve'])==virtual
    assert changed['quote_reserve']==original['quote_reserve']
    assert int(changed['effective_quote_reserve'])==int(original['quote_reserve'])+virtual
    assert Decimal(changed['spot_quote'])<Decimal(original['spot_quote'])


@pytest.mark.asyncio
async def test_snapshot_crash_replay_admission_and_missing_round_are_durable(settings,evidence):
    decoder=Decoder(Path('config'))
    policy=policy_record(settings)|{'name':'sol-physical-quote-depth-v1'}
    now=datetime(2026,10,20,12,tzinfo=timezone.utc)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for m in evidence['markets']:
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,migration_signature,
                    verification_state,verified_graduation_at,verified_slot,pool,quote_mint)
                    VALUES(%s,'fixture',%s,%s,'public_fixture','verified',%s,1,%s,%s)''',
                    (m['mint'],now,now,m['graduated_at'],m['pool'],m['quote_mint']))
        for offset in (0,120):
            time=now+timedelta(seconds=offset)
            states=decode_batches(evidence['markets'],evidence['batches'],decoder,time.isoformat())
            candidates=[{k:s.get(k) for k in ('pool','mint','quote_mint','valid','error','available_at','base_reserve','quote_reserve')}|
                        {'graduated_at':m['graduated_at']} for s,m in zip(states,evidence['markets'],strict=True)]
            payload={'due_at':time.isoformat(),'decided_at':time.isoformat(),'policy':policy,
                     'markets':evidence['markets'],'batches':evidence['batches'],
                     'marks_body':evidence['marks_body'],'candidates':candidates}
            segment=Segments(settings.data_dir,source='helius_snapshot')
            segment.append(payload,time)
            segment.handle.close() # crash before closing evidence/committing projection
            manifests=Segments(settings.data_dir,source='helius_snapshot').recover()
            assert len(manifests)==1
            await register(pool,settings.data_dir,manifests[0],decoder)
            await register(pool,settings.data_dir,manifests[0],decoder)
        async with pool.connection() as conn:
            rounds=await (await conn.execute('SELECT count(*) AS n FROM snapshot_round')).fetchone()
            gaps=await (await conn.execute("SELECT * FROM coverage_gap WHERE source='snapshots'")).fetchall()
            active=await (await conn.execute('SELECT * FROM pool_tracking WHERE admitted_at IS NOT NULL AND removed_at IS NULL')).fetchall()
        assert rounds['n']==2 and len(active)==3
        assert len(gaps)==1 and gaps[0]['recovered_at'] is None
        assert gaps[0]['started_at']==now+timedelta(seconds=60)
        assert gaps[0]['ended_at']==now+timedelta(seconds=120)
    files=list((settings.data_dir/'normalized/pool_snapshots').glob('*.parquet'))
    assert len(files)==2
    rows=pl.read_parquet(files[0]).to_dicts()
    assert len(rows)==3 and all(r['available_at']>=r['due_at'] for r in rows)
    assert all(r['raw_artifact'] and r['raw_sha256'] and r['selected'] for r in rows)
