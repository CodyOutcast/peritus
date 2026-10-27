import asyncio
import base64
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import uuid

import httpx
from pydantic import SecretStr,ValidationError
import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import AMM,SOL,USDC
from peritus.execution.jupiter import (BuildOrder,BuildError,ENDPOINT,MAX_RESPONSE_BYTES,
    build_once,canonical_pool,parse_build,retry_after)


def order(side='buy'):
    now=datetime.now(timezone.utc)
    mint=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())['markets'][0]['mint']
    return BuildOrder(operation_id=uuid.uuid4(),order_id=uuid.uuid4(),source_hash='a'*64,config_hash='b'*64,
        wallet=str(Pubkey.new_unique()),mint=mint,pool=canonical_pool(mint),side=side,
        amount=1234567,minimum_output=90,slippage_bps=100,
        decision_at=now-timedelta(seconds=20),not_before=now-timedelta(seconds=5),expires_at=now+timedelta(seconds=90))


def test_pool_derivation_matches_independently_recorded_native_fixture():
    native=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    assert all(canonical_pool(m['mint'])==m['pool'] for m in native['markets'])


def payload(request):
    params=request.parameters()
    denominator=10000-request.slippage_bps
    output=max(100,(request.minimum_output*10000+denominator-1)//denominator)
    minimum=max(request.minimum_output,output*denominator//10000)
    ix={'programId':AMM,'accounts':[{'pubkey':request.wallet,'isSigner':True,'isWritable':True},
        {'pubkey':request.pool,'isSigner':False,'isWritable':True}],
        'data':base64.b64encode(b'quarantined synthetic instruction').decode()}
    return {'inputMint':params['inputMint'],'outputMint':params['outputMint'],
        'inAmount':str(request.amount),'outAmount':str(output),'otherAmountThreshold':str(minimum),
        'swapMode':'ExactIn','slippageBps':request.slippage_bps,'transactionVersion':0,
        'routePlan':[{'bps':10000,'percent':100,'swapInfo':{
            'ammKey':request.pool,'label':'PumpSwap','inputMint':params['inputMint'],
            'outputMint':params['outputMint'],'inAmount':str(request.amount),'outAmount':str(output)}}],
        'computeBudgetInstructions':[],'setupInstructions':[],'swapInstruction':ix,
        'cleanupInstruction':None,'otherInstructions':[],'tipInstruction':None,
        'addressesByLookupTableAddress':{},
        'blockhashWithMetadata':{'blockhash':list(range(32)),'lastValidBlockHeight':12345,
            'fetchedAt':{'secs_since_epoch':1,'nanos_since_epoch':0}}}


@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.asyncio
async def test_exact_unsigned_build_attempt_is_bound_to_order_and_never_authorizes_execution(side):
    request=order(side);body=payload(request);calls=[]
    def respond(http):
        calls.append(http)
        assert str(http.url).split('?',1)[0]==ENDPOINT and http.method=='GET'
        assert dict(http.url.params)==request.parameters()
        assert http.headers['x-api-key']=='fixture-secret' and 'fixture-secret' not in str(http.url)
        assert 'tipAmount' not in http.url.params and 'swapMode' not in http.url.params
        return httpx.Response(200,json=body)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        evidence=await build_once(request,SecretStr('fixture-secret'),client)
    assert len(calls)==1 and evidence.order_hash==request.digest
    assert evidence.request_started_at<=evidence.received_at<request.expires_at
    assert 0<=evidence.elapsed_microseconds<=10000000
    assert evidence.build.routePlan[0].swapInfo.ammKey==request.pool
    assert evidence.build.inAmount==str(request.amount)
    assert evidence.response_sha256==hashlib.sha256(json.dumps(body,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    assert not evidence.fill_authorized and not evidence.signing_authorized
    assert not evidence.instructions_validated and not evidence.simulation_verified
    assert 'fixture-secret' not in evidence.model_dump_json()
    assert 'label' not in evidence.model_dump_json() and 'fetchedAt' not in evidence.model_dump_json()
    assert len(evidence.digest)==64


@pytest.mark.parametrize('change',[
    {'amount':True},{'amount':0},{'amount':2**64},{'amount':'12'},{'minimum_output':0},
    {'slippage_bps':101},{'side':'short'},{'pool':SOL},{'mint':USDC},{'source_hash':'G'*64},
    {'wallet':'https://bad.example/key'},{'operation_id':'arbitrary'},
    {'decision_at':datetime.now()},{'not_before':datetime.now(timezone.utc)+timedelta(days=1)},
    {'expires_at':'outside_original_window'}])
def test_invalid_order_and_clock_inputs_fail_before_network(change):
    request=order()
    if change.get('expires_at')=='outside_original_window':
        change={'expires_at':request.decision_at+timedelta(seconds=121)}
    with pytest.raises(ValidationError):BuildOrder.model_validate(request.model_dump()|change)


def mutate(body,path,value):
    keys=path.split('.')
    for key in keys[:-1]:body=body[int(key)] if isinstance(body,list) else body[key]
    body[keys[-1]]=value


@pytest.mark.parametrize('path,value',[
    ('inputMint',USDC),('outputMint',SOL),('inAmount','1234568'),('inAmount','01234567'),
    ('outAmount','0'),('outAmount',100),('outAmount',str(2**64)),
    ('otherAmountThreshold','98'),('otherAmountThreshold','101'),
    ('swapMode','ExactOut'),('slippageBps',99),('slippageBps',True),
    ('transactionVersion',1),('transactionVersion',False),
    ('routePlan.0.bps',5000),('routePlan.0.bps',True),('routePlan.0.percent',50),
    ('routePlan.0.swapInfo.ammKey',SOL),('routePlan.0.swapInfo.inputMint',USDC),
    ('routePlan.0.swapInfo.inAmount','1'),('routePlan.0.swapInfo.outAmount','99'),
    ('swapInstruction.programId','unknown'),('swapInstruction.accounts.0.isSigner','true'),
    ('swapInstruction.accounts.0.pubkey',SOL),('swapInstruction.data','!!!'),
    ('blockhashWithMetadata.blockhash',[False]*32),('blockhashWithMetadata.blockhash',[1]*31),
    ('blockhashWithMetadata.lastValidBlockHeight',0),('platformFee',{'feeBps':1}),
    ('tipInstruction',{'untrusted':'tip'})])
def test_binding_amount_route_and_instruction_tampering_is_rejected(path,value):
    request=order();body=payload(request);mutate(body,path,value)
    with pytest.raises(BuildError,match='invalid_build_contract'):parse_build(body,request)


def test_empty_multileg_and_oversized_instruction_or_lookup_sets_are_rejected():
    request=order()
    for path,value in [
        ('routePlan',[]),('routePlan',[payload(request)['routePlan'][0]]*2),
        ('swapInstruction.data',base64.b64encode(bytes(16385)).decode()),
        ('swapInstruction.accounts',payload(request)['swapInstruction']['accounts']*33),
        ('setupInstructions',[payload(request)['swapInstruction']]*9),
        ('addressesByLookupTableAddress',{str(Pubkey.new_unique()):[] for _ in range(9)}),
        ('addressesByLookupTableAddress',{SOL:[USDC]*257})]:
        body=payload(request);mutate(body,path,value)
        with pytest.raises(BuildError):parse_build(body,request)
    with pytest.raises(BuildError):parse_build(None,request)
    body=payload(request);body.pop('cleanupInstruction')
    with pytest.raises(BuildError):parse_build(body,request)


@pytest.mark.parametrize('status,retryable',[(400,False),(401,False),(403,False),(404,False),(429,True),(503,True),(302,False)])
@pytest.mark.asyncio
async def test_http_errors_are_sanitized_and_never_retried_or_redirected(status,retryable):
    calls=[]
    def respond(request):
        calls.append(request)
        return httpx.Response(status,headers={'Location':'https://attacker.invalid','Retry-After':'2'},text='secret fixture-secret')
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond),follow_redirects=True) as client:
        with pytest.raises(BuildError) as caught:await build_once(order(),SecretStr('fixture-secret'),client)
    assert caught.value.retryable==retryable and caught.value.retry_after_seconds==2
    assert caught.value.code=='build_http_'+str(status) and 'secret' not in str(caught.value)
    assert len(calls)==1


@pytest.mark.asyncio
async def test_transport_failure_is_unknown_attempt_not_a_fill_and_is_sanitized():
    def respond(request):raise httpx.ReadTimeout('fixture-secret https://example.invalid/key')
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(BuildError,match='build_transport_failure') as caught:
            await build_once(order(),SecretStr('fixture-secret'),client)
    assert caught.value.retryable and 'fixture-secret' not in str(caught.value)


@pytest.mark.asyncio
async def test_expired_future_and_forged_copied_orders_and_missing_key_never_call_provider():
    calls=[]
    def respond(request):calls.append(request);return httpx.Response(500)
    request=order()
    expired=BuildOrder.model_validate(request.model_dump()|{'decision_at':request.decision_at-timedelta(minutes=3),
        'not_before':request.not_before-timedelta(minutes=3),'expires_at':request.expires_at-timedelta(minutes=3)})
    future=BuildOrder.model_validate(request.model_dump()|{'not_before':request.expires_at-timedelta(seconds=1)})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for value,key in [(expired,SecretStr('key')),(future,SecretStr('key')),
            (request.model_copy(update={'amount':True}),SecretStr('key')),(request,SecretStr(''))]:
            with pytest.raises(BuildError):await build_once(value,key,client)
    assert calls==[]


class Chunks(httpx.AsyncByteStream):
    def __init__(self,chunks):self.chunks=chunks;self.closed=False
    async def __aiter__(self):
        for value in self.chunks:yield value
    async def aclose(self):self.closed=True


@pytest.mark.parametrize('headers,chunks,code',[
    ({'Content-Encoding':'gzip'},[b'compressed'],'encoded_build_response'),
    ({'Content-Type':'text/html'},[b'secret'],'non_json_build_response'),
    ({'Content-Length':str(MAX_RESPONSE_BYTES+1)},[], 'oversized_build_response'),
    ({'Content-Length':'-1'},[], 'oversized_build_response'),
    ({'Content-Length':'1'},[b'{}'],'build_length_mismatch'),
    ({},[b'x'*MAX_RESPONSE_BYTES,b'x'],'oversized_build_response'),
    ({},[b'{"inAmount":"1","inAmount":"2"}'],'invalid_build_json'),
    ({},[b'{"n":NaN}'],'invalid_build_json'),
    ({},[b'not JSON'],'invalid_build_json'),
    ({},[b'[]'],'invalid_build_contract')])
@pytest.mark.asyncio
async def test_untrusted_stream_bounded_closed_and_malformed_data_rejected(headers,chunks,code):
    stream=Chunks(chunks)
    def respond(_):return httpx.Response(200,headers={'Content-Type':'application/json'}|headers,stream=stream)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(BuildError,match=code):await build_once(order(),SecretStr('key'),client)
    assert stream.closed


def test_retry_after_preserves_provider_backoff_and_does_not_turn_invalid_values_into_immediate_retry():
    now=datetime(2026,10,21,0,tzinfo=timezone.utc)
    assert retry_after('Wed, 21 Oct 2026 00:00:20 GMT',now)==20
    assert retry_after('120',now)==120 and retry_after('121',now)==121
    for value in ('-1','nan','inf','bad',None,'9'*400):assert retry_after(value,now) is None


@pytest.mark.parametrize('backoff',['180','invalid','9'*400])
@pytest.mark.asyncio
async def test_backoff_beyond_original_window_or_unknown_disables_retry(backoff):
    def respond(_):return httpx.Response(429,headers={'Retry-After':backoff})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(BuildError) as caught:await build_once(order(),SecretStr('key'),client)
    assert not caught.value.retryable


@pytest.mark.asyncio
async def test_stream_that_does_not_finish_before_order_deadline_is_closed_and_cannot_fill():
    class Delayed(Chunks):
        async def __aiter__(self):
            await asyncio.sleep(1)
            yield b'{}'
    stream=Delayed([]);request=order();now=datetime.now(timezone.utc)
    request=BuildOrder.model_validate(request.model_dump()|{'expires_at':now+timedelta(milliseconds=20)})
    def respond(_):return httpx.Response(200,headers={'Content-Type':'application/json'},stream=stream)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(BuildError,match='build_transport_failure'):
            await build_once(request,SecretStr('key'),client)
    assert stream.closed


@pytest.mark.asyncio
async def test_cancellation_closes_stream_and_propagates_without_retry():
    started=asyncio.Event()
    class Waiting(Chunks):
        async def __aiter__(self):
            started.set();await asyncio.Event().wait()
            yield b'{}'
    stream=Waiting([])
    def respond(_):return httpx.Response(200,headers={'Content-Type':'application/json'},stream=stream)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        task=asyncio.create_task(build_once(order(),SecretStr('key'),client))
        await asyncio.wait_for(started.wait(),1);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    assert stream.closed
