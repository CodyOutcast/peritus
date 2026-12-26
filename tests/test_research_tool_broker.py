import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import struct
import tempfile
import uuid

import psycopg
import pytest

from peritus.db import make_pool
from peritus.research import registry,tools,tool_broker,tool_wire as wire
from peritus.research.files import canonical
from peritus.research.tool_client import ToolClient,ToolUnavailable
from test_research_tools import registration
from test_capture_boundary import ROLE,install_grants


@pytest.fixture
def address():
    # Linux pathname sockets have a 108-byte bound; pytest's descriptive
    # per-test directories can exceed it. This directory is private, not data.
    with tempfile.TemporaryDirectory(prefix='peritus-tools-') as root:
        yield Path(root)/'research.sock'


def result(action):
    return {'action':action,'data':{'scope':'test_only'},'trading_authorized':False,'qualification_eligible':False}


async def raw_exchange(path,data):
    reader,writer=await asyncio.open_unix_connection(path)
    try:
        writer.write(data);writer.write_eof();await writer.drain()
        async with asyncio.timeout(2):return await reader.read()
    finally:await wire.close(writer)


@pytest.mark.asyncio
async def test_actual_local_socket_checks_kernel_peer_and_exchanges_one_typed_request(address,monkeypatch):
    called=[]
    async def call(pool,settings,identity,payload,**scope):
        called.append((identity,payload));return result(payload['action'])
    monkeypatch.setattr(tools,'call',call)
    identity=uuid.uuid4()
    async with tool_broker.endpoint(None,None,address,os.getuid()):
        client=ToolClient(address,os.getuid())
        reply=await client.call(identity,{'action':'search_catalog','limit':2})
        assert reply['status']=='completed' and reply['call_id']==str(identity)
        assert called==[(identity,{'action':'search_catalog','query':'','limit':2})]
        assert address.stat().st_mode&0o777==0o660
    assert not address.exists()


@pytest.mark.asyncio
async def test_nonmatching_real_peer_uid_is_closed_before_tool_execution(address,monkeypatch):
    async def forbidden(*args):raise AssertionError('Unauthenticated peer reached the coordinator')
    monkeypatch.setattr(tools,'call',forbidden)
    async with tool_broker.endpoint(None,None,address,os.getuid()+1):
        with pytest.raises(ToolUnavailable):await ToolClient(address,os.getuid()).call(uuid.uuid4(),{'action':'search_catalog'})


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['peer','owner','unsafe_parent','symlink','authority','call_id'])
async def test_client_rejects_wrong_endpoint_or_reply_without_exposing_data(address,monkeypatch,fault):
    async def call(pool,settings,identity,payload,**scope):
        value=result(payload['action'])
        if fault=='authority':value['qualification_eligible']=True
        return value
    monkeypatch.setattr(tools,'call',call)
    async with tool_broker.endpoint(None,None,address,os.getuid()):
        client=ToolClient(address,os.getuid())
        if fault=='owner':client=ToolClient(address,os.getuid()+1)
        if fault=='unsafe_parent':address.parent.chmod(0o770)
        if fault=='symlink':
            original=address;address=address.parent/'alias.sock';address.symlink_to(original)
            client=ToolClient(address,os.getuid())
        if fault=='peer':
            original_peer=wire.peer_uid
            # Server's real peer still matches. Alter only the client read.
            def wrong_server(writer):
                uid=original_peer(writer)
                return uid+1 if writer.get_extra_info('peername') else uid
            monkeypatch.setattr(wire,'peer_uid',wrong_server)
        if fault=='call_id':
            original_write=wire.write
            async def altered(writer,value,limit,timeout=5):
                if 'status' in value:value=value|{'call_id':str(uuid.uuid4())}
                await original_write(writer,value,limit,timeout)
            monkeypatch.setattr(wire,'write',altered)
        with pytest.raises(ToolUnavailable):await client.call(uuid.uuid4(),{'action':'search_catalog'})


@pytest.mark.asyncio
@pytest.mark.parametrize('data',[
    struct.pack('!I',wire.REQUEST_LIMIT+1),struct.pack('!I',0),struct.pack('!I',5)+b'{}',
    struct.pack('!I',2)+b'\xff\xff',struct.pack('!I',13)+b'{"a":1,"a":2}',
    struct.pack('!I',2)+b'{}trailing',
    # A valid identity cannot make an unsupported action executable.
    canonical({'call_id':str(uuid.uuid4()),'request':{'action':'sql','query':'SELECT * FROM snapshot_round'}}),
])
async def test_malformed_truncated_oversized_or_pipelined_frames_never_execute(address,monkeypatch,data):
    async def forbidden(*args):raise AssertionError('Invalid wire input reached tool execution')
    monkeypatch.setattr(tools,'call',forbidden)
    if data.startswith(b'{'):data=struct.pack('!I',len(data))+data
    async with tool_broker.endpoint(None,None,address,os.getuid()):
        assert await raw_exchange(address,data)==b''


@pytest.mark.asyncio
async def test_one_active_tool_and_bounded_connection_count(address,monkeypatch):
    entered=asyncio.Event();release=asyncio.Event();calls=[]
    async def call(pool,settings,identity,payload,**scope):
        calls.append(identity);entered.set();await release.wait();return result(payload['action'])
    monkeypatch.setattr(tools,'call',call)
    async with tool_broker.endpoint(None,None,address,os.getuid()) as broker:
        client=ToolClient(address,os.getuid());identity=uuid.uuid4()
        first=asyncio.create_task(client.call(identity,{'action':'search_catalog'}))
        await asyncio.wait_for(entered.wait(),2)
        busy=await client.call(uuid.uuid4(),{'action':'search_catalog'})
        assert busy['status']=='busy' and busy['code']=='tool_busy' and calls==[identity]
        release.set();assert (await first)['status']=='completed'
        async with asyncio.timeout(2):
            while broker.tasks:await asyncio.sleep(.001)
        monkeypatch.setattr(tool_broker,'MAX_CONNECTIONS',2)
        waiting=[]
        try:
            for _ in range(2):waiting.append(await asyncio.open_unix_connection(address))
            async with asyncio.timeout(2):
                while len(broker.tasks)<2:await asyncio.sleep(.001)
            with pytest.raises(ToolUnavailable):await client.call(uuid.uuid4(),{'action':'search_catalog'})
        finally:
            for _,writer in waiting:await wire.close(writer)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['directory_mode','existing_file','existing_socket','symlink'])
async def test_broker_never_replaces_existing_or_unsafe_endpoints(address,fault):
    if fault=='directory_mode':address.parent.chmod(0o777)
    elif fault=='existing_file':address.write_text('Retain this existing file')
    elif fault=='symlink':address.symlink_to(address.parent/'missing')
    if fault=='existing_socket':
        async with tool_broker.endpoint(None,None,address,os.getuid()):
            with pytest.raises(wire.WireError):
                async with tool_broker.endpoint(None,None,address,os.getuid()):pass
            assert address.exists()
    else:
        with pytest.raises(wire.WireError):
            async with tool_broker.endpoint(None,None,address,os.getuid()):pass
        if fault=='existing_file':assert address.read_text()=='Retain this existing file'
        if fault=='symlink':assert address.is_symlink()


@pytest.mark.asyncio
async def test_broker_redacts_internal_errors_and_client_retains_same_operation_identity(address,monkeypatch):
    async def call(*args):raise RuntimeError('private path and database text must not cross the broker')
    monkeypatch.setattr(tools,'call',call)
    async with tool_broker.endpoint(None,None,address,os.getuid()):
        identity=uuid.uuid4();reply=await ToolClient(address,os.getuid()).call(identity,{'action':'search_catalog'})
        assert reply=={'version':wire.VERSION,'call_id':str(identity),'status':'unavailable','result':None,'code':'tool_unavailable'}


@pytest.mark.asyncio
async def test_lost_reply_after_commit_and_broker_restart_reuses_one_registered_effect(settings,address,monkeypatch):
    from test_experiment_proposals import original_card,request
    from test_private_evaluation import local_settings
    from peritus.research import discovery
    settings=local_settings(settings)
    identity=uuid.uuid4();client=ToolClient(address,os.getuid());original=wire.write
    async def lost(writer,value,limit,timeout=5):
        if value.get('status')=='completed':raise ConnectionResetError('Simulated reply loss after transaction commit')
        await original(writer,value,limit,timeout)
    async with make_pool(settings.database_dsn) as pool:
        note,memory=await original_card(pool,settings);payload=request(note,memory)
        async with pool.connection() as conn:before=(await (await conn.execute('SELECT count(*) AS n FROM research_tool_call')).fetchone())['n']
        with monkeypatch.context() as patch:
            patch.setattr(wire,'write',lost)
            async with tool_broker.endpoint(pool,settings,address,os.getuid()):
                with pytest.raises(ToolUnavailable):await client.call(identity,payload)
        def forbidden(*args,**kwargs):raise AssertionError('Committed grounded proposal cannot be repeated')
        monkeypatch.setattr(discovery,'propose',forbidden)
        async with tool_broker.endpoint(pool,settings,address,os.getuid()):
            reply=await client.call(identity,payload)
            assert reply['status']=='completed' and not reply['result']['qualification_eligible']
            changed=await client.call(identity,payload|{'unresolved_question':'Changed question cannot replace an already committed original opportunity.'})
            assert changed['status']=='rejected' and changed['result'] is None
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_tool_call')).fetchone())['n']==before+1
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_shutdown_rolls_back_uncommitted_effect_then_same_note_id_can_resume_once(settings,address,monkeypatch):
    original=tools.execute;entered=asyncio.Event();client=ToolClient(address,os.getuid())
    async with make_pool(settings.database_dsn) as pool:
        candidate=(await tools.call(pool,settings,uuid.uuid4(),registration()))['data']
        payload={'action':'record_note','idea_id':candidate['idea_id'],'kind':'limitation',
            'text':'Shutdown before receipt publication cannot commit a partial note.'}
        identity=uuid.uuid4()
        async def interrupted(*args,**kwargs):
            value=await original(*args,**kwargs);entered.set();await asyncio.Event().wait();return value
        with monkeypatch.context() as patch:
            patch.setattr(tools,'execute',interrupted)
            async with tool_broker.endpoint(pool,settings,address,os.getuid()):
                pending=asyncio.create_task(client.call(identity,payload))
                await asyncio.wait_for(entered.wait(),2)
            with pytest.raises(ToolUnavailable):await pending
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_note')).fetchone())['n']==0
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_tool_call WHERE id=%s',(identity,))).fetchone())['n']==0
        async with tool_broker.endpoint(pool,settings,address,os.getuid()):
            first=await client.call(identity,payload)
            assert first==await client.call(identity,payload) and first['status']=='completed'
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_note')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_broker_works_with_actual_evaluator_grants_without_table_owner_privileges(settings,address):
    from test_experiment_proposals import original_card,request
    from test_private_evaluation import local_settings
    settings=local_settings(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,'peritus_evaluator')
    async with make_pool(settings.database_dsn) as pool:
        candidate=(await tools.call(pool,settings,uuid.uuid4(),registration()))['data']
        hypothesis,memory=await original_card(pool,settings)
        class EvaluatorPool:
            @asynccontextmanager
            async def connection(self):
                async with pool.connection() as conn:
                    await conn.execute(f'SET LOCAL ROLE {ROLE}')
                    yield conn
        async with tool_broker.endpoint(EvaluatorPool(),settings,address,os.getuid()):
            client=ToolClient(address,os.getuid())
            registered=await client.call(uuid.uuid4(),registration())
            assert registered['status']=='rejected'
            note=await client.call(uuid.uuid4(),{'action':'record_note','idea_id':candidate['idea_id'],
                'kind':'hypothesis','text':'This is an untrusted note inserted under the real evaluator grant recipe.'})
            assert note['status']=='completed'
            queued=await client.call(uuid.uuid4(),{'action':'submit_run','variant_id':candidate['variant_id'],
                'batch_id':candidate['batch_id']})
            assert queued['status']=='rejected'
            proposed=await client.call(uuid.uuid4(),request(hypothesis,memory))
            assert proposed['status']=='completed' and not proposed['result']['data']['compute_admitted']


@pytest.mark.asyncio
async def test_context_overflow_discloses_size_only(address,monkeypatch):
    async def oversized(*args,**kwargs):
        raise tools.ContextTooLarge(48188)
    monkeypatch.setattr(tools,'call',oversized)
    async with tool_broker.endpoint(None,None,address,os.getuid()):
        reply=await ToolClient(address,os.getuid()).call(uuid.uuid4(),{'action':'read_research_context'})
    assert reply['status']=='rejected' and reply['result'] is None
    assert reply['code']=='context_too_large' and reply['result_bytes']==48188
    with pytest.raises(ValueError):
        wire.Reply.model_validate_json(canonical(reply|{'status':'busy','code':'tool_busy'}),strict=True)
