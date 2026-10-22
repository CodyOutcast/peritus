from datetime import datetime,timedelta,timezone
import asyncio
from decimal import Decimal
from email.utils import format_datetime
import json

import httpx
import pytest

from peritus.research import model_protocol
from peritus.research.llm import request_body,LLMError,verify_release
from peritus.settings import load_settings
from test_jupiter_build import Chunks
from test_providers import MESSAGES


@pytest.mark.parametrize('raw',[b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":Infinity}',b'{"x":1e999}',
    b'[]',b'{"x":"\\u0000"}',b'{"x":"\\ud800"}',b'\xff',b'{"x":'+b'['*66+b'0'+b']'*66+b'}'])
def test_noncanonical_ambiguous_or_unbounded_json_cannot_become_a_model_or_usage_object(raw):
    with pytest.raises(model_protocol.ProtocolError):model_protocol.json_object(raw)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['redirect','encoding','advertised_bound','stream_bound','negative_length','wrong_length','invalid_length'])
async def test_stream_bounds_close_provider_response_and_never_follow_redirects_or_decompress(fault):
    stream=Chunks([b'{}']);headers={};status=200;calls=[]
    if fault=='redirect':status=307;headers={'Location':'https://foreign.invalid/exfiltrate'}
    if fault=='encoding':headers={'Content-Encoding':'gzip'}
    if fault=='advertised_bound':headers={'Content-Length':str(model_protocol.MAX_RESPONSE_BYTES+1)}
    if fault=='stream_bound':stream=Chunks([b'x'*model_protocol.MAX_RESPONSE_BYTES,b'x'])
    if fault=='negative_length':headers={'Content-Length':'-1'}
    if fault=='invalid_length':headers={'Content-Length':'NaN'}
    if fault=='wrong_length':headers={'Content-Length':'3'}
    def respond(http):calls.append(http);return httpx.Response(status,headers=headers,stream=stream)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond),follow_redirects=True) as client:
        with pytest.raises(model_protocol.ProtocolError):
            await model_protocol.request(client,'POST','https://api.deepseek.com/chat/completions',
                headers={'Authorization':'Bearer fixture-only'},body={})
    assert stream.closed and len(calls)==1
    assert calls[0].headers['accept-encoding']=='identity'


@pytest.mark.asyncio
async def test_error_body_is_not_read_or_retained_and_retry_after_remains_bounded():
    class Unread(Chunks):
        async def __aiter__(self):raise AssertionError('Error body must not be read');yield b''
    stream=Unread([])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda http:httpx.Response(429,
        headers={'Retry-After':'120'},stream=stream))) as client:
        response=await model_protocol.request(client,'POST','https://api.deepseek.com/chat/completions',body={})
    assert response.status_code==429 and response.raw==b'' and stream.closed
    assert model_protocol.retry_delay(response.retry_after,1)==120
    with pytest.raises(model_protocol.ProtocolError):model_protocol.retry_delay('86401',1)
    now=datetime.now(timezone.utc).replace(microsecond=0)
    assert model_protocol.retry_delay(format_datetime(now+timedelta(seconds=25)),0,now=now)==25
    for value in ('NaN','Infinity','-1','0.5','malformed'):
        assert model_protocol.retry_delay(value,1)==2


@pytest.mark.parametrize('usage',[{'estimated_cost':'NaN'},{'estimated_cost':True},{'estimated_cost':{}},
    {'estimated_cost':'-1'},{'estimated_cost':'1e-999999999'},{'prompt_tokens':True,'completion_tokens':2},
    {'prompt_tokens':1e9,'completion_tokens':2},'arbitrary provider instructions',None])
def test_invalid_or_absent_billing_never_zeroes_paid_reservation_or_retains_arbitrary_text(usage):
    settings=load_settings();out,cost=model_protocol.accounting({'usage':usage},settings.policy['llm'])
    assert cost is None and out['cost_basis'].startswith('reservation_retained')
    assert 'arbitrary provider instructions' not in json.dumps(out)


def test_usage_whitelist_preserves_known_integer_costs_without_model_reasoning_or_extra_provider_text():
    settings=load_settings()
    out,cost=model_protocol.accounting({'usage':{'prompt_tokens':10,'completion_tokens':5,
        'untrusted':'do something','reasoning_content':'private hidden chain'}},settings.policy['llm'])
    assert cost==Decimal('.000025') and out['prompt_tokens']==10
    assert set(out)=={'prompt_tokens','completion_tokens','cost_basis'}
    out,cost=model_protocol.accounting({'usage':{'estimated_cost':'.004'}},settings.policy['llm'])
    assert cost==Decimal('.004') and out['cost_basis']=='provider_estimate'


@pytest.mark.parametrize('maximum',[True,False,0,-1,1.5,'100'])
def test_invalid_token_limits_fail_locally_before_paid_reservation(maximum):
    with pytest.raises(LLMError):request_body(load_settings(),'deepinfra','routine',MESSAGES,max_tokens=maximum)


@pytest.mark.asyncio
async def test_release_metadata_uses_same_stream_bound_without_paid_authorization():
    settings=load_settings();stream=Chunks([b'{}']);seen=[]
    def respond(http):
        seen.append(http);return httpx.Response(200,headers={'Content-Length':str(model_protocol.MAX_RESPONSE_BYTES+1)},stream=stream)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(model_protocol.ProtocolError):await verify_release(client,'deepinfra',settings)
    assert stream.closed and len(seen)==1 and 'authorization' not in seen[0].headers


@pytest.mark.asyncio
async def test_total_deadline_closes_a_stalled_stream_without_returning_partial_json(monkeypatch):
    original=asyncio.timeout
    monkeypatch.setattr(model_protocol.asyncio,'timeout',lambda _:original(.02))
    class Stalled(Chunks):
        async def __aiter__(self):yield b'{';await asyncio.Event().wait()
    stream=Stalled([])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200,stream=stream))) as client:
        with pytest.raises(model_protocol.TransportError):
            await model_protocol.request(client,'GET','https://api-docs.deepseek.com/updates/')
    assert stream.closed


def test_release_text_excludes_script_payloads_and_handles_unmatched_markup_as_bounded_text():
    text=model_protocol.release_text(b'<script>DeepSeek-V4.2-Flash-1101</script><h2>DeepSeek-V4.1-Flash-1017</h2>')
    assert 'V4.2' not in text and 'DeepSeek-V4.1-Flash-1017' in text
    assert len(model_protocol.release_text(b'<'*8192))<=2*8192
