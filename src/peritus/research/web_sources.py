"""S3-pro only, original named gaps and durable global request/spend limits.

Only the existing credential-owning broker calls the fixed provider endpoint.
No target-site fetch, search fallback, automatic top-up or model-side SQL.
"""
from datetime import datetime,timedelta,timezone
import base64
import hashlib
import re
import uuid

import httpx
from psycopg.types.json import Jsonb

from peritus.research import model_protocol as protocol,llm,search_contract
from peritus.research.files import canonical
from peritus.research.job_fence import singleton
from peritus.research.tool_contracts import FetchWeb

ENDPOINT='https://api.unifuncs.com/deepsearch/v1/chat/completions'


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()
def text_bytes(value,limit):return value.encode()[:limit].decode('utf-8',errors='ignore')


def response_evidence(response,usage=None,*,observed_at=None,billing=None):
    return {'version':'unifuncs_response_evidence_v1','http_status':response.status_code,
        'response_base64':base64.b64encode(response.raw).decode(),'response_sha256':response.sha256,
        'response_body_retained':response.status_code==200,'reported_usage':usage or {},
        'observed_at':observed_at or datetime.now(timezone.utc).isoformat(),**({'billing':billing} if billing is not None else {})}


def payload(prepared,contract):
    question={'named_gap':prepared['gap'],'question':prepared['question'],'mechanism':prepared['mechanism'],
        'falsifier':prepared['falsifier'],
        'research_instruction':'Find supporting and opposing primary evidence and limits on transfer to post-graduation PumpSwap. '
            'Cite original sources and dates when known. Distinguish external claims from observations. '
            'Do not fabricate evidence, accept profitability or publish/share the report.'}
    return {'model':'s3-pro','messages':[{'role':'user','content':canonical(question).decode()}],
        'stream':False,'research_token_budget':contract.research_token_budget,'push_to_share':False,'set_public':False,
        **({'max_depth':contract.max_depth} if contract.count_limited else {})}


def projected(request,response,at,contract,*,body=None):
    """Strict reviewed chat-completion envelope; report/citations remain claims.

    Actual account response/usage acceptance is external. An unexpected envelope
    retains unknown cost and cannot become an original article or free request.
    """
    body=protocol.json_object(response.raw) if body is None else body
    if body.get('model')!='s3-pro':raise ValueError('unifuncs_model_identity_required')
    choices=body.get('choices')
    if not isinstance(choices,list) or len(choices)!=1:raise ValueError('unifuncs_completion_envelope')
    choice=choices[0]
    if not isinstance(choice,dict) or choice.get('finish_reason')!='stop':raise ValueError('unifuncs_complete_report_required')
    message=choice.get('message')
    content=message.get('content') if isinstance(message,dict) else None
    if not isinstance(content,str) or not content.strip() or len(content.encode())>65536:
        raise ValueError('unifuncs_bounded_report_required')
    # Reasoning text, when present, is neither accepted evidence nor model context.
    usage=body.get('usage');cost=None;billing={'status':'unknown','total_tokens':None,'cost_usd_ceiling':None}
    if contract.count_limited:
        billing.update(authorization='operator_request_quota',cost_currency='CNY',estimated_cost_cny=None,
            max_depth=contract.max_depth,usd_cost_status='unknown')
    if usage is not None:
        if not isinstance(usage,dict):raise ValueError('unifuncs_usage_shape')
        counts=[usage.get(k) for k in ('prompt_tokens','completion_tokens','total_tokens')]
        if (any(type(n) is not int or not 0<=n<=10**12 for n in counts) or counts[0]+counts[1]!=counts[2]):
            raise ValueError('unifuncs_usage_inconsistent')
        cost=contract.cost(counts[2])
        if contract.count_limited:
            billing.update(status='reported_token_cost_cny_estimate',total_tokens=counts[2],
                estimated_cost_cny=str(contract.cost_cny(counts[2])),price_cny_per_thousand_tokens=contract.price_cny_per_thousand_tokens)
        else:
            billing={'status':'reported_token_cost_ceiling','total_tokens':counts[2],
                'cost_usd_ceiling':str(cost),'within_reviewed_bound':counts[2]<=contract.maximum_total_billable_tokens,
                'cny_usd_ceiling':contract.cny_usd_ceiling,'price_cny_per_thousand_tokens':contract.price_cny_per_thousand_tokens}
    citations=[]
    for url in re.findall(r'https://[^\s<>\]"\)]+',content):
        if url in citations:continue
        try:FetchWeb(action='fetch_web',url=url)
        except ValueError:continue
        citations.append(url)
        if len(citations)==20:break
    projected_text=text_bytes(content,24000)
    result={'action':'deep_search','provider':'unifuncs','model':'s3-pro','topic_hash':request['topic_hash'],
        'report':projected_text,'report_truncated':len(projected_text.encode())<len(content.encode()),
        'citations':[{'url':url,'published_at':None,'provenance':'provider_report_citation_not_independently_fetched'} for url in citations],
        'sources':[{'url':ENDPOINT,'title':'Retained S3-pro provider report',
            'content':projected_text,'content_kind':'provider_generated_research_report','truncated':len(projected_text.encode())<len(content.encode())}],
        'retrieved_at':at.isoformat(),'response_sha256':response.sha256,'billing':billing,
        'scope':'untrusted_web_evidence','trading_authorized':False,'qualification_eligible':False}
    if len(canonical(result))>60000:raise ValueError('unifuncs_projection_bound')
    return result,cost,usage or {}


class WebRouter:
    def __init__(self,settings,pool,client=None):self.settings,self.pool,self.client=settings,pool,client

    @staticmethod
    def original(row):
        if digest(row['result'])!=row['result_hash'] or hashlib.sha256(bytes(row['response'])).hexdigest()!=row['response_hash']:
            raise ValueError('Original web evidence corrupt')
        return row['result']

    async def complete(self,envelope):
        identity=envelope.operation_id;task=str(envelope.cycle_id);decision=envelope.decision
        if identity!=uuid.uuid5(envelope.cycle_id,'web/'+str(decision)):raise ValueError('Web logical identity rejected')
        async with singleton(self.settings.database_dsn,key=71933532) as guard:
            if guard is None:return {'status':'busy','code':'model_busy'}
            async def admitted(connection):
                row=await (await connection.execute('SELECT research_graph_admitted(%s) AS admitted',(task,))).fetchone()
                if not row['admitted']:raise llm.ModelFenceLost('Graph admission lost')
            guard.scope_check=admitted;await guard.check();conn=guard.connection
            prepared=(await (await guard.execute('SELECT research_prepared_search(%s,%s) AS value',
                (envelope.request.prepared_call_id,task))).fetchone())['value']
            contract=search_contract.load(self.settings.config_file.parent)
            value={'action':'deep_search','prepared_call_id':str(envelope.request.prepared_call_id),
                'topic_hash':prepared['topic_hash'],'question':prepared['question'],'model':'s3-pro',
                'contract':contract.model_dump(mode='json'),'contract_hash':digest(contract.model_dump(mode='json'))}
            request_hash=digest(value)
            row=await (await guard.execute('SELECT * FROM research_web_operation WHERE id=%s',(identity,))).fetchone()
            if row:
                if row['request_hash']!=request_hash or row['graph_task_id']!=task:raise ValueError('Web original request changed')
                if row['state']=='completed':return {'status':'completed','result':self.original(row)}
                if row['state']=='failed' or row['attempts']>=3:return {'status':'failed','code':'web_allowance_exhausted'}
                if row['retry_at'] and row['retry_at']>datetime.now(timezone.utc):
                    return {'status':'waiting','code':'web_original_deadline','retry_at':row['retry_at'].isoformat()}
            else:
                await guard.execute('''INSERT INTO research_web_operation(id,graph_task_id,decision,request,request_hash,state)
                    VALUES(%s,%s,%s,%s,%s,'running')''',(identity,task,decision,Jsonb(value),request_hash))
                row={'attempts':0}
                # Retained reports do not expire into permission to spend. Only
                # an original new knowledge gap/development scope can refresh.
                cached=await (await guard.execute('''SELECT * FROM research_web_operation w WHERE request->>'topic_hash'=%s
                    AND request->>'action'='deep_search' AND id<>%s
                    AND (state='completed' OR EXISTS(SELECT FROM llm_request r WHERE r.task_id=w.id))
                    ORDER BY created_at,id LIMIT 1''',
                    (prepared['topic_hash'],identity))).fetchone()
                if cached:
                    if cached['state']!='completed':
                        await guard.execute("UPDATE research_web_operation SET state='failed' WHERE id=%s",(identity,))
                        return {'status':'failed','code':'original_search_requires_recovery'}
                    result=self.original(cached)
                    await guard.execute('''UPDATE research_web_operation SET state='completed',result=%s,result_hash=%s,
                        response=%s,response_hash=%s,cached_from=%s WHERE id=%s''',
                        (Jsonb(result),cached['result_hash'],cached['response'],cached['response_hash'],cached['id'],identity))
                    return {'status':'completed','result':result}
            if not contract.dispatch_allowed:
                return {'status':'unavailable','code':'unifuncs_reviewed_charge_contract_missing'}
            # A response may have committed to the permanent attempt before its
            # web projection/reply was lost. Recover original bytes and clock,
            # not another paid submission. Terminal attempt rows cannot change.
            completed=await (await guard.execute("""SELECT * FROM llm_request WHERE task_id=%s AND provider='unifuncs'
                AND state='completed' ORDER BY created_at DESC,id DESC LIMIT 1""",(identity,))).fetchone()
            if completed:
                evidence=completed['usage'];raw=base64.b64decode(evidence['response_base64'],validate=True)
                if hashlib.sha256(raw).hexdigest()!=completed['response_sha256']:raise ValueError('Original attempt response changed')
                result,cost,_=projected(value,protocol.Response(evidence['http_status'],raw,''),
                    datetime.fromisoformat(evidence['observed_at']),contract)
                if cost!=completed['cost_usd']:raise ValueError('Original attempt charge changed')
                await guard.execute('''UPDATE research_web_operation SET state='completed',result=%s,result_hash=%s,
                    response=%s,response_hash=%s WHERE id=%s''',
                    (Jsonb(result),digest(result),raw,completed['response_sha256'],identity))
                return {'status':'completed','result':result}
            breached=not contract.count_limited and (await (await guard.execute("""SELECT EXISTS(SELECT FROM llm_request r JOIN research_web_operation w ON w.id=r.task_id
                WHERE r.provider='unifuncs' AND w.request->>'contract_hash'=%s
                  AND (r.usage->'reported_usage'->>'total_tokens')::numeric>
                      (w.request->'contract'->>'maximum_total_billable_tokens')::numeric) AS breached""",
                (value['contract_hash'],))).fetchone())['breached']
            if breached:return {'status':'unavailable','code':'unifuncs_charge_bound_breached_review_required'}
            key=self.settings.unifuncs_api_key.get_secret_value()
            if not key:return {'status':'unavailable','code':'web_credentials_unavailable'}
            # A cancelled/lost request may already be billable. Its reservation
            # remains, and recovery cannot erase the original global quota slot.
            abandoned=await (await guard.execute("SELECT id FROM llm_request WHERE task_id=%s AND state='reserved'",(identity,))).fetchall()
            if abandoned:
                await guard.execute("UPDATE llm_request SET state='unknown',finished_at=clock_timestamp() WHERE task_id=%s AND state='reserved'",(identity,))
                deadline=datetime.now(timezone.utc)+timedelta(seconds=4)
                await guard.execute("UPDATE research_web_operation SET state='interrupted',retry_at=%s WHERE id=%s",(deadline,identity))
                return {'status':'waiting','code':'web_uncertain_original_attempt','retry_at':deadline.isoformat()}
            body=payload(prepared,contract);router=llm.ModelRouter(self.settings,self.pool)
            try:
                async with conn.transaction():
                    await conn.execute("UPDATE research_web_operation SET state='running',attempts=%s,retry_at=NULL WHERE id=%s",(row['attempts']+1,identity))
                    charge=await router.reserve('unifuncs','deep_search',body,identity,web_contract=contract,connection=conn)
            except llm.BudgetExceeded as exc:
                await guard.execute("UPDATE research_web_operation SET state='interrupted',retry_at=%s WHERE id=%s",(exc.reset_at,identity))
                return {'status':'waiting','code':'search_daily_quota' if exc.kind=='search_daily' else 'budget_exhausted',
                    'retry_at':exc.reset_at.isoformat()}
            own=self.client is None;client=self.client or httpx.AsyncClient(follow_redirects=False,trust_env=False)
            try:
                await guard.check()
                response=None
                try:
                    response=await protocol.request(client,'POST',ENDPOINT,headers={'Authorization':'Bearer '+key},body=body)
                    await guard.check()
                    if key.encode() in response.raw:
                        # Never retain/forward a provider echo of its credential.
                        # The attempt and unknown charge remain permanent.
                        response=None
                        raise protocol.ProtocolError('Provider credential echo refused')
                    if response.status_code==200:
                        decoded=protocol.json_object(response.raw)
                        if key.encode() in canonical(decoded):
                            response=None
                            raise protocol.ProtocolError('Provider credential echo refused')
                        result,cost,usage=projected(value,response,datetime.now(timezone.utc),contract,body=decoded)
                        await router.finish(charge,'completed',usage=response_evidence(response,usage,observed_at=result['retrieved_at'],billing=result['billing']),cost=cost,response_hash=response.sha256)
                        await guard.execute('''UPDATE research_web_operation SET state='completed',result=%s,result_hash=%s,
                            response=%s,response_hash=%s WHERE id=%s''',(Jsonb(result),digest(result),response.raw,response.sha256,identity))
                        return {'status':'completed','result':result}
                    # No documented nonbillable error guarantee: retain charge.
                    await router.finish(charge,'unknown',usage=response_evidence(response),response_hash=response.sha256)
                    if response.status_code not in (408,429) and not 500<=response.status_code<600:
                        await guard.execute("UPDATE research_web_operation SET state='failed' WHERE id=%s",(identity,))
                        return {'status':'failed','code':'web_provider_rejected'}
                    try:wait=protocol.retry_delay(response.retry_after,row['attempts']+1,now=datetime.now(timezone.utc))
                    except protocol.ProtocolError:
                        await guard.execute("UPDATE research_web_operation SET state='failed' WHERE id=%s",(identity,))
                        return {'status':'failed','code':'web_retry_deadline_unsupported'}
                except (protocol.TransportError,protocol.ProtocolError,ValueError):
                    await router.finish(charge,'unknown',usage=response_evidence(response) if response else None,
                        response_hash=response.sha256 if response else None);wait=None
                deadline=datetime.now(timezone.utc)+timedelta(seconds=max(4,wait or 0))
                state='failed' if row['attempts']+1>=3 else 'interrupted'
                await guard.execute('UPDATE research_web_operation SET state=%s,retry_at=%s WHERE id=%s',(state,deadline,identity))
                return {'status':'failed' if state=='failed' else 'waiting','code':'web_allowance_exhausted' if state=='failed' else 'web_retry',
                    'retry_at':deadline.isoformat() if state!='failed' else None}
            finally:
                if own:await client.aclose()
