"""Independent published public-byte witness; no private key or signing."""
import base64
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.message import to_bytes_versioned
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from peritus.research.files import canonical
from test_execution_journal import node_runtime,node_env

FIXTURE=Path('transactions/test/fixtures/published-v0.json')


def run_node(database,script,*args):
    done=subprocess.run([node_runtime(),'--input-type=module','-e',script,*args],cwd='transactions',env=node_env(database),capture_output=True,text=True,timeout=15)
    assert done.returncode==0,done.stdout+done.stderr
    return json.loads(done.stdout)


def prepare(database,wallet,action='fixture',*,mint=None):
    script="""
      import {readFileSync} from 'node:fs';import {Client} from 'pg';import {randomUUID} from 'node:crypto';
      import {Store} from './src/store.ts';import {sha} from './src/journal.ts';import {intent,quote} from './test/fixtures.ts';
      const config=JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG);if(config.database!=='peritus_test')throw Error('test_only');
      const pub=JSON.parse(readFileSync('./test/fixtures/published-v0.json','utf8'));
      const bytes=Buffer.from(pub.transaction_base64,'base64'), unsigned=Buffer.from(bytes);unsigned.fill(0,1,65);
      const c=new Client(config);await c.connect();const s=new Store(c), id=await s.reserve({...intent(process.argv[1]),action:process.argv[2],...(process.argv[3] ? {mint:process.argv[3]} : {})});
      await s.append(id,randomUUID(),quote(new Date().toISOString()));await s.append(id,randomUUID(),{kind:'simulated',candidate:{
        messageHash:pub.message_sha256,unsignedWireHash:sha(unsigned),effectsHash:'4'.repeat(64),lastValidBlockHeight:100}});
      await c.end();console.log(JSON.stringify({id}));
    """
    return run_node(database,script,wallet,action,mint or '')['id']


def raw_signed(conn,identity,wire):
    root=conn.execute('SELECT * FROM execution_intent WHERE id=%s FOR UPDATE',(identity,)).fetchone()
    previous=conn.execute('SELECT payload FROM execution_journal WHERE intent_id=%s ORDER BY sequence DESC LIMIT 1',(identity,)).fetchone()['payload']['projection']
    at=datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
    p=previous|{'phase':'signed','wire':wire,'lastAt':at};payload={'command':{'kind':'signed','wire':wire},'at':at,'projection':p}
    encoded=canonical(payload).decode();h=hashlib.sha256((root['head_hash']+'\n'+encoded).encode()).hexdigest()
    conn.execute('''INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
        VALUES(%s,%s,%s,%s,%s,%s,%s)''',(uuid.uuid4(),identity,root['sequence']+1,root['head_hash'],Jsonb(payload),encoded,h))


def public_wire():
    p=json.loads(FIXTURE.read_text())
    return {'transactionBase64':p['transaction_base64'],'signatureBase64':p['signature_base64'],'wireHash':p['wire_sha256']}


def test_public_v0_layout_and_real_signature_match_independent_pinned_python_sdk(database):
    p=json.loads(FIXTURE.read_text());wire=base64.b64decode(p['transaction_base64'],validate=True)
    tx=VersionedTransaction.from_bytes(wire);message=to_bytes_versioned(tx.message)
    assert len(wire)<=1232 and len(tx.signatures)==1 and message[0]==128
    assert tx.signatures[0].verify(tx.message.account_keys[0],message)
    assert str(tx.signatures[0])==p['signature'] and str(tx.message.account_keys[0])==p['wallet']
    assert hashlib.sha256(wire).hexdigest()==p['wire_sha256'] and hashlib.sha256(message).hexdigest()==p['message_sha256']
    script="""
      import {readFileSync} from 'node:fs';import {decodeV0Message} from './src/signature.ts';
      const p=JSON.parse(readFileSync('./test/fixtures/published-v0.json','utf8'));
      console.log(JSON.stringify(decodeV0Message(Buffer.from(p.transaction_base64,'base64').subarray(65))));
    """
    node=run_node(database,script);m=tx.message
    assert node=={'version':0,'payer':p['wallet'],'staticAccounts':[str(x) for x in m.account_keys],
        'readonlyUnsigned':m.header.num_readonly_unsigned_accounts,'blockhash':str(m.recent_blockhash),
        'instructions':[{'programIdIndex':x.program_id_index,'accounts':list(x.accounts),'dataBase64':base64.b64encode(x.data).decode()} for x in m.instructions],
        'lookups':[{'key':str(x.account_key),'writableIndexes':list(x.writable_indexes),'readonlyIndexes':list(x.readonly_indexes)} for x in m.address_table_lookups],
        'resolvedAccountCount':len(m.account_keys)+sum(len(x.writable_indexes)+len(x.readonly_indexes) for x in m.address_table_lookups)}


def test_sql_binds_signature_metadata_candidate_and_raw_bytes_and_refuses_null_wire(database):
    p=json.loads(FIXTURE.read_text());identity=prepare(database,p['wallet'])
    with psycopg.connect(database,row_factory=dict_row) as conn:
        altered=public_wire()|{'signatureBase64':base64.b64encode(b'\x02'*64).decode()}
        changed=bytearray(base64.b64decode(p['transaction_base64']));changed[-2]^=1
        changed={'transactionBase64':base64.b64encode(changed).decode(),'signatureBase64':p['signature_base64'],'wireHash':hashlib.sha256(changed).hexdigest()}
        for forged in (altered,changed,None,{},public_wire()|{'wireHash':42}):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():raw_signed(conn,identity,forged)
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(identity,)).fetchone()
        assert root['sequence']==2 and root['phase']=='simulated'
        raw_signed(conn,identity,public_wire())
        assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()['phase']=='signed'


def test_upgrade_audit_refuses_duplicate_historic_claims_and_preserves_original_evidence(database):
    p=json.loads(FIXTURE.read_text());a=prepare(database,p['wallet']);b=prepare(database,str(Pubkey.new_unique()))
    with psycopg.connect(database,row_factory=dict_row) as conn:
        # Labeled older-schema fixture, only inside serialized peritus_test.
        conn.execute('DROP INDEX execution_physical_signature_once')
        raw_signed(conn,a,public_wire());raw_signed(conn,b,public_wire())
        before=conn.execute('SELECT id,event_hash,payload FROM execution_journal ORDER BY id').fetchall()
        source=Path('db/migrations/068_execution_signature_identity.sql').read_text()
        block=re.search(r'DO \$\$ BEGIN.*?END \$\$;',source,re.S).group()
        with pytest.raises(psycopg.errors.RaiseException,match='Duplicate historical signature'):
            with conn.transaction():conn.execute(block)
        assert conn.execute('SELECT id,event_hash,payload FROM execution_journal ORDER BY id').fetchall()==before
