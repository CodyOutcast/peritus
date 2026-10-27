"""Synthetic quote-shadow bridge mechanics; no mainnet or profitability claim."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import base64
import json
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import acceptance,accounts,shadow,shadow_acceptance,shadow_publication,shadow_operations as ops
from peritus.research.spec import ReplaySpec
from test_whole_execution import durable,full_fixture


@pytest.mark.asyncio
async def test_historical_receipt_preserves_earlier_admission_but_pause_and_expiry_deny_new_events(settings):
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    settings,review,final,code,original,calls=await durable(settings,spec=spec)
    at=original['created_at'];identity=uuid.UUID(final['id']);count=len(calls)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            receipt=await acceptance.historical(conn,identity,at)
            assert receipt==original
            request=await (await conn.execute('''SELECT q.operation_id FROM execution_final_simulation f
                JOIN execution_simulation_attempt m ON m.id=f.measurement_id
                JOIN execution_account_probe p ON p.id=m.probe_id JOIN jupiter_request q ON q.id=p.request_id
                WHERE f.id=%s''',(identity,))).fetchone()
            quote=await ops.quote_observation(conn,request['operation_id'])
            value=await shadow_acceptance.quote_assessment(conn,quote.model_dump(mode='json'),at,spec)
            assert value['state']=='verified_quote_execution',value
            with pytest.raises(ValueError,match='identity or clock'):
                await shadow_acceptance.quote_assessment(conn,quote.model_dump(mode='json'),at,spec.model_copy(update={'network_fee_lamports':1}))
            forged=quote.model_dump(mode='json');forged['minimum_output']+=1
            with pytest.raises(ValueError,match='identity or clock'):
                await shadow_acceptance.quote_assessment(conn,forged,at,spec)
        pause=review.model_copy(update={'admission':'paused','reviewed_at':datetime.now(timezone.utc)})
        acceptance.approve(settings.database_dsn,pause.model_dump(mode='json'))
        async with pool.connection() as conn:
            assert await acceptance.historical(conn,identity,at)==original
            assert await acceptance.historical(conn,identity,datetime.now(timezone.utc)) is None
            assert not await acceptance.current(conn,identity)
            assert await acceptance.historical(conn,identity,at+timedelta(seconds=6)) is None
            assert await acceptance.historical(conn,identity,at-timedelta(microseconds=1)) is None
    assert len(calls)==count


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell','buy_exact_quote_in'])
async def test_original_wallet_operating_cost_is_separate_from_embedded_trade_amounts(side):
    f=await full_fixture(side);report=acceptance.assess(**f)
    assert report['technically_verified'],report
    costs=report['wallet_operating_costs']
    assert costs['network_fee_lamports']==report['network_fee_lamports']
    assert int(costs['unrecovered_setup_lamports'])>=0
    assert int(costs['ignored_rent_recovery_lamports'])>=0


@pytest.mark.asyncio
async def test_shadow_observer_uses_actual_original_chain_and_retries_without_keys_or_extra_calls(settings):
    from peritus.execution.shadow_runtime import technical_quote
    from pydantic import SecretStr
    import httpx
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    settings,review,final,code,receipt,calls=await durable(settings,spec=spec,via_shadow=True)
    count=len(calls)
    class Fence:
        async def check(self):pass
    settings=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:operation=await (await conn.execute('SELECT * FROM jupiter_build_operation')).fetchone()
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('Original retry cannot call a provider')))) as client:
            again=await technical_quote(Fence(),pool,settings,{'source_hash':review.source_hash,'spec':spec.model_dump()},operation['id'],client)
            assert again==receipt
            acceptance.approve(settings.database_dsn,review.model_copy(update={'admission':'paused','reviewed_at':datetime.now(timezone.utc)}).model_dump(mode='json'))
            assert await technical_quote(Fence(),pool,settings,{'source_hash':review.source_hash,'spec':spec.model_dump()},operation['id'],client) is None
    assert len(calls)==count


async def seeded_publication(settings):
    """Owner-only fabricated calendar/book head around real synthetic observers.

    This isolates the acceptance publisher/SQL guards. It deliberately does not
    prove three days of native coverage, a full book replay or profitability.
    Those manufactured rows never enter production or the research catalogue.
    """
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    settings,review,final,code,original,calls=await durable(settings,spec=spec)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            o=await (await conn.execute('SELECT * FROM jupiter_build_operation')).fetchone()
            book=await ops.open_in_transaction(conn,settings,o['source_run_id'],o['variant_id'])
            quote=await ops.quote_observation(conn,o['id'])
    identity=uuid.UUID(book['id']);head='d'*64;at=original['created_at'];finalist=uuid.uuid4()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        run=conn.execute('SELECT * FROM research_run WHERE id=%s',(o['source_run_id'],)).fetchone()
        batch=conn.execute('SELECT * FROM research_batch WHERE id=%s',(run['batch_id'],)).fetchone()
        conn.execute('ALTER TABLE finalist_commitment DISABLE TRIGGER USER')
        conn.execute('''INSERT INTO finalist_commitment(id,batch_id,variant_id,source_run_id,config_hash,source_hash,policy_hash,
            relative_path,begins_at,ends_at,committed_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (finalist,batch['id'],o['variant_id'],o['source_run_id'],spec.digest,book['source_hash'],batch['policy_hash'],
             'synthetic/never-live/source.tar.gz',at-timedelta(days=3),at,at-timedelta(days=4)))
        conn.execute('ALTER TABLE finalist_commitment ENABLE TRIGGER USER')
        conn.execute('ALTER TABLE shadow_session DISABLE TRIGGER USER')
        conn.execute('INSERT INTO shadow_session(book_id,finalist_id,armed_at) VALUES(%s,%s,%s)',
            (identity,finalist,at-timedelta(days=4)))
        conn.execute('ALTER TABLE shadow_session ENABLE TRIGGER USER')
        conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER USER')
        # Reuse one quote twice to exercise every event clock, not just unique IDs.
        for sequence,command in enumerate(({'kind':'shadow_buy','reservation_id':str(uuid.uuid4()),'quote':quote.model_dump(mode='json')},
            {'kind':'mark','quotes':[{'mint':o['mint'],'quote':quote.model_dump(mode='json')}]}),1):
            conn.execute('''INSERT INTO shadow_event(id,book_id,sequence,previous_hash,command,command_hash,projection,
                projection_hash,event_hash,at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (uuid.uuid4(),identity,sequence,book['book_hash'],Jsonb(command),shadow.digest(command),Jsonb({}),shadow.digest({}),
                 (str(sequence)*64 if sequence==1 else head),at))
        conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER USER')
        report={'version':'prospective_shadow_coverage_v1','source_hash':book['source_hash'],'config_hash':spec.digest,
            'head_hash':head,'as_of':at.isoformat(),'sequence':2,'coverage_complete':True,'arming_valid':True,'period_closed':True,
            'fixture_events':0,'outside_period_financial_events':0,'summary':{'positions':[],'state':{'entries':[]},
                'qualification_eligible':False,'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False},
            'numeric_gate':{'execution_accepted':False,'operational_ok':False,'qualification_eligible':False,'trading_authorized':False},
            'qualification_eligible':False,'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False}
        files={name:{'sha256':'f'*64,'byte_size':1} for name in shadow_publication.FILES}
        conn.execute('ALTER TABLE shadow_publication DISABLE TRIGGER USER')
        conn.execute('''INSERT INTO shadow_publication(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files)
            VALUES(%s,%s,2,%s,%s,%s,%s,%s)''',(identity,finalist,head,at,Jsonb(report),shadow.digest(report),Jsonb(files)))
        conn.execute('ALTER TABLE shadow_publication ENABLE TRIGGER USER')
    return settings,identity,original,review,o


@pytest.mark.asyncio
async def test_original_accepted_shadow_publisher_reuses_receipts_and_restores_without_current_provider_work(settings,tmp_path):
    settings,book,technical,review,operation=await seeded_publication(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            first=await shadow_acceptance.record(conn,book)
            assert first['outcome']=='accepted',first
            assert first['counts']=={'quote_events':2,'unique_quotes':1,'verified_quote_execution':2}
            assert first['execution_accepted'] and first['operational_ok'] and not first['trading_authorized']
            assert not first['qualification_eligible']
            assert await shadow_acceptance.record(conn,book)==first
        # The complete private packet contains reusable bytes, not only hashes.
        async with pool.connection() as conn:
            rows=await (await conn.execute(shadow_publication.QUOTE_PACKET_SQL,(operation['wallet'],operation['source_run_id'],
                operation['variant_id'],operation['created_at']-timedelta(seconds=1),datetime.now(timezone.utc)))).fetchall()
            kinds={r['kind'] for r in rows}
            assert kinds=={'operation','core','program','measurement','final','technical_acceptance','owner_review','program_data'}
            for row in rows:
                if row['kind']=='program_data':assert __import__('hashlib').sha256(base64.b64decode(row['body']['data_base64'])).hexdigest()==row['identity']
        # A later pause leaves an already-used original event intact.
        acceptance.approve(settings.database_dsn,review.model_copy(update={'admission':'paused','reviewed_at':datetime.now(timezone.utc)}).model_dump(mode='json'))
        async with pool.connection() as conn:
            assert await shadow_acceptance.record(conn,book)==first
            assert (await shadow_acceptance.assess_original(conn,book))['outcome']=='accepted'
    dump=tmp_path/'accepted-shadow.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await shadow_acceptance.record(conn,book)==first
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- accepted_shadow_execution_restore_v1_begin');end=source.index('  -- accepted_shadow_execution_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')


@pytest.mark.asyncio
@pytest.mark.parametrize('clock',['late','before_receipt'])
async def test_positive_shadow_sql_and_loader_refuse_stale_or_retrospective_receipts(settings,clock):
    settings,book,technical,review,operation=await seeded_publication(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER USER')
        at=technical['created_at']+(timedelta(seconds=6) if clock=='late' else -timedelta(microseconds=1))
        conn.execute('UPDATE shadow_event SET at=%s',(at,));conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER USER')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            result=await shadow_acceptance.record(conn,book)
            assert result['outcome']!='accepted' and not result['execution_accepted']
            assert not (await (await conn.execute('SELECT shadow_technical_quotes_verified(%s,2) AS valid',(book,))).fetchone())['valid']
        async with pool.connection() as conn:
            forged={k:v for k,v in result.items() if k!='id'}
            forged.update(outcome='accepted',execution_accepted=True,operational_ok=True,reasons={},
                counts={'quote_events':2,'unique_quotes':1,'verified_quote_execution':2})
            with pytest.raises(psycopg.errors.RaiseException,match='fresh prospective original'):
                await conn.execute('''INSERT INTO shadow_execution_acceptance(id,book_id,source_hash,config_hash,shadow_report_hash,
                    outcome,evidence,evidence_hash) VALUES(%s,%s,%s,%s,%s,'accepted',%s,%s)''',
                    (uuid.uuid4(),book,result['source_hash'],result['config_hash'],result['shadow_report_hash'],Jsonb(forged),shadow.digest(forged)))


@pytest.mark.asyncio
async def test_new_assessment_requires_original_guards_and_private_helpers_have_no_public_grants(settings):
    from test_capture_boundary import ROLE,install_grants
    settings,book,technical,review,operation=await seeded_publication(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            async with conn.transaction():
                assert (await (await conn.execute('SELECT current_database() AS db')).fetchone())['db']=='peritus_test'
                await conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_event_guard')
                with pytest.raises(ValueError,match='guards missing'):await shadow_acceptance.record(conn,book)
                raise psycopg.Rollback
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        for identity in ('peritus_lab','peritus_research','peritus_agent','peritus_collector','peritus_check','peritus_model'):
            install_grants(conn,identity)
            assert not conn.execute("SELECT has_function_privilege(%s,'shadow_original_quotes(uuid,bigint)','EXECUTE')",(ROLE,)).fetchone()[0]
            assert not conn.execute("SELECT has_function_privilege(%s,'shadow_technical_quotes_verified(uuid,bigint)','EXECUTE')",(ROLE,)).fetchone()[0]
