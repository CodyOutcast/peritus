"""Actual local peer framing and isolated SQL grants, no installed key/service."""
import os
from pathlib import Path
import re
import struct
import uuid

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from peritus.operations import signer
from peritus.execution.signer_client import SignerClient,SignerUnavailable
from peritus.execution.targets import TargetStore
from peritus.research.files import canonical
from test_research_tool_broker import address,raw_exchange
from test_capture_boundary import ROLE
from test_execution_targets import active_fixture


def request(**changes):
    return {'version':'execution_signer_v1','action':'sign','event_id':str(uuid.uuid4()),
        'intent_id':str(uuid.uuid4()),'final_id':str(uuid.uuid4())}|changes


@pytest.mark.asyncio
async def test_kernel_authenticated_ids_only_signer_endpoint_and_client(address):
    calls=[]
    class Store:
        def sign(self,intent,final,event):
            calls.append((intent,final,event))
            return {'event_id':str(event),'wire':{'public_fixture':'no_actual_bytes'},'submission_authorized':False,'trading_authorized':False}
    value=request()
    async with signer.endpoint(None,address,os.getuid(),Store()):
        result=await SignerClient(os.getuid(),address).call(value)
        assert result['status']=='completed' and result['result']['event_id']==value['event_id']
        assert calls==[(uuid.UUID(value['intent_id']),uuid.UUID(value['final_id']),uuid.UUID(value['event_id']))]
    assert not address.exists()


@pytest.mark.asyncio
async def test_unapproved_real_peer_and_impersonated_server_never_reach_signer(address):
    class Store:
        def sign(self,*args):raise AssertionError('Unapproved peer reached private signing')
    async with signer.endpoint(None,address,os.getuid()+1,Store()):
        with pytest.raises(SignerUnavailable):await SignerClient(os.getuid(),address).call(request())
    async with signer.endpoint(None,address,os.getuid(),Store()):
        with pytest.raises(SignerUnavailable):await SignerClient(os.getuid()+1,address).call(request())


@pytest.mark.asyncio
@pytest.mark.parametrize('extra',[{'key_path':'/etc/private-key'},{'transactionBase64':'AQ=='},{'risk_passed':True},
    {'database_dsn':'private'},{'action':'execute_sql','sql':'SELECT 1'}])
async def test_socket_cannot_supply_keys_messages_authority_or_database_routes(address,extra):
    class Store:
        def sign(self,*args):raise AssertionError('Unsupported caller authority reached signing')
    data=canonical(request(**extra))
    async with signer.endpoint(None,address,os.getuid(),Store()):
        assert await raw_exchange(address,struct.pack('!I',len(data))+data)==b''


@pytest.mark.asyncio
async def test_rejected_and_uncertain_failures_disclose_no_arbitrary_error_text(address):
    class Store:
        def sign(self,*args):raise ValueError('private-key-path and raw-provider-packet must stay local')
    async with signer.endpoint(None,address,os.getuid(),Store()):
        result=await SignerClient(os.getuid(),address).call(request());assert result=={
            'version':'execution_signer_v1','status':'rejected','result':None}


def install_signer_grants(conn):
    assert conn.info.dbname=='peritus_test'
    source=Path('deploy/signer-permissions.sql').read_text()
    conn.execute(re.sub(r'\bperitus_signer\b',ROLE,source),prepare=False)


@pytest.mark.asyncio
async def test_actual_signer_recipe_allows_original_target_checks_but_not_owner_or_model_power(settings,monkeypatch,address):
    settings,_,release,decision=await active_fixture(settings,monkeypatch,native=True)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(f'GRANT SELECT,INSERT ON llm_request TO {ROLE}')
        conn.execute(f'GRANT UPDATE(authorized_capital) ON control TO {ROLE}')
        install_signer_grants(conn)
    configured=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    class NoKey:
        def sign(self,*args):raise AssertionError('A target request cannot reach crypto/key access')
    async with signer.endpoint(configured,address,os.getuid(),NoKey()):
        reply=await SignerClient(os.getuid(),address).call({'version':'execution_signer_v1','action':'record_target',
            'release_id':str(release),'decision_at':decision.isoformat()})
        assert reply['status']=='completed',reply
        result=reply['result']
    assert result['state']=='skipped' and not result['signing_authorized']
    with psycopg.connect(configured.database_dsn) as conn:
        assert conn.execute('SELECT current_user').fetchone()==(ROLE,)
        for sql in ('SELECT * FROM llm_request','UPDATE control SET authorized_capital=authorized_capital',
            'UPDATE execution_intent SET intent=intent','UPDATE execution_risk_book SET manifest=manifest',
            'INSERT INTO execution_control_event DEFAULT VALUES','INSERT INTO execution_semantics_review DEFAULT VALUES',
            'INSERT INTO execution_wallet_event DEFAULT VALUES','INSERT INTO research_run_job DEFAULT VALUES'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)


def test_fixed_service_is_separate_disabled_private_and_uses_existing_framing():
    unit=Path('deploy/peritus-signer.service').read_text();install=Path('deploy/install.sh').read_text()
    assert 'PrivateNetwork=true' in unit and 'RestrictAddressFamilies=AF_UNIX' in unit
    assert 'User=peritus_signer' in unit and 'Group=peritus_executor' in unit and 'LimitCORE=0' in unit
    assert '[Install]' not in unit and 'ConditionPathExists=/etc/peritus/funded-services-approved' in unit
    assert 'signer-permissions.sql' not in install
