"""Real SQL reservations with fake transport; never contact a provider."""
import asyncio
from contextlib import asynccontextmanager
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys

import httpx
from pydantic import SecretStr
import pytest

from peritus.data import rpc as current_rpc
from peritus.data.verification import fetch_receipt
from peritus.db import make_pool


@pytest.fixture
def rpc_module():
    return current_rpc


@pytest.fixture
def retry_settings(settings):
    policy=copy.deepcopy(settings.policy)
    policy['capture']['rpc_interval_seconds']=0
    return settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-only')})


async def seed(pool,*,attempts=0,mint='11111111111111111111111111111111'):
    row={'mint':mint,'migration_signature':'fixture-signature'}
    async with pool.connection() as conn:
        await conn.execute("""INSERT INTO market(mint,source,first_seen,last_seen,migration_signature,
            verification_attempts) VALUES(%s,'fixture',now(),now(),%s,%s)""",
            (row['mint'],row['migration_signature'],attempts))
    return row


async def originals(pool):
    async with pool.connection() as conn:
        receipt=await (await conn.execute('SELECT verification_attempts,verification_checked_at FROM market')).fetchone()
        quotas=await (await conn.execute('SELECT source,details FROM provider_cursor ORDER BY source')).fetchall()
    return receipt,quotas


@pytest.mark.asyncio
@pytest.mark.parametrize('limit',['rpc_daily_limit','rpc_monthly_limit','verification_daily_limit'])
async def test_local_quota_refusal_preserves_attempt_and_next_eligible_day_recovers(retry_settings,rpc_module,limit):
    policy=copy.deepcopy(retry_settings.policy);policy['capture'][limit]=1
    settings=retry_settings.model_copy(update={'policy':policy})
    now=datetime.now(timezone.utc)
    # SQL-clock substitute is confined to this test; production has no clock override.
    class ClockPool:
        def __init__(self,pool):self.pool=pool;self.at=now
        @asynccontextmanager
        async def connection(self):
            async with self.pool.connection() as conn:
                class Connection:
                    async def execute(inner,sql,params=None):
                        if sql=='SELECT clock_timestamp() AS now':
                            return await conn.execute('SELECT %s::timestamptz AS now',(self.at,))
                        return await conn.execute(sql,params)
                yield Connection()
    async with make_pool(settings.database_dsn) as pool:
        row=await seed(pool)
        clock=ClockPool(pool)
        async with pool.connection() as conn:
            await conn.execute("""INSERT INTO provider_cursor(source,details) VALUES(%s,
                '{"calls":1,"background_calls":1}')""",(now.strftime('helius_rpc_%Y-%m-%d'),))
        before=await originals(pool);calls=[]
        def respond(request):
            calls.append(request);return httpx.Response(200,json={'result':None})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with pytest.raises(rpc_module.RPCBudgetExceeded):
                await fetch_receipt(rpc_module.ReadOnlyRPC(settings,clock,client),row)
            assert await originals(pool)==before and not calls
            # Monthly exhaustion waits until next month; no deletion/reset/rollover.
            clock.at=(now.replace(day=28)+timedelta(days=4)).replace(day=1) if limit=='rpc_monthly_limit' else now+timedelta(days=1)
            assert await fetch_receipt(rpc_module.ReadOnlyRPC(settings,clock,client),row) is None
        receipt,quotas=await originals(pool)
        assert receipt['verification_attempts']==1 and len(calls)==1
        assert len(quotas)==2 and all(q['details']['calls']==1 for q in quotas)


@pytest.mark.asyncio
async def test_concurrent_workers_commit_attempt_and_quota_before_transport(retry_settings,rpc_module):
    async with make_pool(retry_settings.database_dsn) as one,make_pool(retry_settings.database_dsn) as two:
        row=await seed(one);calls=[]
        async def respond(request):
            receipt,quotas=await originals(two)
            assert receipt['verification_attempts']==1 and quotas[0]['details']=={'calls':1,'background_calls':1}
            calls.append(request);return httpx.Response(200,json={'result':None})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            results=await asyncio.gather(*(fetch_receipt(rpc_module.ReadOnlyRPC(retry_settings,pool,client),row)
                for pool in (one,two)),return_exceptions=True)
        assert results.count(None)==1
        assert sum(isinstance(r,rpc_module.RPCReservationDeclined) for r in results)==1
        assert len(calls)==1
        receipt,quotas=await originals(one)
        assert receipt['verification_attempts']==1 and quotas[0]['details']['calls']==1


@pytest.mark.asyncio
async def test_competing_receipts_share_last_allowance_without_spending_losers_attempt(retry_settings,rpc_module):
    policy=copy.deepcopy(retry_settings.policy);policy['capture']['verification_daily_limit']=1
    settings=retry_settings.model_copy(update={'policy':policy})
    async with make_pool(settings.database_dsn) as one,make_pool(settings.database_dsn) as two:
        rows=[await seed(one),await seed(one,mint='22222222222222222222222222222222')]
        calls=[]
        def respond(request):
            calls.append(request);return httpx.Response(200,json={'result':None})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            results=await asyncio.gather(*(fetch_receipt(rpc_module.ReadOnlyRPC(settings,pool,client),row)
                for pool,row in zip((one,two),rows)),return_exceptions=True)
        assert results.count(None)==1 and sum(isinstance(r,rpc_module.RPCBudgetExceeded) for r in results)==1
        async with one.connection() as conn:
            attempts=await (await conn.execute('SELECT verification_attempts FROM market ORDER BY verification_attempts')).fetchall()
            quotas=await (await conn.execute('SELECT details FROM provider_cursor')).fetchone()
        assert [r['verification_attempts'] for r in attempts]==[0,1]
        assert quotas['details']=={'calls':1,'background_calls':1} and len(calls)==1


@pytest.mark.asyncio
async def test_missing_key_is_local_refusal_without_attempt_or_quota(retry_settings,rpc_module):
    settings=retry_settings.model_copy(update={'helius_api_key':SecretStr('')})
    async with make_pool(settings.database_dsn) as pool:
        row=await seed(pool)
        def forbidden(request):raise AssertionError('No submission authorized')
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            with pytest.raises(rpc_module.RPCError,match='missing'):
                await fetch_receipt(rpc_module.ReadOnlyRPC(settings,pool,client),row)
        receipt,quotas=await originals(pool)
        assert receipt['verification_attempts']==0 and receipt['verification_checked_at'] is None and not quotas


@pytest.mark.asyncio
@pytest.mark.parametrize('change',["verification_attempts=8","verification_checked_at=now()","migration_signature='changed'","verification_state='rejected'"])
async def test_stale_or_exhausted_candidate_consumes_no_allowance(retry_settings,rpc_module,change):
    async with make_pool(retry_settings.database_dsn) as pool:
        row=await seed(pool)
        async with pool.connection() as conn:await conn.execute('UPDATE market SET '+change)
        before=await originals(pool)
        def forbidden(request):raise AssertionError('No submission authorized')
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            with pytest.raises(rpc_module.RPCReservationDeclined):
                await fetch_receipt(rpc_module.ReadOnlyRPC(retry_settings,pool,client),row)
        assert await originals(pool)==before


@pytest.mark.asyncio
async def test_unknown_response_retries_remain_counted_and_stop_at_eight(retry_settings,rpc_module):
    async with make_pool(retry_settings.database_dsn) as pool:
        row=await seed(pool);calls=[]
        def respond(request):
            calls.append(request);raise httpx.ReadTimeout('Synthetic unknown outcome',request=request)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            for attempt in range(1,9):
                # A restarted worker shares the durable ledger, not an in-memory retry count.
                with pytest.raises((rpc_module.RPCError,httpx.ReadTimeout)):
                    await fetch_receipt(rpc_module.ReadOnlyRPC(retry_settings,pool,client),row)
                receipt,quotas=await originals(pool)
                assert receipt['verification_attempts']==attempt and quotas[0]['details']['calls']==attempt
                async with pool.connection() as conn:
                    await conn.execute("UPDATE market SET verification_checked_at=now()-interval '31 minutes'")
            with pytest.raises(rpc_module.RPCReservationDeclined):
                await fetch_receipt(rpc_module.ReadOnlyRPC(retry_settings,pool,client),row)
        assert len(calls)==8 and (await originals(pool))[0]['verification_attempts']==8


@pytest.mark.asyncio
async def test_reservation_failure_rolls_back_both_ledgers(retry_settings,rpc_module):
    async with make_pool(retry_settings.database_dsn) as pool:
        await seed(pool)
        async def reserve(conn):
            await conn.execute('UPDATE market SET verification_attempts=1')
            raise ValueError('Synthetic failure before commit')
        def forbidden(request):raise AssertionError('No submission authorized')
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            with pytest.raises(ValueError,match='before commit'):
                await rpc_module.ReadOnlyRPC(retry_settings,pool,client).call('getTransaction',[],reserve=reserve)
        receipt,quotas=await originals(pool)
        assert receipt['verification_attempts']==0 and not quotas


@pytest.mark.asyncio
async def test_cancelled_uncertain_submission_retains_both_reservations(retry_settings,rpc_module):
    async with make_pool(retry_settings.database_dsn) as pool:
        row=await seed(pool);entered=asyncio.Event()
        async def respond(request):
            entered.set();await asyncio.Future()
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            task=asyncio.create_task(fetch_receipt(rpc_module.ReadOnlyRPC(retry_settings,pool,client),row))
            await asyncio.wait_for(entered.wait(),5);task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
            with pytest.raises(rpc_module.RPCReservationDeclined):
                await fetch_receipt(rpc_module.ReadOnlyRPC(retry_settings,pool,client),row)
        receipt,quotas=await originals(pool)
        assert receipt['verification_attempts']==1 and quotas[0]['details']['calls']==1


@pytest.mark.asyncio
async def test_process_death_at_transport_does_not_lose_reservations(retry_settings,rpc_module,tmp_path):
    async with make_pool(retry_settings.database_dsn) as pool:
        row=await seed(pool)
        script=tmp_path/'crash.py'
        script.write_text('''import asyncio,importlib.util,json,os,sys
import httpx
from pydantic import SecretStr
from peritus.settings import load_settings
from peritus.db import make_pool
from peritus.data.verification import fetch_receipt
spec=importlib.util.spec_from_file_location('reviewed_rpc',sys.argv[2]);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
async def main():
    settings=load_settings().model_copy(update={'database_dsn':sys.argv[1],'helius_api_key':SecretStr('fixture-only')})
    def crash(request):os._exit(43)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(crash)) as client:
        await fetch_receipt(module.ReadOnlyRPC(settings,pool,client),json.loads(sys.argv[3]))
asyncio.run(main())
''')
        result=await asyncio.to_thread(subprocess.run,[sys.executable,str(script),retry_settings.database_dsn,
            str(Path(rpc_module.__file__).resolve()),json.dumps(row)],capture_output=True,text=True,timeout=20)
        assert result.returncode==43,(result.returncode,result.stderr)
        receipt,quotas=await originals(pool)
        assert receipt['verification_attempts']==1 and quotas[0]['details']['calls']==1


@pytest.mark.asyncio
async def test_verification_cannot_spend_reconciliation_share_or_minute_reserve(retry_settings,rpc_module):
    policy=copy.deepcopy(retry_settings.policy)
    policy['capture'].update(verification_daily_limit=5,reconciliation_daily_limit=2)
    settings=retry_settings.model_copy(update={'policy':policy});now=datetime.now(timezone.utc)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await conn.execute("INSERT INTO provider_cursor(source,details) VALUES(%s,'{\"calls\":3,\"background_calls\":3}')",(now.strftime('helius_rpc_%Y-%m-%d'),))
        calls=[]
        def respond(request):calls.append(request);return httpx.Response(200,json={'result':None})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            verification=rpc_module.ReadOnlyRPC(settings,pool,client)
            reconciliation=rpc_module.ReadOnlyRPC(settings,pool,client,category='reconciliation')
            market=rpc_module.ReadOnlyRPC(settings,pool,client,category='market')
            with pytest.raises(rpc_module.RPCBudgetExceeded) as caught:await verification.call('getTransaction',[])
            assert caught.value.details['budget_scope']=='verification' and caught.value.details['resumes_at']
            for _ in range(2):await reconciliation.call('getTransaction',[])
            with pytest.raises(rpc_module.RPCBudgetExceeded):await reconciliation.call('getTransaction',[])
            await market.call('getSlot',[])
        assert len(calls)==3
        async with pool.connection() as conn:
            details=(await (await conn.execute('SELECT details FROM provider_cursor')).fetchone())['details']
        assert details=={'calls':6,'background_calls':5,'reconciliation_calls':2}
