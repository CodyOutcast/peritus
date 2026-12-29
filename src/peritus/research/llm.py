"""Two provider formats, one permitted release, bounded paid calls, no trading tools."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import re
import random
import uuid
from contextlib import asynccontextmanager

import httpx
from psycopg.types.json import Jsonb

from peritus.settings import Settings
from peritus.research.files import canonical
from peritus.research import model_protocol,model_contracts,model_repair


class LLMError(RuntimeError):
    pass


class BudgetExceeded(LLMError):
    def __init__(self,message='Paid model budget exhausted',*,reset_at=None,kind=None,observed_at=None):
        self.reset_at=reset_at;self.kind=kind;self.observed_at=observed_at;super().__init__(message)


class ModelBusy(LLMError):
    pass


class ModelFenceLost(LLMError):
    pass


class ModelDeferred(LLMError):
    def __init__(self,message,*,retry_at=None,reason='model_deferred'):
        self.retry_at=retry_at;self.reason=reason;super().__init__(message)


def request_body(settings: Settings, provider: str, profile: str, messages: list,
                 max_tokens: int | None = None) -> dict:
    policy = settings.policy["llm"]
    if provider not in ("deepinfra", "deepseek"):
        raise LLMError("Unapproved provider")
    if profile not in policy['profiles']:raise LLMError('Unknown model profile')
    if max_tokens is not None and (type(max_tokens) is not int or max_tokens<1):raise LLMError('Invalid bounded model input')
    if (not isinstance(messages,list) or not 1<=len(messages)<=32 or any(not isinstance(row,dict)
        or set(row)!={'role','content'} or row['role'] not in ('system','user','assistant') or not isinstance(row['content'],str)
        for row in messages)):raise LLMError('Invalid text-only model conversation')
    parameters = policy["profiles"][profile]
    ceiling = parameters["max_tokens"]
    if type(ceiling) is not int or not 1 <= ceiling <= model_protocol.MAX_OUTPUT_TOKENS:
        raise LLMError("Invalid model profile ceiling")
    tokens = ceiling if max_tokens is None else min(max_tokens, ceiling)
    try:size=len(canonical(messages))
    except (ValueError,TypeError,UnicodeError):raise LLMError('Invalid bounded model input') from None
    if tokens < 1 or size > model_protocol.MAX_INPUT_BYTES:
        raise LLMError("Invalid bounded model input")
    body = {"model": policy[f"{provider}_model"], "messages": messages,
            "max_tokens": tokens, "stream": False, "response_format": {"type": "json_object"}}
    if provider == "deepinfra":
        body.update(reasoning_effort=parameters["deepinfra_effort"], temperature=1.0, top_p=0.95)
    elif provider == "deepseek":
        body.update(thinking={"type": "enabled"}, reasoning_effort=parameters["deepseek_effort"], top_p=0.95)
    else:
        raise LLMError("Unapproved provider")
    return body


async def verify_release(client: httpx.AsyncClient, provider: str, settings: Settings) -> dict:
    if provider == "deepinfra":
        url = "https://api.deepinfra.com/models/" + settings.policy["llm"]["deepinfra_model"]
        response = await model_protocol.request(client,'GET',url)
        if response.status_code!=200:raise LLMError('Pinned model metadata unavailable')
        body = model_protocol.json_object(response.raw)
        if body.get("model_name") != settings.policy["llm"]["deepinfra_model"] or body.get("deprecated"):
            raise LLMError("Pinned DeepInfra release is unavailable")
    else:
        url = "https://api-docs.deepseek.com/updates/"
        response = await model_protocol.request(client,'GET',url)
        if response.status_code!=200:raise LLMError('Official release metadata unavailable')
        text=model_protocol.release_text(response.raw)
        release = re.search(r"DeepSeek[- ]V[\d.]+[- ]Flash(?:[- ]\d{4})?", text)
        if release is None or release[0].replace(" ", "-") != settings.policy["llm"]["required_release"]:
            raise LLMError("Official alias release cannot be verified; route disabled")
    return {"source": url, "sha256": response.sha256,
            "release": settings.policy["llm"]["required_release"], "checked_at": datetime.now(timezone.utc).isoformat()}


class ModelRouter:
    def __init__(self, settings: Settings, pool, client: httpx.AsyncClient | None = None):
        self.settings, self.pool = settings, pool
        self.client = client
        self.lock = asyncio.Lock()

    async def reserve(self, provider, profile, body, task_id,route_slot=None,*,web_contract=None,connection=None):
        policy = self.settings.policy["llm"]
        # UTF-8 byte count plus protocol allowance conservatively bounds input tokens.
        input_ceiling = len(json.dumps(body).encode()) + 2048
        if web_contract is not None:
            from peritus.research.search_contract import SearchContract,QuotaSearchContract
            if (not isinstance(web_contract,(SearchContract,QuotaSearchContract)) or not web_contract.dispatch_allowed or provider!='unifuncs'
                or profile!='deep_search' or body.get('model')!='s3-pro' or route_slot is not None):
                raise LLMError('Unreviewed research search contract')
            if web_contract.count_limited and (type(body.get('max_depth')) is not int or body['max_depth']!=web_contract.max_depth):
                raise LLMError('Search depth differs from operator policy')
            reserve=web_contract.reserve
        else:
            if provider not in ('deepinfra','deepseek') or profile in ('search','fetch','deep_search'):
                raise LLMError('Research search requires reviewed S3-pro contract')
            reserve = (Decimal(input_ceiling)*Decimal(str(policy["input_usd_per_million_ceiling"])) +
                       Decimal(body["max_tokens"])*Decimal(str(policy["output_usd_per_million_ceiling"]))) / Decimal(1000000)
        identity = uuid.uuid4()
        @asynccontextmanager
        async def reservation_connection():
            if connection is not None:
                async with connection.transaction():yield connection
            else:
                async with self.pool.connection() as original:yield original
        async with reservation_connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(71933504)")
            if web_contract is not None:
                quota=(await (await conn.execute('SELECT research_search_quota() AS value')).fetchone())['value']
                if quota['remaining']==0:
                    raise BudgetExceeded('Research search day quota exhausted',reset_at=datetime.fromisoformat(quota['resets_at']),kind='search_daily')
            row = await (await conn.execute("""SELECT
                coalesce(sum(coalesce(cost_usd,reserved_usd)) FILTER(WHERE created_at >= date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'),0) AS daily,
                coalesce(sum(coalesce(cost_usd,reserved_usd)),0) AS monthly,now() AS observed_at
                FROM llm_request WHERE created_at >= date_trunc('month',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""")).fetchone()
            if not (web_contract is not None and web_contract.count_limited) and (row["daily"]+reserve > policy["daily_budget_usd"] or row["monthly"]+reserve > policy["monthly_budget_usd"]):
                now=row['observed_at'];kind='monthly' if row['monthly']+reserve>policy['monthly_budget_usd'] else 'daily'
                reset=(now.replace(day=1)+timedelta(days=32)).replace(day=1,hour=0,minute=0,second=0,microsecond=0) if kind=='monthly' else (now+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
                raise BudgetExceeded(reset_at=reset,kind=kind,observed_at=now)
            await conn.execute("""INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd,route_slot)
                VALUES(%s,%s,%s,%s,%s,%s,'reserved',%s,%s)""", (identity,task_id,provider,body["model"],profile,
                hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest(),reserve,route_slot))
        return identity

    async def finish(self, identity, state, usage=None, cost=None,*,response_hash=None,validation_state=None,retry_after_until=None):
        async with self.pool.connection() as conn:
            await conn.execute("""UPDATE llm_request SET state=%s,usage=%s,cost_usd=%s,finished_at=now(),
                response_sha256=%s,validation_state=%s,retry_after_until=%s WHERE id=%s""",
                (state,Jsonb(usage or {}),cost,response_hash,validation_state,retry_after_until,identity))

    async def complete(self, messages: list, profile="research", max_tokens=None, *, probe_provider=None,operation_id=None,response_model=None,
                       scope=None,scope_check=None,broker_deadline=None) -> dict:
        """Fence paid I/O across router instances and processes on this database."""
        operation_id=operation_id or uuid.uuid4()
        if not isinstance(operation_id,uuid.UUID):raise LLMError('Model operation identity must be a UUID')
        try:contract=model_contracts.Contract(response_model)
        except ValueError:raise LLMError('Invalid reviewed response contract') from None
        request_body(self.settings,'deepinfra',profile,messages,max_tokens)
        request_body(self.settings,'deepinfra',profile,contract.messages(messages),max_tokens)
        request_identity=[messages,profile,max_tokens,probe_provider]
        if scope is not None:request_identity.append(scope)
        if response_model is not None:request_identity.append(contract.identity)
        request_hash=hashlib.sha256(canonical(request_identity)).hexdigest()
        policy_hash=hashlib.sha256(json.dumps(self.settings.policy['llm'],sort_keys=True,default=str).encode()).hexdigest()
        async with self.pool.connection() as guard:
            locked=await (await guard.execute('SELECT pg_try_advisory_lock(71933532) AS locked')).fetchone()
            await guard.commit()
            if not locked['locked']:raise ModelBusy('Another model request owns the serial boundary')
            operation=None;monitor=None;logical_running=False;terminal='interrupted'
            try:
                # Owning the session lock proves no earlier complete() is live.
                # An interrupted reservation remains charged, never free usage.
                await guard.execute("UPDATE llm_request SET state='unknown',finished_at=now() WHERE state='reserved'")
                await guard.execute("UPDATE model_operation SET state='interrupted' WHERE state='running'")
                previous=await (await guard.execute('SELECT * FROM model_operation WHERE id=%s',(operation_id,))).fetchone()
                if previous:
                    if previous['request_hash']!=request_hash or previous['policy_hash']!=policy_hash:
                        raise LLMError('Model operation input or policy is immutable')
                    if previous['state']=='completed':
                        if hashlib.sha256(canonical(previous['result'])).hexdigest()!=previous['result_hash']:
                            raise LLMError('Stored model result checksum changed')
                        try:return model_contracts.cached(previous['result'],contract)
                        except (ValueError,KeyError,TypeError):raise LLMError('Stored model result contract changed') from None
                    if previous['state']=='failed':raise LLMError('Stored model operation is terminally failed')
                    budget=await (await guard.execute('SELECT max(wait_until) AS deadline FROM model_budget_wait WHERE operation_id=%s',(operation_id,))).fetchone()
                    deadlines=[value for value in (previous['retry_at'],budget['deadline']) if value is not None]
                    deadline=max(deadlines) if deadlines else None
                    if deadline is not None and deadline>datetime.now(timezone.utc):
                        reason='budget_exhausted' if budget['deadline']==deadline else 'model_deferred'
                        raise ModelDeferred('Stored model operation is waiting for its original retry time',retry_at=deadline,reason=reason)
                    await guard.execute("UPDATE model_operation SET state='running' WHERE id=%s",(operation_id,))
                else:
                    await guard.execute("INSERT INTO model_operation(id,request_hash,policy_hash,state,graph_task_id,graph_decision) VALUES(%s,%s,%s,'running',%s,%s)",
                        (operation_id,request_hash,policy_hash,scope['cycle_id'] if scope else None,scope['decision'] if scope else None))
                await guard.commit()
                logical_running=True
                offset=await (await guard.execute('SELECT coalesce(max(route_slot),0) AS slot FROM llm_request WHERE task_id=%s',(operation_id,))).fetchone()
                await guard.commit()
                fence_lock=asyncio.Lock()
                async def check_fence():
                    async with fence_lock:
                        try:
                            await guard.execute('SELECT 1');await guard.commit()
                            if scope_check is not None:await scope_check()
                        except Exception:raise ModelFenceLost('Model serial-boundary connection lost; admission stopped') from None
                operation=asyncio.create_task(self._complete(messages,profile,max_tokens,
                    probe_provider=probe_provider,admission_check=check_fence,task_id=operation_id,route_offset=offset['slot'],contract=contract,
                    broker_deadline=broker_deadline))
                async def watch():
                    while True:
                        await asyncio.sleep(.25)
                        await check_fence()
                monitor=asyncio.create_task(watch())
                done,_=await asyncio.wait((operation,monitor),return_when=asyncio.FIRST_COMPLETED)
                if monitor in done:
                    # Never surface connection strings or provider exception text.
                    raise ModelFenceLost('Model serial-boundary connection lost; admission stopped')
                result=(await operation)|{'operation_id':str(operation_id)}
                if len(canonical(result))>400000:raise LLMError('Model result exceeds durable response bound')
                async with fence_lock:
                    if scope_check is not None:await scope_check()
                    await guard.execute("UPDATE model_operation SET state='completed',result=%s,result_hash=%s WHERE id=%s",
                        (Jsonb(result),hashlib.sha256(canonical(result)).hexdigest(),operation_id));await guard.commit()
                logical_running=False
                return result
            except BudgetExceeded as exc:
                if exc.kind and exc.observed_at and logical_running:
                    row=await (await guard.execute('''INSERT INTO model_budget_wait(operation_id,kind,observed_at)
                        VALUES(%s,%s,%s) RETURNING wait_until''',(operation_id,exc.kind,exc.observed_at))).fetchone()
                    await guard.commit();exc.reset_at=row['wait_until']
                raise
            except (asyncio.CancelledError,ModelDeferred,ModelFenceLost):raise
            except BaseException:
                terminal='failed'
                raise
            finally:
                for task in (operation,monitor):
                    if task is not None and not task.done():task.cancel()
                for task in (operation,monitor):
                    if task is not None:
                        try:await task
                        except BaseException:pass
                if not guard.closed:
                    # Cancellation/unknown transport never releases its charge.
                    try:
                        await guard.rollback()
                        await guard.execute("UPDATE llm_request SET state='unknown',finished_at=now() WHERE state='reserved'")
                        if logical_running:
                            await guard.execute("UPDATE model_operation SET state=%s WHERE id=%s AND state='running'",(terminal,operation_id))
                        await guard.execute('SELECT pg_advisory_unlock(71933532)');await guard.commit()
                    except Exception:
                        # Closing a failed lock backend releases the session lock;
                        # never return it to the pool still owning the boundary.
                        await guard.close()

    async def _complete(self, messages: list, profile="research", max_tokens=None, *, probe_provider=None,admission_check,task_id,route_offset=0,contract,broker_deadline=None) -> dict:
        # probe_provider exists solely for explicit integration tests; normal work is primary-first.
        providers = [probe_provider] if probe_provider else ["deepinfra","deepinfra","deepseek"]
        if any(provider not in ("deepinfra","deepseek") for provider in providers):
            raise LLMError("Unapproved provider")
        own_client = self.client is None
        client = self.client or httpx.AsyncClient(timeout=httpx.Timeout(model_protocol.POST_TIMEOUT,connect=15),follow_redirects=False,trust_env=False)
        async with self.lock:
            try:
                disabled = set()
                correction=await model_repair.read(self.pool,task_id)
                # A length-truncated reply is charged but never parsed. Resume
                # only the remaining original route slots, with a fresh concise
                # request and no truncated text or private reasoning in context.
                async with self.pool.connection() as conn:
                    limited=await (await conn.execute("""SELECT EXISTS(SELECT FROM llm_request
                        WHERE task_id=%s AND validation_state='incomplete'
                          AND usage->>'finish_reason'='length') AS value""",(task_id,))).fetchone()
                length_limited=limited['value']
                if correction is not None:
                    correction_messages=contract.repair_messages(messages,correction['error_codes'])
                    if correction['contract_hash']!=contract.identity or correction['prompt_hash']!=model_repair.digest(correction_messages):
                        raise LLMError('Stored schema correction contract changed')
                    if correction['request_id'] is not None:raise LLMError('Schema correction request already issued; no repeat permitted')
                for attempt, provider in enumerate(providers[route_offset:],start=route_offset):
                    if provider in disabled:
                        continue
                    key = getattr(self.settings, f"{provider}_api_key").get_secret_value()
                    if not key:
                        continue
                    await admission_check()
                    try:
                        release = await verify_release(client, provider, self.settings)
                    except (model_protocol.ProtocolError,model_protocol.TransportError,LLMError):
                        disabled.add(provider)
                        continue
                    selected_messages=correction_messages if correction is not None else contract.messages(messages)
                    if length_limited and correction is None:
                        from peritus.research.ideation import StrategyDrafts
                        focus=('Choose at most one hypothesis. Use one short clause per field and no alternatives. '
                               'If none is coherent, return empty hypotheses with a specific no_idea_reason. '
                               if contract.model is StrategyDrafts else 'Choose one next action and omit repeated evidence. ')
                        selected_messages=[*selected_messages,{'role':'system','content':
                            'The previous response reached its output limit. Return one concise JSON object '
                            'matching the required schema. '+focus+'Do not reproduce or continue the previous response.'}]
                    body = request_body(self.settings,provider,profile,selected_messages,max_tokens)
                    await admission_check()
                    # Leave a full POST window and time for accounting. An interrupted
                    # operation resumes at the first unreserved route slot.
                    if (broker_deadline is not None and attempt>route_offset
                        and broker_deadline-asyncio.get_running_loop().time()<model_protocol.POST_TIMEOUT+30):
                        raise ModelDeferred('Resume retry at the stored operation deadline')
                    identity = await self.reserve(provider,profile,body,task_id,route_slot=attempt+1)
                    if correction is not None:await model_repair.issue(self.pool,task_id,identity)
                    url = ("https://api.deepinfra.com/v1/openai/chat/completions" if provider=="deepinfra"
                           else "https://api.deepseek.com/chat/completions")
                    try:
                        await admission_check()
                        response = await model_protocol.request(client,'POST',url,headers={"Authorization":"Bearer "+key},body=body)
                    except model_protocol.ProtocolError:
                        await self.finish(identity,'failed')
                        raise LLMError('Model response violated transport bounds; charge reservation retained') from None
                    except model_protocol.TransportError:
                        delay=min(2**attempt,8)+random.random()
                        await self.finish(identity,"unknown",retry_after_until=datetime.now(timezone.utc)+timedelta(seconds=delay))
                        if correction is not None:raise LLMError('Schema correction transport failed; allowance consumed') from None
                        if attempt < len(providers)-1:
                            await asyncio.sleep(delay)
                            continue
                        raise LLMError("Model transport failed; charge reservation retained") from None
                    if response.status_code != 200:
                        free_rejection = response.status_code in (400,401,402,403,404,422,429)
                        try:delay=model_protocol.retry_delay(response.retry_after,attempt)+random.random()
                        except model_protocol.ProtocolError:
                            await self.finish(identity,'failed',cost=Decimal(0) if free_rejection else None)
                            raise LLMError('Model provider retry hint exceeds admitted wait') from None
                        await self.finish(identity,"failed",cost=Decimal(0) if free_rejection else None,
                            retry_after_until=datetime.now(timezone.utc)+timedelta(seconds=delay))
                        if correction is not None:raise LLMError('Schema correction failed; no repeated correction permitted')
                        if response.status_code in (400,404,422):
                            raise LLMError(f"{provider} request/configuration rejected: HTTP {response.status_code}")
                        if response.status_code not in (401,402,403,429,500,502,503,504):
                            raise LLMError(f"{provider} unexpected HTTP status")
                        if response.status_code in (401,402,403):
                            disabled.add(provider)
                        if attempt < len(providers)-1:
                            if delay>60:raise ModelDeferred('Model provider retry deadline recorded; resume when due')
                            await asyncio.sleep(delay)
                        continue
                    try:
                        payload = model_protocol.json_object(response.raw)
                    except model_protocol.ProtocolError:
                        await self.finish(identity,"failed",response_hash=response.sha256,validation_state='envelope_invalid')
                        raise LLMError("Model returned malformed response; charge reservation retained") from None
                    usage,cost=model_protocol.accounting(payload,self.settings.policy['llm'])
                    if payload.get("model") not in (body["model"],self.settings.policy["llm"]["required_release"]):
                        await self.finish(identity,'completed',usage,cost,response_hash=response.sha256,validation_state='envelope_invalid')
                        raise LLMError("Unexpected returned model identity")
                    try:
                        choice = payload["choices"][0]
                        if len(payload['choices'])!=1 or not isinstance(choice,dict):raise ValueError()
                    except (ValueError,KeyError,IndexError,TypeError):
                        await self.finish(identity,'completed',usage,cost,response_hash=response.sha256,validation_state='envelope_invalid')
                        raise LLMError("Model returned no completion") from None
                    if choice.get("finish_reason") != "stop":
                        retry=choice.get('finish_reason')=='length' and correction is None and attempt<len(providers)-1
                        delay=min(2**attempt,8)+random.random() if retry else None
                        if choice.get('finish_reason')=='length':usage={**usage,'finish_reason':'length'}
                        await self.finish(identity,'completed',usage,cost,response_hash=response.sha256,validation_state='incomplete',
                            retry_after_until=datetime.now(timezone.utc)+timedelta(seconds=delay) if retry else None)
                        if retry:
                            length_limited=True
                            await asyncio.sleep(delay)
                            continue
                        raise LLMError("Model response incomplete; no candidate advancement")
                    message=choice.get('message')
                    if (not isinstance(message,dict) or 'content' not in message
                        or message.get('tool_calls') not in (None,[]) or message.get('function_call') is not None):
                        await self.finish(identity,'completed',usage,cost,response_hash=response.sha256,validation_state='envelope_invalid')
                        raise LLMError('Model returned unsupported message envelope')
                    try:content=contract.validate(message['content'])
                    except model_contracts.OutputError as exc:
                        await self.finish(identity,'completed',usage,cost,response_hash=response.sha256,validation_state='schema_invalid')
                        if correction is not None or attempt>=len(providers)-1 or exc.codes==['output_bound']:
                            raise LLMError('Model structured output failed; schema repair unavailable or exhausted') from None
                        correction_messages=contract.repair_messages(messages,exc.codes)
                        request_body(self.settings,provider,profile,correction_messages,max_tokens)
                        await model_repair.plan(self.pool,task_id,identity,response.sha256,contract,exc.codes,correction_messages)
                        correction=await model_repair.read(self.pool,task_id)
                        continue
                    await self.finish(identity,'completed',usage,cost,response_hash=response.sha256,validation_state='valid')
                    return {"provider":provider,"model":payload["model"],"profile":profile,"result":content,
                            "usage":usage,"request_id":str(identity),"release_evidence":release,
                            'response_contract_hash':contract.identity,'schema_repair_used':correction is not None}
                raise LLMError("All authorized model routes failed")
            finally:
                if own_client:
                    await client.aclose()
