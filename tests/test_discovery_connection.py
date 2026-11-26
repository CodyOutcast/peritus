from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from peritus.data.discovery_connection import failure


@pytest.mark.parametrize('status,category', [(429,'rate_limited'),(403,'access_rejected'),
    (503,'provider_http_error'),(400,'handshake_rejected')])
def test_diagnostics_retain_only_explicit_public_fields(status,category):
    error=ValueError('SECRET URL and response body')
    error.response=SimpleNamespace(status_code=status,headers={'Retry-After':'120','Authorization':'SECRET'})
    result=failure(error,60,.5)
    assert result['error_category']==category and result['http_status']==status
    assert result['retry_seconds']==(120.5 if status in (429,503) else 60.5)
    assert 'SECRET' not in json.dumps(result)
    assert result['failure_origin']=='unconfirmed'


def test_network_and_close_codes_do_not_retain_untrusted_reasons():
    result=failure(ConnectionRefusedError(111,'SECRET'),1,0)
    assert result['network_errno']==111 and result['error_category']=='connection_refused'
    error=ValueError('SECRET');error.rcvd=SimpleNamespace(code=1013,reason='SECRET')
    assert failure(error,4)['websocket_close_code']==1013


@pytest.mark.parametrize('value', ['secret', '-1', '999999999999999999999999999999999999999999999999', 'Fri, 27 Nov 2026 00:00:00 GMT'])
def test_retry_after_is_bounded_and_never_exposes_its_raw_value(value):
    error=ValueError();error.response=SimpleNamespace(status_code=429,headers={'Retry-After':value})
    result=failure(error,8,now=datetime(2026,11,25,tzinfo=timezone.utc))
    assert 8<=result['retry_seconds']<=86401
    assert value not in json.dumps(result)
