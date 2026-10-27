"""Disabled signer boundaries. Public fixture primitives only; no real key/RPC."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import tempfile
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.execution import signing,activation
from peritus.execution.signing import SigningStore,SigningError,bps,quote_quality,wallet_prestate
from peritus.execution.wallet_risk_store import digest
from peritus.research.files import canonical
from test_execution_journal import node_runtime
from test_wallet_ledger import WALLET
from test_capture_boundary import ROLE,install_grants
from test_whole_execution import full_fixture
from test_research_tool_broker import address


def test_adverse_bps_never_rounds_limit_violations_down():
    assert bps(Fraction(1,200))==50
    assert bps(Fraction(1,200)+Fraction(1,10**20))==51
    assert bps(Fraction(-1,100))==0
    assert bps(Fraction(2))==10000


def test_expected_effect_contract_can_be_frozen_before_a_build_and_technical_result_exist():
    # Arbitrary typed content is hashed here; actual signer journal replay also
    # validates its full Intent schema before a key is read.
    draft={'wallet':WALLET,'side':'buy','amount':'100','minimumOutput':'50','expectedEffectsHash':'0'*64}
    frozen=signing.effect_contract(draft)
    assert signing.effect_contract(draft|{'expectedEffectsHash':frozen})==frozen
    assert signing.effect_contract(draft|{'amount':'101'})!=frozen


@pytest.mark.asyncio
async def test_original_same_bank_quote_economics_and_wallet_prestate_are_not_caller_numbers():
    from peritus.execution.acceptance import assess
    f=await full_fixture();report=assess(**f)
    quality=quote_quality(report,f['diagnostic'],f['order'],f['build'])
    assert quality['impact_bps']==50 and quality['deterioration_bps']==0
    assert quality['quote_at']==f['build'].received_at.isoformat()
    diagnostic=deepcopy(f['diagnostic']);diagnostic['amm_economic_comparison']['context']['effective_quote_reserve']='999999999'
    with pytest.raises(SigningError,match='economic_proof'):quote_quality(report,diagnostic,f['order'],f['build'])
    candidate=f['candidate'];meta=f['diagnostic']['result']['balance_metadata'];wallet=f['order'].wallet
    owned={candidate.resolved_accounts[row['account_index']]['pubkey']:
        {key:row[key] for key in ('mint','owner','program','decimals','amount')}|{'lamports':meta['pre_lamports'][row['account_index']]}
        for row in meta['pre_tokens'] if row['owner']==wallet}
    state={'wallet':wallet,'wallet_lamports':meta['pre_lamports'][0],'token_accounts':owned}
    wallet_prestate(state,candidate,f['diagnostic'])
    state['wallet_lamports']=str(int(state['wallet_lamports'])+1)
    with pytest.raises(SigningError,match='wallet_prebalance'):wallet_prestate(state,candidate,f['diagnostic'])
    state['wallet_lamports']=meta['pre_lamports'][0];state['token_accounts']={}
    with pytest.raises(SigningError,match='owned_token_prestate'):wallet_prestate(state,candidate,f['diagnostic'])


def test_funded_engineering_identity_binds_transaction_sources_without_changing_research_archive_identity(tmp_path,monkeypatch):
    monkeypatch.setattr(activation,'identities',lambda project:('a'*64,'b'*64))
    src=tmp_path/'transactions/src';src.mkdir(parents=True)
    for name in ('package.json','package-lock.json','tsconfig.json','.npmrc'):(src.parent/name).write_text('fixture')
    code=src/'signer.ts';code.write_text('first')
    first=activation.engineering_identity(tmp_path);code.write_text('second')
    assert activation.engineering_identity(tmp_path)!=first
    code.write_text('first');assert activation.engineering_identity(tmp_path)==first
    (src.parent/'package-lock.json').write_text('changed');assert activation.engineering_identity(tmp_path)!=first


def test_missing_original_intent_and_guard_fail_before_any_key_or_crypto(database,settings,monkeypatch):
    settings=settings.model_copy(update={'trading_wallet_address':WALLET})
    # A workspace-disk pytest basetemp is intentionally inside the project.
    # Signer configuration must still use an external key path, even for this
    # absent-key negative fixture. Keep production path validation unchanged.
    with tempfile.TemporaryDirectory(prefix='peritus-absent-public-key-') as external:
        store=SigningStore(settings,node_runtime(),Path(external)/'missing.json')
    def forbidden(*args):raise AssertionError('No key/crypto for missing original authority')
    monkeypatch.setattr(store,'crypto',forbidden)
    with pytest.raises(SigningError,match='configured_original_intent'):store.sign(uuid.uuid4(),uuid.uuid4(),uuid.uuid4())
    with psycopg.connect(database) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('ALTER TABLE execution_signing DISABLE TRIGGER execution_signing_guard')
    with pytest.raises(SigningError,match='original_journal_and_receipt_guards'):store.sign(uuid.uuid4(),uuid.uuid4(),uuid.uuid4())
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM execution_journal').fetchone()==(0,)


def test_legacy_intent_remains_readable_but_cannot_request_a_new_signature(settings,monkeypatch):
    from test_execution_signature import run_node
    identity=run_node(settings.database_dsn,"""import {Client} from 'pg';import {Store} from './src/store.ts';
      import {intent} from './test/fixtures.ts';
      const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();const s=new Store(c);
      const id=await s.reserve(intent('WALLET'));await s.inspect(id);await c.end();console.log(JSON.stringify(id));""".replace('WALLET',WALLET))
    with tempfile.TemporaryDirectory(prefix='peritus-absent-public-key-') as external:
        store=SigningStore(settings.model_copy(update={'trading_wallet_address':WALLET}),node_runtime(),Path(external)/'missing.json')
    def forbidden(*args):raise AssertionError('Legacy read compatibility cannot confer current signature authority')
    monkeypatch.setattr(store,'originals',forbidden);monkeypatch.setattr(store,'crypto',forbidden)
    with pytest.raises(SigningError,match='current_intent_contract_required'):store.sign(identity,uuid.uuid4(),uuid.uuid4())
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT intent->>\'version\',phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('execution_intent_v1','reserved')
        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- execution_intent_contracts_restore_v2_begin')
        end=recipe.index('  -- execution_intent_contracts_restore_v2_end',start)
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')


@pytest.mark.parametrize('identity',['peritus_lab','peritus_research','peritus_agent','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_all_existing_roles_lose_stale_signer_table_and_helper_grants(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT SELECT,INSERT,UPDATE ON execution_signing TO {ROLE}')
        conn.execute(f'GRANT EXECUTE ON FUNCTION execution_signing_valid(public.execution_signing) TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for sql in ('SELECT * FROM execution_signing','INSERT INTO execution_signing DEFAULT VALUES',
            'DELETE FROM execution_signing','SELECT execution_signing_valid(NULL::execution_signing)'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)


def test_receipt_table_permanence_and_restore_guard_are_required(database):
    with psycopg.connect(database) as conn:
        for sql in ('DELETE FROM execution_signing','TRUNCATE execution_signing CASCADE','UPDATE execution_signing SET attempt=attempt'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(sql)
        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- original_execution_signing_restore_v1_begin')
        end=recipe.index('  -- original_execution_signing_restore_v1_end',start)
        check='DO $$ BEGIN\n'+recipe[start:end]+'END $$;';conn.execute(check)
        conn.execute('ALTER TABLE execution_signing DISABLE TRIGGER execution_signing_guard')
        with pytest.raises(psycopg.errors.RaiseException,match='Original signing'):
            with conn.transaction():conn.execute(check)


@pytest.mark.asyncio
async def test_labeled_crypto_journal_atomic_commit_crash_original_recovery_and_dump_restore(settings,monkeypatch,tmp_path,address):
    """Actual public-test-key crypto and SQL, with the financial gate stubbed.

    The technical producer uses mock RPC and the owner release is hypothetical.
    originals() is deliberately replaced to isolate atomic signing/recovery.
    This is NOT acceptance of complete financial admission or funded execution.
    No SQL guard is disabled for signing, and the original technical/report,
    activated owner, risk/wallet heads and signed journal bindings are real SQL.
    """
    from solders.pubkey import Pubkey
    import test_activation as authority_fixture
    import test_wallet_ledger as wallet_fixture
    import test_wallet_reconciliation as reconciliation_fixture
    from test_whole_execution import durable
    from test_jupiter_build import order
    from test_execution_signature import run_node
    from peritus.execution.wallet_risk_store import RiskStore
    from peritus.execution.wallet_ledger_store import LedgerStore
    from peritus.execution.shadow import specification
    from peritus.execution.jupiter import BuildEvidence
    from peritus.operations import signer as service
    from peritus.execution.signer_client import SignerClient
    from peritus.execution.acceptance import original_at
    from psycopg.conninfo import make_conninfo
    from test_signer_service import install_signer_grants
    import os
    pub=bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')
    wallet=str(Pubkey.from_bytes(pub))
    for module in (authority_fixture,wallet_fixture,reconciliation_fixture):monkeypatch.setattr(module,'WALLET',wallet)
    settings,authority,_,_,release,_,risks,_,_=await authority_fixture.ready_fixture(settings,monkeypatch)
    settings=settings.model_copy(update={'trading_wallet_address':wallet})
    active=authority.activate(wallet,uuid.uuid4(),1,release,'1000000000')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        released=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release,)).fetchone()
    spec=specification(released['manifest']['configuration']);intent_id=uuid.uuid4()
    request=order('sell').model_copy(update={'wallet':wallet,'order_id':intent_id})
    draft={'version':'execution_intent_v2','wallet':wallet,'release':str(release),'targetVersion':'a'*64,
        'mint':request.mint,'side':'sell','action':'labeled_protective_exit','policyHash':released['config_hash'],
        'riskHash':digest(risks.inspect(wallet)['manifest']['policy']),'amount':'50000','minimumOutput':str(request.minimum_output),
        'reservedLamports':'3050000','reservedTokenUnits':'50000','expectedEffectsHash':'0'*64,
        'limits':{'maximumNetworkLamports':'50000','maximumRentLamports':'3000000','maximumTipLamports':'0'}}
    draft['expectedEffectsHash']=signing.effect_contract(draft)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('''INSERT INTO execution_intent(id,identity_hash,wallet,intent,intent_hash,head_hash)
            VALUES(%s,%s,%s,%s,%s,%s)''',(intent_id,digest([draft[k] for k in ('wallet','release','targetVersion','mint','side','action')]),
                wallet,Jsonb(draft),digest(draft),digest(draft)))
    facts={'source_hash':released['source_hash'],'spec':spec,'run_id':uuid.UUID(released['manifest']['source_artifact']['run_id']),
        'variant_id':released['variant_id']}
    settings,_,final,_,original,calls=await durable(settings,method='sell',request=request,facts=facts)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        q=conn.execute('''SELECT q.* FROM jupiter_request q JOIN execution_account_probe p ON p.request_id=q.id
            JOIN execution_simulation_attempt m ON m.probe_id=p.id WHERE m.id=%s''',(final['measurement_id'],)).fetchone()
        build=BuildEvidence.model_validate_json(canonical(q['evidence']))
        risk_root,_=risks.load(conn,wallet);wallet_root,_=LedgerStore(settings.database_dsn).load(conn,wallet)
    def js_clock(at):return at.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
    candidate=final['prepared'];journal_candidate={'messageHash':candidate.message_hash,'unsignedWireHash':candidate.wire_hash,
        'effectsHash':draft['expectedEffectsHash'],'lastValidBlockHeight':candidate.last_valid_block_height}
    commands=[{'kind':'quoted','quote':{'quoteHash':build.digest,'quotedAt':js_clock(build.received_at),
        'expiresAt':js_clock(build.received_at+timedelta(seconds=5))}},{'kind':'simulated','candidate':journal_candidate}]
    script="""import {Client} from 'pg';import {Store} from './src/store.ts';
      const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();const s=new Store(c);
      for(const command of COMMANDS)await s.append(INTENT,crypto.randomUUID(),command);await c.end();console.log(true);"""
    script=script.replace('COMMANDS',json.dumps(commands)).replace('INTENT',json.dumps(str(intent_id)))
    run_node(settings.database_dsn,script)
    with psycopg.connect(settings.database_dsn) as conn:install_signer_grants(conn)
    signer_settings=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    with psycopg.connect(signer_settings.database_dsn,row_factory=dict_row) as conn:
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        assert original_at(conn,uuid.UUID(final['id']),at,current=True,config=settings.config_file.parent)==original
    event_id=uuid.uuid4();private_dir=tempfile.TemporaryDirectory(prefix='.peritus-public-sign-fixture-',dir=Path.home())
    try:
        key=Path(private_dir.name)/'public-rfc8032.json'
        seed=bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
        key.write_text(json.dumps(list(seed+pub)));key.chmod(0o600)
        store=SigningStore(signer_settings,node_runtime(),key)
        admission=(original,final,build,{'revision':active['revision'],'event_hash':active['event_hash']},
            {'numerically_admissible':True},wallet_root,risk_root)
        monkeypatch.setattr(store,'originals',lambda *_:admission)
        crypto=store.crypto
        captured=[]
        def interrupted(body):
            captured.append(crypto(body))
            raise RuntimeError('labeled_crash_after_public_fixture_crypto')
        monkeypatch.setattr(store,'crypto',interrupted)
        with pytest.raises(RuntimeError,match='labeled_crash'):store.sign(intent_id,final['id'],event_id)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
            assert conn.execute("SELECT count(*) FROM execution_journal WHERE payload->'command'->>'kind'='signed'").fetchone()==(0,)
        # The SQL backstop refuses a valid signed event if its original signing
        # receipt is accidentally omitted, even with an owner test connection.
        with pytest.raises(psycopg.errors.RaiseException,match='commit atomically'):
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                root=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(intent_id,)).fetchone()
                signed=captured[0]
                conn.execute('''INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
                    VALUES(%s,%s,%s,%s,%s,%s,%s)''',(uuid.uuid4(),intent_id,root['sequence']+1,root['head_hash'],
                        Jsonb(signed['payload']),signed['canonical_payload'],signed['event_hash']))
        def not_yet_committed(body):
            value=crypto(body)
            with psycopg.connect(settings.database_dsn) as conn:
                assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
            return value
        monkeypatch.setattr(store,'crypto',not_yet_committed)
        sign=store.sign;failures=[]
        def traced(*args):
            try:return sign(*args)
            except Exception as error:
                failures.append(error);raise
        monkeypatch.setattr(store,'sign',traced)
        async with service.endpoint(settings,address,os.getuid(),store):
            reply=await SignerClient(os.getuid(),address).call({'version':'execution_signer_v1','action':'sign',
                'intent_id':str(intent_id),'final_id':final['id'],'event_id':str(event_id)})
            if reply['status']!='completed' and failures:raise failures[0]
            assert reply['status']=='completed',reply
            first=reply['result']
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            before=conn.execute('SELECT * FROM execution_signing').fetchall()
            assert len(before)==1 and conn.execute('SELECT execution_signing_valid(s) AS value FROM execution_signing s').fetchone()['value']
        authority.restrict(wallet,uuid.uuid4(),2,'halted')
        def forbidden(*args):raise AssertionError('Original recovery must not read a key, recalculate authority or refresh a clock')
        monkeypatch.setattr(store,'crypto',forbidden);monkeypatch.setattr(store,'originals',forbidden)
        assert store.sign(intent_id,final['id'],event_id)==first|{'deduplicated':True}
        with pytest.raises(SigningError,match='identity_reused'):store.sign(intent_id,uuid.uuid4(),event_id)
        dump=tmp_path/'signing.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
        assert done.returncode==0,done.stderr.decode()
        with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
            assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
        done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
        assert done.returncode==0,done.stderr.decode()
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert conn.execute('SELECT * FROM execution_signing').fetchall()==before
            recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- original_execution_signing_restore_v1_begin')
            end=recipe.index('  -- original_execution_signing_restore_v1_end',start)
            conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        assert store.sign(intent_id,final['id'],event_id)==first|{'deduplicated':True}
    finally:private_dir.cleanup()
