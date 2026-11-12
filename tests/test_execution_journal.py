"""Run the single TS package against only the serialized peritus_test fixture."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import psycopg
import pytest

from test_capture_boundary import install_grants,ROLE


def node_runtime():
    candidate=Path('local_work/runtime/node24/node-v24.22.1-linux-x64/bin/node').resolve()
    node=str(candidate) if candidate.exists() else shutil.which('node')
    if node is None:pytest.skip('Install pinned Node 24.22.1 and npm ci in transactions; see CONTRACTS.md#execution-and-wallet')
    version=subprocess.check_output([node,'--version'],text=True).strip()
    assert version=='v24.22.1','Transaction checks require the reviewed pinned runtime'
    assert Path('transactions/node_modules/pg/package.json').exists(),'Run npm ci --ignore-scripts in transactions'
    return node


def node_env(database):
    with psycopg.connect(database) as conn:
        assert conn.info.dbname=='peritus_test'
        config={'database':conn.info.dbname,'host':conn.info.host,'port':conn.info.port,'user':conn.info.user}
    return os.environ|{'PERITUS_JOURNAL_TEST_CONFIG':json.dumps(config)}


def test_typescript_order_journal_and_original_dump_restore(database,tmp_path):
    node=node_runtime();env=node_env(database)
    result=subprocess.run([node,'--test','--test-concurrency=1','test/journal.test.ts','test/signature.test.ts','test/signing.test.ts','test/store.test.ts'],
        cwd='transactions',env=env,text=True,capture_output=True,timeout=90)
    assert result.returncode==0,result.stdout+result.stderr
    with psycopg.connect(database) as conn:
        before=conn.execute('SELECT id,intent_hash,head_hash,sequence,phase FROM execution_intent ORDER BY id').fetchall()
        events=conn.execute('SELECT id,event_hash,payload FROM execution_journal ORDER BY id').fetchall()
        assert len(before)>=7 and any(row[-1]=='finalized' for row in before)
    dump=tmp_path/'journal.dump'
    result=subprocess.run(['pg_dump','-Fc','-f',str(dump),database],capture_output=True);assert result.returncode==0,result.stderr.decode()
    with psycopg.connect(database,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    result=subprocess.run(['pg_restore','--no-owner','-d',database,str(dump)],capture_output=True);assert result.returncode==0,result.stderr.decode()
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT id,intent_hash,head_hash,sequence,phase FROM execution_intent ORDER BY id').fetchall()==before
        assert conn.execute('SELECT id,event_hash,payload FROM execution_journal ORDER BY id').fetchall()==events
        source=Path('deploy/restore-check.sh').read_text()
        start=source.index('  -- execution_journal_restore_v1_begin')
        end=source.index('  -- execution_journal_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        start=source.index('  -- execution_signature_restore_v1_begin');end=source.index('  -- execution_signature_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
    script="""
        import {Client} from 'pg';import {Store} from './src/store.ts';
        const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();
        if((await c.query('SELECT current_database() AS db')).rows[0].db!=='peritus_test')throw Error('test_database_only');
        const s=new Store(c), ids=(await c.query('SELECT id FROM execution_intent')).rows;
        for(const row of ids)await s.inspect(row.id);await c.end();
    """
    result=subprocess.run([node,'--input-type=module','-e',script],cwd='transactions',env=env,text=True,capture_output=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_current_runtime_roles_cannot_read_or_write_disabled_journal(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for table in ('execution_intent','execution_journal'):
            for sql in (f'SELECT * FROM {table}',f'INSERT INTO {table} DEFAULT VALUES',f'DELETE FROM {table}'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql)
        conn.rollback()
