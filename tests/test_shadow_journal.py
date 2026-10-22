import asyncio
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import SOL
from peritus.db import make_pool
from peritus.execution import shadow,shadow_operations,quote_operations
from peritus.execution.jupiter import canonical_pool
from peritus.research.spec import ReplaySpec
from test_capture_boundary import install_grants,ROLE
from test_finalists import evidence


async def setup(settings,*,normalization='linear_rank',top_n=5):
    wallet=str(Pubkey.new_unique());settings=settings.model_copy(update={'trading_wallet_address':wallet})
    raw=json.loads(Path('config/research/momentum_replay.json').read_text())
    spec=ReplaySpec.model_validate(raw|{'top_n':top_n,'normalization':normalization})
    ranked=[]
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings,spec)
            for i in range(8):
                mint=str(Pubkey.new_unique());ranked.append(shadow.Ranked(mint=mint,pool=canonical_pool(mint),score=str(8-i)))
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                    verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'fixture',now(),now(),'verified',now(),1,%s,%s)''',
                    (mint,canonical_pool(mint),SOL))
        book=await shadow_operations.open_book(pool,settings,facts['run_id'],facts['variant_id'],version='shadow_book_native_sol_v1')
    now=datetime.now(timezone.utc)
    target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='b'*64,
        decision_at=now,available_at=now-timedelta(seconds=1),ranked=ranked[:top_n])
    return settings,facts,book,target,ranked


@pytest.mark.asyncio
@pytest.mark.parametrize('normalization',['linear_rank','equal_weight','positive_score'])
async def test_targets_cash_and_quote_reservations_commit_atomically_and_recover_one_twenty_percent_book(settings,normalization):
    settings,facts,book,target,ranked=await setup(settings,normalization=normalization)
    identity=uuid.UUID(book['id']);reservations=[]
    async with make_pool(settings.database_dsn) as pool:
        assert await shadow_operations.open_book(pool,settings,facts['run_id'],facts['variant_id'])==book
        first=await shadow_operations.record_target(pool,settings,identity,target)
        assert first['sequence']==1
        assert (await shadow_operations.record_target(pool,settings,identity,target))['deduplicated']
        for ranked in target.ranked:
            result=await shadow_operations.reserve(pool,settings,identity,target.id,ranked.mint,90)
            reservations.append(result['reservation'])
            repeated=await shadow_operations.reserve(pool,settings,identity,target.id,ranked.mint,90)
            assert repeated['deduplicated'] and repeated['active'] and repeated['reservation']==result['reservation']
        async with pool.connection() as conn:
            recovered_book,recovered=await shadow_operations.recover(conn,identity)
            assert recovered_book==book and recovered['sequence']==6
            state=recovered['state'];assert len(state['entries'])==5
            assert int(state['reserved_lamports'])<=2_000_000_000
            assert state['cash_lamports']=='10000000000' and state['positions']==[]
            assert not state['quote_shadow_accepted'] and not state['fill_authorized']
            rows=await (await conn.execute('SELECT * FROM jupiter_build_operation ORDER BY created_at')).fetchall()
            assert len(rows)==5
            for reservation,row in zip(reservations,rows,strict=True):
                order=quote_operations.from_row(row)
                assert order.digest==reservation['order_hash'] and str(order.operation_id)==reservation['quote_order']['operation_id']
                assert order.amount<int(reservation['cap_lamports']) and order.wallet==book['wallet']
            assert (await (await conn.execute('SELECT count(*) AS n FROM jupiter_request')).fetchone())['n']==0
            assert not recovered['trading_authorized']


@pytest.mark.asyncio
async def test_concurrent_duplicate_and_different_target_reservations_cannot_overspend_or_reset_rank_budgets(settings):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        await shadow_operations.record_target(pool,settings,identity,target)
        duplicate=await asyncio.gather(*(shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90) for _ in range(3)))
        assert sum(not row['deduplicated'] for row in duplicate)==1
        await asyncio.gather(*(shadow_operations.reserve(pool,settings,identity,target.id,row.mint,90) for row in target.ranked[1:3]))
        old_entries=duplicate[0]['state']['entries']
        next_target=target.model_copy(update={'id':uuid.uuid4(),'decision_at':datetime.now(timezone.utc),'ranked':ranked[3:8]})
        await shadow_operations.record_target(pool,settings,identity,next_target)
        results=await asyncio.gather(*(shadow_operations.reserve(pool,settings,identity,next_target.id,row.mint,90)
            for row in next_target.ranked[:3]),return_exceptions=True)
        assert sum(isinstance(row,ValueError) for row in results)==2
        async with pool.connection() as conn:
            _,projection=await shadow_operations.recover(conn,identity)
            # Either eligible rank may win the serialized race. Its floored
            # rank budget can leave one lamport that cannot fund another entry.
            assert 0<=2_000_000_000-int(projection['state']['reserved_lamports'])<=1
            assert len(projection['state']['entries'])==4 and projection['state']['entries'][:1]==old_entries
            assert (await (await conn.execute('SELECT count(*) AS n FROM jupiter_build_operation')).fetchone())['n']==4


@pytest.mark.asyncio
async def test_failed_quote_admission_rolls_back_shadow_event_and_operation_and_release_never_rebuys_same_target(settings):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        await shadow_operations.record_target(pool,settings,identity,target)
        async with pool.connection() as conn:
            await conn.execute("UPDATE market SET verification_state='unverified' WHERE mint=%s",(target.ranked[0].mint,))
        with pytest.raises(psycopg.errors.RaiseException):
            await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90)
        async with pool.connection() as conn:
            _,before=await shadow_operations.recover(conn,identity)
            assert before['sequence']==1 and before['state']['reserved_lamports']=='0'
            assert (await (await conn.execute('SELECT count(*) AS n FROM jupiter_build_operation')).fetchone())['n']==0
            await conn.execute("UPDATE market SET verification_state='verified' WHERE mint=%s",(target.ranked[0].mint,))
        result=await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90)
        reservation=uuid.UUID(result['reservation']['id'])
        with pytest.raises(ValueError,match='not_expired'):await shadow_operations.release(pool,settings,identity,reservation,'expired')
        released=await shadow_operations.release(pool,settings,identity,reservation,'cancelled')
        assert released['state']['reserved_lamports']=='0'
        assert (await shadow_operations.release(pool,settings,identity,reservation,'cancelled'))['deduplicated']
        cached=await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90)
        assert cached['deduplicated'] and not cached['active'] and cached['state']['reserved_lamports']=='0'
        with pytest.raises(ValueError,match='immutable'):await shadow_operations.release(pool,settings,identity,reservation,'rejected')
        with pytest.raises(ValueError,match='immutable'):await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,91)
        with pytest.raises(ValueError,match='target_changed'):
            await shadow_operations.reserve(pool,settings,identity,uuid.uuid4(),target.ranked[1].mint,90)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['legacy','source_checksum','foreign_wallet','target_change','future_feature','book_change'])
async def test_book_and_target_source_wallet_identity_and_clocks_remain_frozen(settings,fault):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        if fault=='legacy':
            async with pool.connection() as conn:other=await evidence(conn,settings)
            changed=settings.model_copy(update={'trading_wallet_address':str(Pubkey.new_unique())})
            with pytest.raises(ValueError,match='native_sol'):await shadow_operations.open_book(pool,changed,other['run_id'],other['variant_id'])
        if fault=='source_checksum':
            facts['source'].write_bytes(b'corrupt source')
            changed=settings.model_copy(update={'trading_wallet_address':str(Pubkey.new_unique())})
            with pytest.raises(ValueError,match='checksum'):await shadow_operations.open_book(pool,changed,facts['run_id'],facts['variant_id'])
        if fault=='foreign_wallet':
            with pytest.raises(ValueError,match='wallet_binding'):
                await shadow_operations.record_target(pool,settings.model_copy(update={'trading_wallet_address':str(Pubkey.new_unique())}),identity,target)
        if fault=='target_change':
            await shadow_operations.record_target(pool,settings,identity,target)
            with pytest.raises(ValueError,match='immutable'):
                await shadow_operations.record_target(pool,settings,identity,target.model_copy(update={'feature_evidence_hash':'c'*64}))
        if fault=='future_feature':
            with pytest.raises(ValueError):await shadow_operations.record_target(pool,settings,identity,
                target.model_copy(update={'available_at':target.decision_at+timedelta(seconds=1)}))
        if fault=='book_change':
            with pytest.raises(ValueError,match='immutable'):await shadow_operations.open_book(pool,settings,uuid.uuid4(),facts['variant_id'])


@pytest.mark.asyncio
async def test_sql_cannot_mint_shadow_cash_inventory_authority_or_forge_rank_budget_and_chain(settings):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        first=await shadow_operations.record_target(pool,settings,identity,target)
        async with pool.connection() as conn:
            at=datetime.now(timezone.utc);newtarget=target.model_copy(update={'id':uuid.uuid4(),'decision_at':at})
            command={'kind':'target','target':shadow.target_manifest(book,newtarget,now=at)}
            projection=shadow.apply(book,first['state'],command,at=at)
            async def insert(command=command,projection=projection,**changes):
                values={'id':uuid.uuid4(),'book_id':identity,'sequence':2,'previous_hash':first['head_hash'],
                    'command':Jsonb(command),'command_hash':shadow.digest(command),'projection':Jsonb(projection),
                    'projection_hash':shadow.digest(projection),'event_hash':uuid.uuid4().hex*2,'at':at}|changes
                await conn.execute('''INSERT INTO shadow_event(id,book_id,sequence,previous_hash,command,command_hash,projection,
                    projection_hash,event_hash,at) VALUES(%(id)s,%(book_id)s,%(sequence)s,%(previous_hash)s,%(command)s,
                    %(command_hash)s,%(projection)s,%(projection_hash)s,%(event_hash)s,%(at)s)''',values)
            for field,value in (('cash_lamports','20000000000'),('positions',[{'mint':target.ranked[0].mint,'amount':'100'}]),
                ('fill_authorized',True),('trading_authorized',True),('quote_shadow_accepted',True),('reserved_lamports','1')):
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(projection=projection|{field:value})
            for field,value in (('weight_numerator','100'),('budget_lamports','2000000000')):
                changed=copy.deepcopy(command);changed['target']['allocations'][0][field]=value
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(command=changed,projection=projection|{'target':changed['target']})
            for missing in ('available_at','decision_at','feature_evidence_hash','expires_at'):
                changed=copy.deepcopy(command);changed['target'].pop(missing)
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(command=changed,projection=projection|{'target':changed['target']})
            for changes in ({'sequence':3},{'previous_hash':'0'*64},{'at':at+timedelta(seconds=2)}):
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(**changes)
            for kind in ('fill','settle','deposit','activate'):
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(command={'kind':kind})


@pytest.mark.asyncio
async def test_sql_independently_checks_reserved_all_in_cash_and_original_quote_identity(settings):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        first=await shadow_operations.record_target(pool,settings,identity,target)
        async with pool.connection() as conn:
            at=datetime.now(timezone.utc)
            command=shadow.reserve_command(book,first['state'],target.ranked[0].mint,90,now=at)
            order=shadow.BuildOrder.model_validate_json(json.dumps(command['reservation']['quote_order']))
            await quote_operations.admit_in_transaction(conn,settings,order,facts['run_id'],facts['variant_id'])
            async def insert(changed):
                entry=changed['reservation'];reserved=int(entry['cap_lamports']);projection=first['state']|{
                    'entries':[entry],'reserved_lamports':str(reserved),'available_lamports':str(10_000_000_000-reserved)}
                await conn.execute('''INSERT INTO shadow_event(id,book_id,sequence,previous_hash,command,command_hash,
                    projection,projection_hash,event_hash,at,operation_id) VALUES(%s,%s,2,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (uuid.uuid4(),identity,first['head_hash'],Jsonb(changed),shadow.digest(changed),Jsonb(projection),
                        shadow.digest(projection),uuid.uuid4().hex*2,at,order.operation_id))
            for field,value in (('cap_lamports','666666667'),('network_fee_lamports','0'),('rent_lamports','0'),
                ('uncertain_friction_lamports','0'),('rank',5),('target_id',str(uuid.uuid4())),('order_hash','0'*64),
                ('reserved_at',(at-timedelta(seconds=1)).isoformat())):
                changed=copy.deepcopy(command);changed['reservation'][field]=value
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(changed)
            for field in ('rank','target_id','reserved_at','order_hash'):
                changed=copy.deepcopy(command);changed['reservation'].pop(field)
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(changed)
            for field,value in (('amount',order.amount+1),('minimum_output',89),('wallet',str(Pubkey.new_unique())),
                ('decision_at',(target.decision_at-timedelta(seconds=1)).isoformat())):
                changed=copy.deepcopy(command);changed['reservation']['quote_order'][field]=value
                with pytest.raises(psycopg.errors.RaiseException):
                    async with conn.transaction():await insert(changed)
            # Roll back the test-only quote operation, preserving the real target.
            await conn.rollback()


@pytest.mark.asyncio
async def test_shadow_projection_reconstructs_after_actual_database_restore_and_refuses_disabled_guards(settings,tmp_path):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        await shadow_operations.record_target(pool,settings,identity,target)
        reservation=await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90)
        await shadow_operations.release(pool,settings,identity,uuid.UUID(reservation['reservation']['id']),'cancelled')
        await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[1].mint,90)
        async with pool.connection() as conn:expected=await shadow_operations.recover(conn,identity)
    dump=tmp_path/'shadow.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await shadow_operations.recover(conn,identity)==expected
        assert (await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90))['active'] is False
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        for table,trigger in (('shadow_event','shadow_event_guard'),('shadow_book','shadow_book_permanent')):
            with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
                with conn.transaction():conn.execute(f'ALTER TABLE {table} DISABLE TRIGGER {trigger}');conn.execute(sql)
        for statement in ('DELETE FROM shadow_event','TRUNCATE shadow_event CASCADE',"UPDATE shadow_event SET sequence=sequence+1",
            'DELETE FROM shadow_book','TRUNCATE shadow_book CASCADE',"UPDATE shadow_book SET manifest='{}'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
@pytest.mark.parametrize('field,value',[('cash_lamports','99999999999'),('fill_authorized',True),('positions',[{'mint':'unknown','amount':'1'}])])
async def test_recovery_recomputes_transitions_instead_of_trusting_stored_projection_checksums(settings,field,value):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        await shadow_operations.record_target(pool,settings,identity,target)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_event_permanent')
            conn.execute('UPDATE shadow_event SET projection=jsonb_set(projection,%s,%s)',([field],Jsonb(value)))
            conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER shadow_event_permanent')
        async with pool.connection() as conn:
            with pytest.raises(shadow.ShadowError,match='checksum_or_transition'):await shadow_operations.recover(conn,identity)


@pytest.mark.asyncio
async def test_changed_shadow_runtime_cannot_append_or_reinterpret_immutable_book(settings,monkeypatch):
    settings,facts,book,target,ranked=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        await shadow_operations.record_target(pool,settings,identity,target)
        monkeypatch.setattr(shadow_operations,'review_identity',lambda *_:'0'*64)
        async with pool.connection() as conn:
            with pytest.raises(shadow.ShadowError,match='review_changed'):await shadow_operations.recover(conn,identity)
        with pytest.raises(shadow.ShadowError,match='review_changed'):
            await shadow_operations.reserve(pool,settings,identity,target.id,target.ranked[0].mint,90)
        with pytest.raises(shadow.ShadowError,match='review_changed'):
            await shadow_operations.open_book(pool,settings,facts['run_id'],facts['variant_id'])


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_private_shadow_tables_have_no_model_web_or_collector_access_including_stale_columns(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT(manifest),UPDATE(manifest) ON shadow_book TO {ROLE}')
            conn.execute(f'GRANT SELECT(command),UPDATE(command) ON shadow_event TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for table,column in (('shadow_book','manifest'),('shadow_event','command')):
                for statement in (f'SELECT {column} FROM {table}',f'INSERT INTO {table} DEFAULT VALUES',f"UPDATE {table} SET {column}='{{}}'"):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        with conn.transaction():conn.execute(statement)
        finally:conn.rollback()
