"""Bounded text/JSON transport for the two fixed model routes and releases."""
import asyncio
from dataclasses import dataclass
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from email.utils import parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import json
import math

import httpx

MAX_OUTPUT_TOKENS=65536
POST_TIMEOUT=600
MAX_RESPONSE_BYTES=2*1024**2
MAX_CONTENT_BYTES=262144
MAX_INPUT_BYTES=65536


class ProtocolError(ValueError):
    pass


class TransportError(RuntimeError):
    pass


def release_text(raw):
    class Text(HTMLParser):
        def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.hidden=0
        def handle_starttag(self,tag,attrs):
            if tag in ('script','style','noscript'):self.hidden+=1
        def handle_endtag(self,tag):
            if tag in ('script','style','noscript'):self.hidden=max(0,self.hidden-1)
        def handle_data(self,data):
            if not self.hidden:self.parts.append(data)
    try:
        parser=Text();parser.feed(raw.decode('utf-8'));parser.close()
        return ' '.join(parser.parts)
    except (ValueError,UnicodeError,RecursionError):raise ProtocolError('Invalid model release text') from None


def json_object(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ProtocolError('Duplicate JSON key')
            result[key]=value
        return result
    def invalid(_):raise ProtocolError('Nonfinite JSON value')
    try:
        value=json.loads(raw.decode('utf-8') if isinstance(raw,bytes) else raw,
            object_pairs_hook=unique,parse_constant=invalid)
        stack=[(value,0)];nodes=0
        while stack:
            item,depth=stack.pop();nodes+=1
            if depth>64 or nodes>30000:raise ProtocolError('JSON structure exceeds bound')
            if isinstance(item,dict):stack.extend((child,depth+1) for pair in item.items() for child in pair)
            elif isinstance(item,list):stack.extend((child,depth+1) for child in item)
            elif isinstance(item,str):
                if '\x00' in item or len(item.encode('utf-8'))>MAX_RESPONSE_BYTES:raise ProtocolError('Invalid JSON text')
            elif isinstance(item,float) and not math.isfinite(item):raise ProtocolError('Nonfinite JSON number')
        if not isinstance(value,dict):raise ProtocolError('JSON root must be an object')
        return value
    except ProtocolError:raise
    except (ValueError,TypeError,UnicodeError,RecursionError):raise ProtocolError('Invalid JSON response') from None


@dataclass(frozen=True)
class Response:
    status_code:int
    raw:bytes
    retry_after:str

    @property
    def sha256(self):return hashlib.sha256(self.raw).hexdigest()


async def request(client,method,url,*,headers=None,body=None):
    try:
        async with asyncio.timeout(POST_TIMEOUT if method=='POST' else 30):
            async with client.stream(method,url,headers={'Accept-Encoding':'identity',**(headers or {})},
                json=body,follow_redirects=False,timeout=httpx.Timeout(POST_TIMEOUT if method=='POST' else 20,connect=15)) as response:
                # No redirect, credential forwarding or arbitrary error-body retention.
                if 300<=response.status_code<400:raise ProtocolError('Model response redirect refused')
                retry=response.headers.get('Retry-After','')
                if len(retry)>256:retry=''
                if response.status_code!=200:return Response(response.status_code,b'',retry)
                if response.headers.get('Content-Encoding','identity').lower()!='identity':
                    raise ProtocolError('Encoded model response refused')
                length=response.headers.get('Content-Length')
                if length is not None and (not length.isascii() or not length.isdecimal() or int(length)>MAX_RESPONSE_BYTES):
                    raise ProtocolError('Model response exceeds byte bound')
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    if len(raw)+len(chunk)>MAX_RESPONSE_BYTES:raise ProtocolError('Model response exceeds byte bound')
                    raw.extend(chunk)
                if length is not None and int(length)!=len(raw):raise ProtocolError('Model response length mismatch')
                return Response(response.status_code,bytes(raw),retry)
    except ProtocolError:raise
    except (httpx.HTTPError,TimeoutError):raise TransportError('Model transport failed') from None


def retry_delay(value,attempt,*,now=None):
    delay=0
    try:
        if value and value.isascii() and value.isdecimal():delay=int(value)
        elif value:
            at=parsedate_to_datetime(value)
            if at.tzinfo is not None:delay=max(0,(at-(now or datetime.now(timezone.utc))).total_seconds())
    except (ValueError,TypeError,OverflowError):pass
    if delay>86400:raise ProtocolError('Provider retry hint exceeds admitted wait')
    return max(delay,2**attempt)


def accounting(payload,policy):
    raw=payload.get('usage');usage={};cost=None
    if not isinstance(raw,dict):return {'cost_basis':'reservation_retained_missing_usage' if raw is None else 'reservation_retained_invalid_usage'},None
    # Only bounded numerical accounting fields survive; provider text is not notes.
    for key in ('prompt_tokens','completion_tokens','total_tokens','prompt_cache_hit_tokens','prompt_cache_miss_tokens'):
        if type(raw.get(key)) is int and 0<=raw[key]<=2**53-1:usage[key]=raw[key]
    if 'estimated_cost' in raw:
        try:
            value=raw['estimated_cost']
            if isinstance(value,bool) or not isinstance(value,(str,int,float)):raise ValueError()
            cost=Decimal(str(value))
            if (not cost.is_finite() or not 0<=cost<=1000000 or len(cost.as_tuple().digits)>24
                or not -18<=cost.as_tuple().exponent<=6):raise ValueError()
            usage['estimated_cost']=str(cost);usage['cost_basis']='provider_estimate'
        except (ValueError,InvalidOperation):cost=None;usage['cost_basis']='reservation_retained_invalid_usage'
    elif all(key in usage for key in ('prompt_tokens','completion_tokens')):
        cost=(Decimal(usage['prompt_tokens'])*Decimal(str(policy['input_usd_per_million_ceiling']))+
            Decimal(usage['completion_tokens'])*Decimal(str(policy['output_usd_per_million_ceiling'])))/Decimal(1000000)
        usage['cost_basis']='conservative_token_ceiling'
    else:usage['cost_basis']='reservation_retained_missing_usage'
    return usage,cost
