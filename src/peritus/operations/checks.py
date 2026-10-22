"""Explicit checks use reads, an isolated COS object, and bounded model messages only."""
import asyncio
import json
from datetime import datetime, timezone

import httpx

from peritus.db import make_pool
from peritus.operations.cos import roundtrip
from peritus.operations.records import issue, resolve, status
from peritus.research.llm import ModelRouter
from peritus.operations.jupiter_requests import Requests


async def check_integrations(settings):
    results = {}
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(timeout=30,follow_redirects=True) as client:
        await pool.wait(timeout=5)

        async def check(name, operation, summary):
            try:
                details = await operation()
                results[name] = {"state":"passed","details":details}
                await status(pool,"provider_"+name,"passed",summary,details)
                await resolve(pool,"provider_"+name)
            except Exception as exc:
                code = exc.response.status_code if isinstance(exc,httpx.HTTPStatusError) else None
                details = {"error_type":type(exc).__name__,"http_status":code}
                state="failed"
                results[name] = {"state":state,"details":details}
                await status(pool,"provider_"+name,state,"Provider check needs action; see the required action.",details)
                action="Check credentials and the documented request format. Error type: "+type(exc).__name__
                await issue(pool,"provider_"+name,f"{name} integration check {state}",action)

        async def cos_check():
            await asyncio.to_thread(roundtrip,settings)
            return {"encrypted_roundtrip":True,"temporary_object_deleted":True}

        async def helius_check():
            if not settings.helius_api_key.get_secret_value():
                raise ValueError("HELIUS_API_KEY is missing")
            url="https://mainnet.helius-rpc.com/?api-key="+settings.helius_api_key.get_secret_value()
            responses={}
            for method in ("getGenesisHash","getSlot"):
                response=await client.post(url,json={"jsonrpc":"2.0","id":1,"method":method,"params":[]})
                response.raise_for_status()
                payload=response.json()
                if "error" in payload:
                    raise ValueError("RPC rejected a read")
                responses[method]=payload["result"]
            if responses["getGenesisHash"]!="5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d":
                raise ValueError("Wrong chain network")
            return {"mainnet_verified":True,"confirmed_slot":responses["getSlot"]}

        async def jupiter_check():
            response=await Requests(settings,pool).get('check',client,
                {"inputMint":"So11111111111111111111111111111111111111112",
                        "outputMint":"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                        "amount":"1000000","taker":settings.trading_wallet_address,"slippageBps":"100"})
            payload=json.loads(response['body'])
            if int(payload.get("outAmount",0))<=0 or not payload.get("routePlan"):
                raise ValueError("No unsigned quote/build result")
            return {"unsigned_build_valid":True,"signed":False,"submitted":False}

        await check("cos",cos_check,"COS encrypted write/read-back/checksum/delete verified.")
        await check("helius",helius_check,"Helius credentials and Solana mainnet reads verified.")
        await resolve(pool,"provider_helius_websocket")
        await status(pool,"provider_helius_websocket","not_required","Snapshot-first collection uses standard RPC; enhanced transaction streaming is optional and disabled.")
        await check("jupiter",jupiter_check,"Jupiter authenticated unsigned build verified. Nothing was signed or submitted.")
        router=ModelRouter(settings,pool,client)
        messages=[{"role":"system","content":"Return JSON only. Do not call tools."},
                  {"role":"user","content":"Return exactly the JSON object {\"ok\":true}. This is an API connectivity check."}]
        for provider,profile in ((provider,profile) for provider in ("deepinfra","deepseek") for profile in ("routine","research","review")):
            async def model_check(provider=provider,profile=profile):
                result=await router.complete(messages,profile,max_tokens=2048,probe_provider=provider)
                if result["result"]!={"ok":True}:
                    raise ValueError("Model structured-output check failed")
                return {key:result[key] for key in ("provider","model","profile","usage","release_evidence","request_id")}
            await check(provider+"_"+profile,model_check,f"{provider} {profile} model/auth/thinking/JSON check passed.")
    report={"checked_at":datetime.now(timezone.utc).isoformat(),"checks":results,"trading":"disabled"}
    print(json.dumps(report,sort_keys=True))
    return report
