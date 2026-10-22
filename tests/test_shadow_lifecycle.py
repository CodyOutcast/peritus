"""Modeled-book closure is immutable recovery evidence, never activation."""
import asyncio
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import shadow,shadow_operations as ops,shadow_accounting as accounting
from peritus.execution.jupiter import BuildOrder,canonical_pool
from test_capture_boundary import ROLE,install_grants
from test_shadow_journal import setup
from test_shadow_accounting import setup_book


@pytest.mark.asyncio
@pytest.mark.parametrize('version',['shadow_book_native_sol_v1','shadow_book_native_sol_v2'])
async def test_flat_close_and_concurrent_successor_open_preserve_one_active_book_and_original_evidence(settings,version):
    settings,facts,book,target,_=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        if version.endswith('v2'):
            await ops.close_book(pool,settings,identity,'source_upgrade')
            book=await ops.open_book(pool,settings,facts['run_id'],facts['variant_id']);identity=uuid.UUID(book['id'])
            target=target.model_copy(update={'id':uuid.uuid4(),'book_hash':book['book_hash'],'decision_at':datetime.now(timezone.utc)})
        await ops.record_target(pool,settings,identity,target)
        reserved=await ops.reserve(pool,settings,identity,target.id,target.ranked[0].mint,1)
        with pytest.raises(ValueError,match='requires_flat'):await ops.close_book(pool,settings,identity,'completed')
        await ops.release(pool,settings,identity,uuid.UUID(reserved['reservation']['id']),'cancelled')
        async with pool.connection() as conn:original=await ops.recover(conn,identity)
        closed=await ops.close_book(pool,settings,identity,'completed')
        assert not closed['deduplicated'] and closed['projection']==original[1]['state']
        assert (await ops.close_book(pool,settings,identity,'completed'))['deduplicated']
        with pytest.raises(ValueError,match='identity_immutable'):await ops.close_book(pool,settings,identity,'abandoned')
        with pytest.raises(ValueError,match='book_closed'):
            await ops.record_target(pool,settings,identity,target.model_copy(update={'id':uuid.uuid4(),'decision_at':datetime.now(timezone.utc)}))
        manifest={k:v for k,v in book.items() if k!='book_hash'}
        manifest.update(id=str(uuid.uuid4()),previous_book_id=book['id'])
        async with pool.connection() as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='causal creation'):
                async with conn.transaction():
                    await conn.execute('''INSERT INTO shadow_book(id,wallet,source_run_id,variant_id,book_hash,manifest)
                        VALUES(%s,%s,%s,%s,%s,%s)''',(manifest['id'],settings.trading_wallet_address,facts['run_id'],
                            facts['variant_id'],shadow.digest(manifest),Jsonb(manifest)))
        books=await asyncio.gather(*(ops.open_book(pool,settings,facts['run_id'],facts['variant_id']) for _ in range(3)))
        assert books[0]==books[1]==books[2] and books[0]['id']!=book['id']
        assert books[0]['previous_book_id']==book['id'] and books[0]['authorized_capital_lamports']=='0'
        async with pool.connection() as conn:
            assert await ops.recover(conn,identity)==original
            assert (await (await conn.execute('''SELECT count(*) AS n FROM shadow_book b
                WHERE NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=b.id)''')).fetchone())['n']==1
            with pytest.raises(psycopg.errors.RaiseException,match='closed'):
                async with conn.transaction():
                    await conn.execute('''INSERT INTO shadow_event(id,book_id,sequence,previous_hash,command,command_hash,
                        projection,projection_hash,event_hash,at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,now())''',
                        (uuid.uuid4(),identity,original[1]['sequence']+1,closed['head_hash'],Jsonb({'kind':'clock'}),
                            'a'*64,Jsonb(closed['projection']),'b'*64,'c'*64))
            other=books[0];manifest={k:v for k,v in other.items() if k!='book_hash'}
            manifest['id']=str(uuid.uuid4())
            with pytest.raises(psycopg.errors.RaiseException,match='active book'):
                async with conn.transaction():
                    await conn.execute('''INSERT INTO shadow_book(id,wallet,source_run_id,variant_id,book_hash,manifest)
                        VALUES(%s,%s,%s,%s,%s,%s)''',(manifest['id'],settings.trading_wallet_address,facts['run_id'],
                            facts['variant_id'],shadow.digest(manifest),Jsonb(manifest)))


@pytest.mark.asyncio
async def test_held_inventory_cannot_be_closed_or_hidden_by_forged_terminal_receipt(settings):
    settings,book,mint=await setup_book(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        at=datetime.now(timezone.utc)
        target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='a'*64,
            decision_at=at,available_at=at,ranked=[shadow.Ranked(mint=mint,pool=canonical_pool(mint),score='1')])
        await ops.record_target(pool,settings,identity,target)
        reservation=(await ops.reserve(pool,settings,identity,target.id,mint,1))['reservation']
        order=BuildOrder.model_validate_json(json.dumps(reservation['quote_order']))
        await asyncio.sleep(max(0,(order.not_before-datetime.now(timezone.utc)).total_seconds()))
        at=datetime.now(timezone.utc);q=accounting.Quote(id=uuid.uuid4(),order=order,build_hash='b'*64,
            available_at=at,valid_until=at+timedelta(seconds=9),minimum_output=100,origin='fixture')
        current=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'shadow_buy',
            'reservation_id':reservation['id'],'quote':q.model_dump(mode='json')},at=at)
        with pytest.raises(ValueError,match='requires_flat'):await ops.close_book(pool,settings,identity,'abandoned')
        with psycopg.connect(settings.database_dsn) as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='exact flat'):
                with conn.transaction():
                    await conn.execute('''INSERT INTO shadow_book_close(book_id,sequence,head_hash,projection_hash,
                        reason,closed_at,projection) VALUES(%s,%s,%s,%s,'abandoned',now(),%s)''',
                        (identity,current['sequence'],current['head_hash'],shadow.digest(current['state']),Jsonb(current['state']|{'positions':[]})))


@pytest.mark.asyncio
async def test_actual_evaluator_row_locks_and_empty_close_work_while_root_updates_remain_forbidden(settings):
    settings,book,_=await setup_book(settings);identity=uuid.UUID(book['id'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            conn.execute('SELECT id FROM shadow_book WHERE id=%s FOR UPDATE',(identity,))
            state=shadow.initial(book)
            conn.execute('''INSERT INTO shadow_book_close(book_id,sequence,head_hash,projection_hash,reason,closed_at,projection)
                VALUES(%s,0,%s,%s,'source_upgrade',now(),%s)''',(identity,book['book_hash'],shadow.digest(state),Jsonb(state)))
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('UPDATE shadow_book SET id=id')
        finally:conn.rollback()


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_close_receipts_remain_private_and_immutable_after_stale_column_grants(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT(projection),UPDATE(projection) ON shadow_book_close TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT projection FROM shadow_book_close','INSERT INTO shadow_book_close DEFAULT VALUES',
                "UPDATE shadow_book_close SET projection='{}'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_close_and_successor_survive_actual_isolated_dump_restore_and_corruption_is_refused(settings,tmp_path):
    settings,facts,book,_,_=await setup(settings);identity=uuid.UUID(book['id'])
    async with make_pool(settings.database_dsn) as pool:
        await ops.close_book(pool,settings,identity,'source_upgrade')
        book=await ops.open_book(pool,settings,facts['run_id'],facts['variant_id']);identity=uuid.UUID(book['id'])
        async with pool.connection() as conn:
            book,current=await ops.recover(conn,identity,lock=True)
            for _ in range(66):
                current=await ops.append(conn,book,current,uuid.uuid4(),{'kind':'clock'},datetime.now(timezone.utc))
        await ops.close_book(pool,settings,identity,'completed')
        successor=await ops.open_book(pool,settings,facts['run_id'],facts['variant_id'])
        async with pool.connection() as conn:expected=await ops.recover(conn,identity)
    dump=tmp_path/'closed-shadow.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    async with make_pool(settings.database_dsn) as pool:
        assert await ops.open_book(pool,settings,facts['run_id'],facts['variant_id'])==successor
        async with pool.connection() as conn:assert await ops.recover(conn,identity)==expected
        with psycopg.connect(settings.database_dsn) as conn:
            sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
            conn.execute(sql)
            for statement in ('DELETE FROM shadow_book_close','TRUNCATE shadow_book_close',
                "UPDATE shadow_book_close SET reason='abandoned'"):
                with pytest.raises(psycopg.errors.RaiseException):
                    with conn.transaction():conn.execute(statement)
            with pytest.raises(psycopg.errors.RaiseException,match='lifecycle guards are missing'):
                with conn.transaction():
                    conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_event_closed');conn.execute(sql)
            conn.execute('ALTER TABLE shadow_book_close DISABLE TRIGGER shadow_book_close_permanent')
            conn.execute("UPDATE shadow_book_close SET projection_hash=%s WHERE book_id=%s",('f'*64,identity))
            conn.execute('ALTER TABLE shadow_book_close ENABLE TRIGGER shadow_book_close_permanent')
            with pytest.raises(psycopg.errors.RaiseException,match='terminal receipt'):
                with conn.transaction():conn.execute(sql)
        async with pool.connection() as conn:
            with pytest.raises(ValueError,match='close_receipt_changed'):await ops.recover(conn,identity)
