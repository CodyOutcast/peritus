"""Owner-review/execution mechanics with synthetic RPC, ELF-like and effects.

These fixtures are not observed mainnet acceptance, runtime attestations or alpha.
No key, signing, send or real provider invocation occurs.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import threading
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.execution import acceptance,accounts,programs,simulation,compute,transaction
from peritus.execution import quote_operations,probe,program_probe,simulate,final_simulate
from peritus.db import make_pool
from pydantic import SecretStr
from peritus.research.files import canonical
from test_cpi_statements import statement_fixture
from test_account_evidence import FakeRPC
from test_program_deployments import program_fixture
from test_instruction_analysis import LIMITS
from test_rent_observation import rent_account
from test_unsigned_simulation import b58encode
from test_capture_boundary import ROLE,install_grants
from test_instruction_analysis import evidence
from test_finalists import evidence as research_evidence
from test_final_simulation import measured

CONFIG=Path('config')


async def full_fixture(method='buy',*,rule='endpoint_only',source_hash=None,config_hash=None,return_source=False,bank_slot=1000,preserve_order_clock=False,**economic):
    f=await statement_fixture(method,**economic);order,build,_,result,*_=f;core=f[7]
    if source_hash is not None:
        at=datetime.now(timezone.utc)
        changes={'source_hash':source_hash,'config_hash':config_hash}
        if not preserve_order_clock:changes.update(decision_at=at,not_before=at,expires_at=at+timedelta(seconds=90))
        order=order.model_copy(update=changes)
        build=evidence(order,build.build.model_dump(mode='json'))
        core=await accounts.gather(order,build,FakeRPC(dict(zip(core['state']['keys'],core['state']['values'],strict=True)),slot=bank_slot))
    _,_,_,pins,full,_=await program_fixture()
    pins=programs.Review.model_validate(pins.model_dump()|{'reviewed_at':build.request_started_at-timedelta(seconds=2)})
    full_values=dict(zip(full['bank']['keys'],full['bank']['values'],strict=True))
    for i,key in enumerate(core['programs']['keys']):
        value=deepcopy(full_values[key]);value['data'][0]=base64.b64encode(accounts.data(value)[:36]).decode()
        core['programs']['values'][i]=value
    code=await programs.gather(order,build,core,LIMITS,pins,FakeRPC(full_values,slot=bank_slot))
    parent=transaction.prepare(order,build,core,LIMITS)
    assert parent.resolved_accounts==f[2].resolved_accounts
    meta=result['balance_metadata'];raw={'err':None,'unitsConsumed':100000,'loadedAccountsDataSize':40000,
        'accounts':deepcopy(result['post_accounts'])+[rent_account()],
        'innerInstructions':[{'index':g['index'],'instructions':[{'programIdIndex':ix['programIdIndex'],'accounts':ix['accounts'],
            'data':b58encode(base64.b64decode(ix['data_base64'])),'stackHeight':ix['stackHeight']} for ix in g['instructions']]} for g in result['inner_instructions']],
        'fee':int(meta['fee_lamports']),'preBalances':[int(v) for v in meta['pre_lamports']],
        'postBalances':[int(v) for v in meta['post_lamports']],'loadedAddresses':meta['loaded_addresses']}
    for source,key in (('pre_tokens','preTokenBalances'),('post_tokens','postTokenBalances')):
        raw[key]=[{'accountIndex':r['account_index'],'mint':r['mint'],'owner':r['owner'],'programId':r['program'],
            'uiTokenAmount':{'amount':r['amount'],'decimals':r['decimals']}} for r in meta[source]]
    review=acceptance.Review(source_hash=order.source_hash,verifier_hash=acceptance.verifier_identity(CONFIG),
        reviewed_at=build.request_started_at-timedelta(seconds=1),expires_at=build.request_started_at+timedelta(hours=1),
        program_deployments=pins,program_behavior_evidence={k:'1'*64 for k,p in pins.pins.items() if p.kind!='native'},
        runtime=acceptance.Runtime(solana_core='3.1.8',feature_set=123,provider_contract_evidence_hash='2'*64,native_semantics_evidence_hash='3'*64),
        buyback_split_rule=rule,buyback_split_evidence_hash='4'*64 if rule!='endpoint_only' else None)
    class RPC:
        async def call(self,method,params):
            if method=='getVersion':return {'solana-core':'3.1.8','feature-set':123}
            if method=='getBlockHeight':return 100
            if method=='getFeeForMessage':return {'context':{'slot':bank_slot},'value':raw['fee']}
            assert method=='simulateTransaction';return {'context':{'slot':bank_slot},'value':deepcopy(raw)}
    measurement=await simulation.observe(parent,order,build,core,LIMITS,RPC(),50000,config=CONFIG)
    failures={key:value['violations'] for key,value in measurement.items() if isinstance(value,dict) and value.get('violations')}
    assert not failures,failures
    candidate=compute.derive(parent,measurement,order,build,core,LIMITS,config=CONFIG)
    final=await simulation.observe(candidate,order,build,core,LIMITS,RPC(),50000,config=CONFIG,
        compute_source={'parent':parent,'diagnostic':measurement},runtime_review=review)
    answer={'order':order,'build':build,'core':core,'limits':LIMITS,'parent':parent,'measurement':measurement,
        'candidate':candidate,'diagnostic':final,'program_packet':code,'review':review,'config':CONFIG}
    if return_source:
        records=dict(zip(core['state']['keys'],core['state']['values'],strict=True))|full_values
        return answer,raw,records
    return answer


@pytest.mark.asyncio
@pytest.mark.parametrize('method',['buy','sell','buy_exact_quote_in'])
async def test_whole_effects_are_recomputed_under_exact_program_runtime_review_without_signing(method):
    f=await full_fixture(method);result=acceptance.assess(**f)
    assert result['outcome']=='technically_verified',result
    assert result['technically_verified'] and result['same_execution_financial_equations_verified']
    assert not result['pre_state_bank_identity_proven'] and not result['native_runtime_binary_verified']
    assert result['actual_wallet_amounts'] and len(result['proof_hashes'])==8
    assert all(not result[k] for k in ('signing_authorized','submission_authorized','trading_authorized'))
    # Changing a supplied success subreport cannot supply or erase actual facts.
    f['diagnostic']['instruction_policy']={'state':'invented','violations':['invented']}
    assert acceptance.assess(**f)['technically_verified']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['runtime_changed','runtime_unknown','runtime_missing','wallet_native','token_post_control','unknown_cpi',
    'review_future','program_bytes','source_review','stale'])
async def test_review_booleans_cannot_replace_current_raw_program_effect_or_runtime_facts(fault):
    f=await full_fixture();d=f['diagnostic'];result=d['result'];r=f['review']
    if fault=='runtime_changed':d['runtime_observations']['after']['feature-set']=456
    if fault=='runtime_unknown':d['runtime_observations']['before']['feature-set']=None
    if fault=='runtime_missing':d.pop('runtime_observations')
    if fault=='wallet_native':result['balance_metadata']['post_lamports'][0]=str(int(result['balance_metadata']['post_lamports'][0])+1)
    if fault=='token_post_control':
        ix=next(i for i,v in enumerate(result['post_accounts']) if v and v['owner'].startswith('Token'))
        raw=bytearray(accounts.data(result['post_accounts'][ix]));raw[72:76]=b'\x01\x00\x00\x00'
        result['post_accounts'][ix]['data'][0]=base64.b64encode(raw).decode()
    if fault=='unknown_cpi':
        key=next(i for i,k in enumerate(f['candidate'].resolved_accounts) if k['pubkey']==f['order'].mint)
        result['inner_instructions'][0]['instructions'].append({'programIdIndex':key,'accounts':[],
            'data_base64':'AA==','stackHeight':2,'source_encoding':'compiled_wire','original_wire_verified':True,'parsed_type':None})
    if fault=='review_future':f['review']=r.model_copy(update={'reviewed_at':datetime.now(timezone.utc)})
    if fault=='source_review':f['review']=r.model_copy(update={'source_hash':'0'*64})
    if fault=='program_bytes':
        value=next(v for v in f['program_packet']['bank']['values'] if v['space']>100 and not v['executable'])
        raw=bytearray(accounts.data(value));raw[-1]^=1;value['data'][0]=base64.b64encode(raw).decode()
    if fault=='stale':f['now']=accounts.stamp(d['received_at'])+timedelta(seconds=6)
    if fault in ('review_future','source_review','program_bytes'):
        with pytest.raises(ValueError):acceptance.assess(**f)
    else:
        report=acceptance.assess(**f);assert not report['technically_verified'],report


@pytest.mark.asyncio
@pytest.mark.parametrize('rule,amount,accepted',[('endpoint_only',0,False),('floor_aggregate_protocol_share',38,True),
    ('ceil_aggregate_protocol_share',39,True),('floor_aggregate_protocol_share',39,False)])
async def test_intermediate_split_needs_original_exact_reviewed_arithmetic_without_tolerance(rule,amount,accepted):
    f=await full_fixture('sell',rule=rule,share=2000,movements={'buyback':amount})
    report=acceptance.assess(**f)
    assert report['technically_verified']==accepted,report
    if accepted:assert report['exact_buyback_split']['expected_buyback']==str(amount)


def test_runtime_declaration_is_bounded_and_does_not_verify_a_binary():
    for value in ({},{'solana-core':'bad','feature-set':1},{'solana-core':'3.1.8','feature-set':True},
        {'solana-core':'3.1.8','feature-set':2**32},{'solana-core':'3.1.8','feature-set':1,'extra':'private'}):
        with pytest.raises(ValueError):acceptance.runtime_declaration(value)
    assert acceptance.runtime_declaration({'solana-core':'3.1.8','feature-set':None})['feature-set'] is None


@pytest.mark.asyncio
async def test_owner_review_hash_permanence_and_no_deployed_role_can_approve(database):
    f=await full_fixture();review=f['review'].model_dump(mode='json');h=acceptance.approve(database,review)
    assert acceptance.approve(database,review)==h
    with psycopg.connect(database,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM execution_semantics_review').fetchone()
        assert acceptance.original_review(original).digest==h
        for sql in ('DELETE FROM execution_semantics_review','TRUNCATE execution_semantics_review',
            'UPDATE execution_semantics_review SET verifier_hash=verifier_hash'):
            with pytest.raises((psycopg.errors.RaiseException,psycopg.errors.FeatureNotSupported)):
                with conn.transaction():conn.execute(sql)
        for identity in ('peritus_agent','peritus_lab','peritus_research','peritus_model','peritus_evaluator','peritus_collector','peritus_check'):
            with conn.transaction():
                conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute('INSERT INTO execution_semantics_review DEFAULT VALUES')
                conn.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_two_owner_connections_reuse_one_original_review_without_duplicate_approval(database,monkeypatch):
    f=await full_fixture();value=f['review'].model_dump(mode='json')
    gate=threading.Barrier(2)
    class RacingOwner(psycopg.Connection):
        def execute(self,query,params=None,**kwargs):
            cursor=super().execute(query,params,**kwargs)
            if query=='SELECT * FROM execution_semantics_review WHERE hash=%s':gate.wait(timeout=3)
            return cursor
    # Force both original absence reads before either INSERT, so the fixture
    # exercises the actual conflict instead of depending on thread scheduling.
    monkeypatch.setattr(psycopg,'connect',RacingOwner.connect)
    with ThreadPoolExecutor(max_workers=2) as executor:
        tasks=[executor.submit(acceptance.approve,database,value) for _ in range(2)]
        results=[task.result() for task in tasks]
    assert results==[f['review'].digest]*2
    with psycopg.connect(database,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM execution_semantics_review').fetchall()
        assert len(rows)==1 and acceptance.original_review(rows[0]).digest==results[0]


async def durable(settings,*,spec=None,via_shadow=False,method='buy',request=None,facts=None,quoted_output=None,bank_slot=1000,
    preserve_order_clock=False,intent_id=None,attempt=None,observed_height=100,**economic):
    if facts is None:
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:facts=await research_evidence(conn,settings,spec)
    f,raw,records=await full_fixture(method,source_hash=facts['source_hash'],config_hash=facts['spec'].digest,return_source=True,request=request,quoted_output=quoted_output,
        bank_slot=bank_slot,preserve_order_clock=preserve_order_clock,**economic)
    order=f['order'];review=f['review'];identity=acceptance.approve(settings.database_dsn,review.model_dump(mode='json'))
    policy=deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    policy['collection']['local_disk_floor_bytes']=1024**2 # Isolated mechanics only; production floor is unchanged.
    settings=settings.model_copy(update={'policy':policy,'trading_wallet_address':order.wallet,
        'helius_api_key':SecretStr('fixture-whole-rpc'),'jupiter_api_key':SecretStr('fixture-whole-build')})
    fake=FakeRPC(records,slot=bank_slot);calls=[]
    def respond(request):
        calls.append(request)
        if request.method=='GET':return httpx.Response(200,json=f['build'].build.model_dump(mode='json'))
        payload=json.loads(request.content);method=payload['method'];params=payload['params']
        if method=='getMultipleAccounts' and params[1].get('dataSlice'):
            values=[]
            for key in params[0]:
                v=deepcopy(records[key]);v['data'][0]=base64.b64encode(accounts.data(v)[:36]).decode();values.append(v)
            value={'context':{'slot':bank_slot},'value':values}
        elif method in ('getGenesisHash','getSlot','getMultipleAccounts'):value=fake.response(method,params)
        elif method=='getVersion':value={'solana-core':'3.1.8','feature-set':123}
        elif method=='getBlockHeight':value=observed_height
        elif method=='getFeeForMessage':value={'context':{'slot':bank_slot},'value':raw['fee']}
        else:
            assert method=='simulateTransaction'
            value={'context':{'slot':bank_slot},'value':deepcopy(raw)}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        async with pool.connection() as conn:
            await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,verified_graduation_at,
                verified_slot,pool,quote_mint) VALUES(%s,'fixture',now(),now(),'verified',now(),1,%s,%s) ON CONFLICT DO NOTHING''',
                (order.mint,order.pool,order.parameters()['outputMint' if order.side=='sell' else 'inputMint']))
        await quote_operations.admit(pool,settings,order,facts['run_id'],facts['variant_id'],intent_id=intent_id,attempt=attempt)
        quote=await quote_operations.run(pool,settings,order.operation_id,client)
        assert quote['state']=='succeeded',quote
        if via_shadow:
            from peritus.execution.shadow_runtime import technical_quote
            class Fence:
                async def check(self):pass
            accepted=await technical_quote(Fence(),pool,settings,{'source_hash':order.source_hash,'spec':facts['spec'].model_dump()},order.operation_id,client)
            assert accepted and accepted['report']['technically_verified'],accepted
            async with pool.connection() as conn:
                code=program_probe.cached(await (await conn.execute('SELECT * FROM execution_program_probe WHERE id=%s',(accepted['program_probe_id'],))).fetchone())
                final=final_simulate.cached(await (await conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(accepted['final_id'],))).fetchone())
            return settings,review,final,code,accepted,calls
        core=await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)
        assert core['state']=='completed',core
        code=await program_probe.run(pool,settings,uuid.UUID(core['id']),review.program_deployments,client=client)
        assert code['state']=='completed',code
        measurement=await simulate.run(pool,settings,uuid.UUID(core['id']),50000,client=client)
        assert measurement['state']=='completed',measurement
        final=await final_simulate.run(pool,settings,uuid.UUID(measurement['id']),50000,client=client,semantics_review_hash=identity)
        assert final['state']=='completed',final
        accepted=await acceptance.record(pool,CONFIG,uuid.UUID(final['id']),uuid.UUID(code['id']),identity)
        assert accepted['report']['technically_verified'],accepted
    return settings,review,final,code,accepted,calls


@pytest.mark.asyncio
async def test_whole_original_producer_current_gate_pause_duplicates_and_real_dump_restore(settings,tmp_path):
    settings,review,final,code,accepted,calls=await durable(settings);count=len(calls)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert await acceptance.current(conn,uuid.UUID(final['id']))
            assert not await acceptance.current(conn,uuid.UUID(final['id']),now=accounts.stamp(accepted['report']['observed_at'])+timedelta(seconds=6))
        assert await acceptance.record(pool,CONFIG,uuid.UUID(final['id']),uuid.UUID(code['id']),review.digest)==accepted
        empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
        assert await final_simulate.run(pool,empty,uuid.UUID(final['measurement_id']),50000)==final
        pause=review.model_copy(update={'admission':'paused','reviewed_at':datetime.now(timezone.utc)})
        acceptance.approve(settings.database_dsn,pause.model_dump(mode='json'))
        async with pool.connection() as conn:assert not await acceptance.current(conn,uuid.UUID(final['id']))
        assert await acceptance.record(pool,CONFIG,uuid.UUID(final['id']),uuid.UUID(code['id']),review.digest)==accepted
    assert len(calls)==count
    dump=tmp_path/'whole-execution.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        assert await acceptance.record(pool,CONFIG,uuid.UUID(final['id']),uuid.UUID(code['id']),review.digest)==accepted
        async with pool.connection() as conn:assert not await acceptance.current(conn,uuid.UUID(final['id']))
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- whole_execution_acceptance_restore_v1_begin');end=source.index('  -- whole_execution_acceptance_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.execute('ALTER TABLE execution_acceptance DISABLE TRIGGER whole_execution_acceptance_guard')
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.rollback()


@pytest.mark.asyncio
async def test_review_cannot_be_backdated_after_quote_even_with_past_claimed_clock(settings):
    settings,order,measurement,calls,respond=await measured(settings)
    f=await full_fixture(source_hash=order.source_hash,config_hash=order.config_hash)
    value=f['review'].model_copy(update={'reviewed_at':order.decision_at-timedelta(seconds=1),
        'program_deployments':f['review'].program_deployments.model_copy(update={'reviewed_at':order.decision_at-timedelta(seconds=2)})})
    identity=acceptance.approve(settings.database_dsn,value.model_dump(mode='json'))
    before=len(calls)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(acceptance.AcceptanceError,match='prospective_owner_review_required'):
            await final_simulate.run(pool,settings,uuid.UUID(measurement['id']),50000,client=client,semantics_review_hash=identity)
    assert len(calls)==before


@pytest.mark.asyncio
async def test_owner_guard_survives_accidental_insert_grant_and_receipts_are_permanent(settings):
    settings,review,final,code,accepted,calls=await durable(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for statement in ('DELETE FROM execution_acceptance','TRUNCATE execution_acceptance CASCADE',
            'UPDATE execution_acceptance SET report=report'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
        changed=review.model_copy(update={'admission':'paused'}).model_dump(mode='json');encoded=canonical(changed).decode()
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
        conn.execute(f'GRANT INSERT ON execution_semantics_review TO {ROLE}')
        conn.execute(f'GRANT USAGE ON SEQUENCE execution_semantics_review_revision_seq TO {ROLE}')
        conn.execute(f'SET LOCAL ROLE {ROLE}')
        with pytest.raises(psycopg.errors.RaiseException,match='requires the database owner'):
            with conn.transaction():conn.execute('''INSERT INTO execution_semantics_review(hash,source_hash,verifier_hash,review,canonical_review)
                VALUES(%s,%s,%s,%s,%s)''',(accounts.digest(changed),changed['source_hash'],changed['verifier_hash'],Jsonb(changed),encoded))
        conn.rollback()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            async with conn.transaction():
                assert (await (await conn.execute('SELECT current_database() AS db')).fetchone())['db']=='peritus_test'
                await conn.execute('ALTER TABLE execution_acceptance DISABLE TRIGGER whole_execution_acceptance_guard')
                assert not await acceptance.current(conn,uuid.UUID(final['id']))
                raise psycopg.Rollback
        async with pool.connection() as conn:
            async with conn.transaction():
                assert (await (await conn.execute('SELECT current_database() AS db')).fetchone())['db']=='peritus_test'
                await conn.execute('ALTER TABLE execution_final_simulation DISABLE TRIGGER USER')
                await conn.execute("UPDATE execution_final_simulation SET diagnostic=jsonb_set(diagnostic,'{result,balance_metadata,post_lamports,0}','\"999999999\"'::jsonb) WHERE id=%s",(uuid.UUID(final['id']),))
                assert not await acceptance.current(conn,uuid.UUID(final['id']))
                raise psycopg.Rollback
        async with pool.connection() as conn:assert await acceptance.current(conn,uuid.UUID(final['id']))
