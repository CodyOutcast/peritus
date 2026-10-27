"""Owner compatibility handover of actual immutable books; no live I/O or key."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tarfile
import uuid

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from peritus.execution import activation,source_review
from peritus.execution import wallet_ledger_store as wallet_module,wallet_risk_store as risk_module
from peritus.operations import execution_control as control
from test_capture_boundary import ROLE,install_grants
from test_execution_control import stopped_fixture
from test_wallet_ledger import WALLET


def new_source(monkeypatch,wallet='3',risk='4',engineering='e'):
    # Labeled metadata identities simulate a compatible reviewed binary change.
    # Actual original wallet/risk/reconciliation/replay math is never stubbed.
    monkeypatch.setattr(wallet_module,'review_identity',lambda:wallet*64)
    monkeypatch.setattr(risk_module,'review_identity',lambda:risk*64)
    monkeypatch.setattr(activation,'engineering_identity',lambda project:engineering*64)
    monkeypatch.setattr(control,'engineering_identity',lambda project:engineering*64)


def command(engineering,wallet,risk,*,revision=2,sequence=0,previous=source_review.ZERO):
    return control.ReviewSource(id=uuid.uuid4(),engineering_hash=engineering*64,wallet=WALLET,
        action='review_source',expected_revision=revision,wallet_head_hash=wallet['head_hash'],risk_head_hash=risk['head_hash'],
        expected_review_sequence=sequence,previous_review_hash=previous,review_evidence_hash='a'*64,
        reason='Labeled compatible source review; original replay and permanent financial state retained.')


async def old_books(settings,monkeypatch):
    monkeypatch.setattr(wallet_module,'review_identity',lambda:'1'*64)
    monkeypatch.setattr(risk_module,'review_identity',lambda:'2'*64)
    settings,authority,envelope,release,wallet,risk,_,_=await stopped_fixture(settings,monkeypatch)
    return settings,authority,envelope,wallet,risk,wallet.inspect(WALLET),risk.inspect(WALLET)


@pytest.mark.asyncio
async def test_compatible_owner_review_preserves_every_book_stop_and_original_then_continues_and_restores(settings,monkeypatch,tmp_path):
    settings,authority,envelope,wallet,risk,old_wallet,old_risk=await old_books(settings,monkeypatch)
    assert old_risk['state']['latched_reasons']==['effect_discrepancy']
    new_source(monkeypatch)
    for inspect in (wallet.inspect,risk.inspect):
        with pytest.raises(ValueError,match='unreviewed'):inspect(WALLET)
    status=control.run_request(settings.database_dsn,control.SourceReviewStatus(id=uuid.uuid4(),engineering_hash='e'*64,
        wallet=WALLET,action='source_review_status'),Path('config'))['receipt']
    assert status['wallet']['head_hash']==old_wallet['head_hash'] and status['risk']['head_hash']==old_risk['head_hash']
    assert status['wallet']['original_review_hash']=='1'*64 and status['wallet']['current_review_hash']=='3'*64
    assert status['review_sequence']==0 and not status['historical_replay_verified']
    request=command('e',old_wallet,old_risk)
    done=control.run_request(settings.database_dsn,request,Path('config'))
    assert not done['signing_authorized'] and not done['submission_authorized']
    assert wallet.inspect(WALLET)==old_wallet and risk.inspect(WALLET)==old_risk
    assert control.run_request(settings.database_dsn,request,Path('config'))['receipt']==done['receipt']|{'deduplicated':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=source_review.latest(conn,WALLET);root=authority.root(conn)
        assert row['sequence']==1 and root['execution_mode']=='halted' and root['authorized_capital']==0
        assert root['execution_engineering_hash']=='e'*64
        assert root['execution_envelope']==envelope.model_dump(mode='json')|{'engineering_hash':'e'*64}
        assert row['packet']['wallet_state_hash']==source_review.digest(old_wallet['state'])
        assert row['packet']['risk_state_hash']==source_review.digest(old_risk['state'])
    # New facts extend the existing chain; the compatibility receipt remains an
    # original prefix, never a new opening or reset of the old stop.
    risk.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart','evidence_hash':'b'*64})
    before_wallet=wallet.inspect(WALLET);before_risk=risk.inspect(WALLET)
    new_source(monkeypatch,wallet='5',risk='6',engineering='f')
    second=command('f',before_wallet,before_risk,revision=3,sequence=1,previous=row['packet_hash'])
    control.run_request(settings.database_dsn,second,Path('config'))
    assert wallet.inspect(WALLET)==before_wallet and risk.inspect(WALLET)==before_risk
    dump=tmp_path/'source-review.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    assert wallet.inspect(WALLET)==before_wallet and risk.inspect(WALLET)==before_risk
    assert control.run_request(settings.database_dsn,second,Path('config'))['receipt']['deduplicated']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert source_review.latest(conn,WALLET)['sequence']==2
        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- execution_source_review_restore_v1_begin')
        end=recipe.index('  -- execution_source_review_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
    # A downgrade cannot choose an older receipt even when its code was approved.
    new_source(monkeypatch)
    with pytest.raises(ValueError,match='current_original_compatibility'):wallet.inspect(WALLET)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['head','predecessor','active','incompatible','guard'])
async def test_handover_refuses_stale_scope_or_incompatible_history_atomically(settings,monkeypatch,fault):
    settings,authority,_,wallet,risk,old_wallet,old_risk=await old_books(settings,monkeypatch)
    new_source(monkeypatch);request=command('e',old_wallet,old_risk)
    if fault=='head':request=request.model_copy(update={'risk_head_hash':'d'*64})
    elif fault=='predecessor':request=request.model_copy(update={'previous_review_hash':'d'*64})
    elif fault=='active':
        # Explicit peritus_test owner corruption models an unsafe authority
        # mode; no financial acceptance/signature is produced by this fixture.
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            conn.execute('ALTER TABLE control DISABLE TRIGGER USER')
            conn.execute("UPDATE control SET execution_mode='reduce_only'")
            conn.execute('ALTER TABLE control ENABLE TRIGGER USER')
    elif fault=='incompatible':
        original=wallet_module.LedgerStore.project
        def changed(self,*args,**kwargs):
            state,result=original(self,*args,**kwargs)
            state=deepcopy(state);state['wallet_lamports']=str(int(state['wallet_lamports'])+1)
            return state,result
        monkeypatch.setattr(wallet_module.LedgerStore,'project',changed)
    else:
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('ALTER TABLE execution_source_review DISABLE TRIGGER execution_source_review_guard')
    with pytest.raises(ValueError):control.run_request(settings.database_dsn,request,Path('config'))
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM execution_source_review').fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM execution_control_event').fetchone()['n']==2
        assert conn.execute('SELECT head_hash FROM execution_wallet_book').fetchone()['head_hash']==old_wallet['head_hash']
        assert conn.execute('SELECT head_hash FROM execution_risk_book').fetchone()['head_hash']==old_risk['head_hash']
    # The owner replay scope is never left behind after a refused operation.
    with pytest.raises(ValueError):wallet.inspect(WALLET)


@pytest.mark.asyncio
async def test_actual_executor_cannot_use_owner_replay_or_publish_compatibility_even_with_accidental_insert(settings,monkeypatch):
    settings,_,_,_,_,_,_=await old_books(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
        conn.execute(f'GRANT INSERT ON execution_source_review TO {ROLE}')
    dsn=make_conninfo(settings.database_dsn,options='-c role='+ROLE)
    with psycopg.connect(dsn,row_factory=dict_row) as conn:
        with pytest.raises(ValueError,match='database_owner'):
            with source_review.owner_replay(conn):raise AssertionError('Runtime entered owner replay')
        with pytest.raises(psycopg.errors.RaiseException,match='database owner'):
            with conn.transaction():conn.execute('INSERT INTO execution_source_review DEFAULT VALUES')


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_collector','peritus_check'])
def test_existing_role_recipes_remove_stale_partial_source_review_power(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT SELECT(packet),INSERT(packet) ON execution_source_review TO {ROLE}')
        install_grants(conn,identity);conn.execute('SET LOCAL ROLE '+ROLE)
        for sql in ('SELECT packet FROM execution_source_review','INSERT INTO execution_source_review DEFAULT VALUES'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)


def test_actual_retained_prior_source_creates_books_that_current_source_reviews_without_reset(settings,tmp_path):
    project=Path.cwd();folder=project/'local_work/sender'
    metadata=folder/'executor-source-2c691beabe0861c6ac82c5a946e47600b3e448ff8915bba84fb0ae6d69690f2e.json'
    if not metadata.is_file():pytest.skip('Retained prior-source acceptance artifact is not distributed with portable tests')
    prior=json.loads(metadata.read_text());archive=folder/prior['archive']['name']
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==prior['archive']['sha256']
    frozen=tmp_path/'prior';frozen.mkdir();seen=set()
    with tarfile.open(archive,'r:gz') as source:
        for member in source:
            assert member.isfile() and member.name in prior['source_files'] and member.name not in seen
            seen.add(member.name);raw=source.extractfile(member).read()
            assert hashlib.sha256(raw).hexdigest()==prior['source_files'][member.name]
            target=frozen/member.name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
    assert seen==set(prior['source_files'])
    # This isolated process selects the real immutable old modules, not patched
    # review hashes. Published fixtures still label research qualification/daily
    # evidence as hypothetical; all original wallet/risk replay stays real.
    fixture=frozen/'fixture';fixture.mkdir();archive_dir=fixture/'job-archive';archive_dir.mkdir();archive_dir.chmod(0o2750)
    output=tmp_path/'original-books.json'
    script='''import asyncio,json,sys
from pathlib import Path
sys.path[:0]=[str(Path.cwd()/'src'),str(Path.cwd()/'tests')]
import pytest
from peritus.settings import load_settings
from peritus.execution import activation
from test_execution_control import stopped_fixture
from test_wallet_ledger import WALLET
settings=load_settings().model_copy(update={'database_dsn':sys.argv[1],'data_dir':Path(sys.argv[2]),
 'config_file':Path.cwd()/'config/application.toml'})
async def run():
 with pytest.MonkeyPatch.context() as patch:
  prepared,authority,envelope,release,wallet,risk,_,_=await stopped_fixture(settings,patch)
  Path(sys.argv[3]).write_text(json.dumps({'wallet':wallet.inspect(WALLET),'risk':risk.inspect(WALLET),
   'engineering_hash':activation.engineering_identity(Path.cwd())}))
asyncio.run(run())
'''
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    done=subprocess.run([sys.executable,'-I','-B','-c',script,settings.database_dsn,str(fixture),str(output)],
        cwd=frozen,capture_output=True,timeout=60,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
    assert done.returncode==0,done.stderr.decode()
    old=json.loads(output.read_text());assert old['engineering_hash']==prior['funded_engineering_hash']
    wallet=wallet_module.LedgerStore(settings.database_dsn);risk=risk_module.RiskStore(settings.database_dsn)
    with pytest.raises(ValueError,match='unreviewed'):wallet.inspect(WALLET)
    with pytest.raises(ValueError,match='unreviewed'):risk.inspect(WALLET)
    request=command('e',old['wallet'],old['risk']).model_copy(update={'engineering_hash':activation.engineering_identity(project)})
    result=control.run_request(settings.database_dsn,request,project/'config')
    assert result['receipt']['state']['mode']=='halted'
    assert wallet.inspect(WALLET)==old['wallet'] and risk.inspect(WALLET)==old['risk']


@pytest.mark.asyncio
async def test_concurrent_same_owner_request_has_one_review_and_corrupt_original_receipt_is_not_a_runtime_fallback(settings,monkeypatch):
    settings,_,_,wallet,risk,old_wallet,old_risk=await old_books(settings,monkeypatch)
    new_source(monkeypatch);request=command('e',old_wallet,old_risk)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures=[workers.submit(control.run_request,settings.database_dsn,request,Path('config')) for _ in range(2)]
        results=[future.result(timeout=15) for future in futures]
    assert sorted(result['receipt']['deduplicated'] for result in results)==[False,True]
    assert wallet.inspect(WALLET)==old_wallet and risk.inspect(WALLET)==old_risk
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        assert conn.execute('SELECT count(*) FROM execution_source_review').fetchone()==(1,)
        for sql in ('UPDATE execution_source_review SET packet=packet','DELETE FROM execution_source_review','TRUNCATE execution_source_review'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(sql)
        conn.execute('ALTER TABLE execution_source_review DISABLE TRIGGER USER')
        conn.execute("UPDATE execution_source_review SET packet_hash=repeat('9',64)")
        conn.execute('ALTER TABLE execution_source_review ENABLE TRIGGER USER')
    with pytest.raises(ValueError,match='original_chain_changed'):wallet.inspect(WALLET)


def test_boundary_preflight_detects_an_insert_only_compatibility_leak(database):
    from peritus.operations.boundary import database_checks
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,'peritus_agent')
        assert database_checks(conn,{'peritus_agent':ROLE})['peritus_agent']['passed']
        conn.execute(f'GRANT INSERT(packet) ON execution_source_review TO {ROLE}')
        result=database_checks(conn,{'peritus_agent':ROLE})['peritus_agent']
        assert not result['passed'] and result['evidence_writable'] and not result['native_sql_readable']
