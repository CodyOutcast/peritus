"""Labeled weekly owner handover; hypothetical research, real book/control gates."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import subprocess
import shutil
import uuid

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import activation,handover,wallet_risk as risk
from peritus.execution.wallet_risk_store import digest
from peritus.operations import execution_control as control
from peritus.research import revalidation as rv,releases
from peritus.research.evaluation_spec import fixed_bindings
from peritus.research.qualification import risk_manifest,source_model
from peritus.research.spec import StudySpec
from peritus.research.revalidation_spec import RevalidationSpec
from test_activation import ready_fixture
from test_wallet_ledger import WALLET
from test_revalidation import report,book


def status(source):return control.HandoverStatus(id=uuid.uuid4(),engineering_hash=source,wallet=WALLET,action='handover_status')


def adoption(source,release,preview):
    selection=preview['selection']
    return risk.AdoptionRequest(id=uuid.uuid4(),engineering_hash=source,wallet=WALLET,action='adopt_release',
        expected_revision=selection['revision'],release_id=release,risk_head_hash=selection['risk_head_hash'],
        wallet_head_hash=selection['wallet_head_hash'],selection_hash=preview['selection_hash'],
        reason='Labeled current full-library weekly selection after original flat reconciliation.')


def test_weekly_clock_and_nonzero_conservative_costs_use_frozen_normalized_budgets():
    monday=datetime(2026,10,26,3,20,tzinfo=timezone.utc)
    assert not handover.weekly(monday-timedelta(microseconds=1)) and handover.weekly(monday)
    assert not handover.weekly(monday+timedelta(days=1))
    spec=StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text())
    old=spec.model_dump(mode='json');new=old|{'top_n':1}
    cost=handover.switching_cost(10**9,old,new)
    assert int(cost['total_lamports'])==int(cost['unwind_allowance_lamports'])+int(cost['entry_allowance_lamports'])>0
    assert Decimal(cost['switching_cost_return'])*10**9>=int(cost['total_lamports'])
    assert int(handover.switching_cost(10**9,old,old)['entry_allowance_lamports'])>int(cost['entry_allowance_lamports'])


async def challenger(settings,incumbent):
    """Clone explicitly hypothetical source/qualification lineage in peritus_test.

    Original acceptance is not manufactured by this handover fixture. It creates
    a second labeled owner-seeded release, preserving all FK/unique constraints.
    Runtime selection/financial/owner/policy gates are never patched.
    """
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        selected=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(incumbent,)).fetchone()
        qualification=conn.execute('SELECT * FROM strategy_qualification WHERE book_id=%s',(selected['book_id'],)).fetchone()
        finalist=conn.execute('SELECT * FROM finalist_commitment WHERE id=%s',(qualification['finalist_id'],)).fetchone()
        source=conn.execute('SELECT * FROM research_run WHERE id=%s',(finalist['source_run_id'],)).fetchone()
        frozen=source_model(source['config']).model_copy(update={'top_n':1})
        config=fixed_bindings(frozen,'candidate')['candidate'].model_dump(mode='json')
        ids={name:uuid.uuid4() for name in ('batch','variant','run','validation','finalist','book')}
        tables=('research_batch','strategy_variant','strategy_trial','research_run','research_artifact','validation_commitment',
            'finalist_commitment','shadow_book','shadow_session','shadow_publication','strategy_qualification')
        for table in tables:conn.execute(sql.SQL('ALTER TABLE {} DISABLE TRIGGER USER').format(sql.Identifier(table)))
        def insert(table,row,**changes):
            row=dict(row)|changes
            conn.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(table),
                sql.SQL(',').join(map(sql.Identifier,row)),sql.SQL(',').join(sql.Placeholder() for _ in row)),
                [Jsonb(value) if isinstance(value,(dict,list)) else value for value in row.values()])
            return row
        batch=conn.execute('SELECT * FROM research_batch WHERE id=%s',(qualification['batch_id'],)).fetchone()
        shifts={key:value-timedelta(days=7) for key,value in batch.items() if isinstance(value,datetime) and key!='created_at'}
        insert('research_batch',batch,id=ids['batch'],**shifts)
        variant=conn.execute('SELECT * FROM strategy_variant WHERE id=%s',(selected['variant_id'],)).fetchone()
        insert('strategy_variant',variant,id=ids['variant'],config=config,config_hash=digest(config))
        trial=conn.execute('SELECT * FROM strategy_trial WHERE batch_id=%s AND variant_id=%s',(batch['id'],selected['variant_id'])).fetchone()
        insert('strategy_trial',trial,batch_id=ids['batch'],variant_id=ids['variant'])
        insert('research_run',source,id=ids['run'],identity_hash=digest(['labeled-handover',str(ids['run'])]),
            relative_path='research/runs/'+str(ids['run']),variant_id=ids['variant'],batch_id=ids['batch'],
            config=frozen.model_dump(mode='json'),config_hash=frozen.digest)
        artifacts=[]
        for artifact in conn.execute('SELECT * FROM research_artifact WHERE run_id=%s',(source['id'],)).fetchall():
            relative=artifact['relative_path'].replace(str(source['id']),str(ids['run']))
            original_path=settings.data_dir/artifact['relative_path'];target=settings.data_dir/relative
            if original_path.is_file():
                target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(original_path,target)
            artifacts.append(insert('research_artifact',artifact,run_id=ids['run'],relative_path=relative))
        validation=conn.execute('SELECT * FROM validation_commitment WHERE batch_id=%s',(batch['id'],)).fetchone()
        insert('validation_commitment',validation,id=ids['validation'],batch_id=ids['batch'],variant_id=ids['variant'],
            relative_path='research/requests/'+str(ids['validation'])+'/source.tar.gz')
        insert('finalist_commitment',finalist,id=ids['finalist'],batch_id=ids['batch'],variant_id=ids['variant'],source_run_id=ids['run'],
            relative_path=next(item['relative_path'] for item in artifacts if item['name']=='source.tar.gz'))
        shadow=conn.execute('SELECT * FROM shadow_book WHERE id=%s',(selected['book_id'],)).fetchone()
        manifest=deepcopy(shadow['manifest'])|{'id':str(ids['book']),'source_run_id':str(ids['run']),
            'variant_id':str(ids['variant']),'spec':config,'config_hash':digest(config)}
        insert('shadow_book',shadow,id=ids['book'],source_run_id=ids['run'],variant_id=ids['variant'],manifest=manifest,book_hash=digest(manifest))
        session=conn.execute('SELECT * FROM shadow_session WHERE book_id=%s',(selected['book_id'],)).fetchone()
        insert('shadow_session',session,book_id=ids['book'],finalist_id=ids['finalist'])
        published=conn.execute('SELECT * FROM shadow_publication WHERE book_id=%s',(selected['book_id'],)).fetchone()
        insert('shadow_publication',published,book_id=ids['book'],finalist_id=ids['finalist'])
        evidence=deepcopy(qualification['evidence'])|{'book_id':str(ids['book']),'finalist_id':str(ids['finalist']),
            'variant_id':str(ids['variant']),'batch_id':str(ids['batch']),'config_hash':digest(config),
            'configuration':config,'risk':risk_manifest(fixed_bindings(frozen,'candidate')['candidate'])}
        verdict=deepcopy(qualification['report'])|{'book_id':str(ids['book']),'finalist_id':str(ids['finalist']),
            'variant_id':str(ids['variant']),'batch_id':str(ids['batch']),'config_hash':digest(config),'evidence_hash':digest(evidence)}
        q=insert('strategy_qualification',qualification,book_id=ids['book'],finalist_id=ids['finalist'],variant_id=ids['variant'],
            batch_id=ids['batch'],config_hash=digest(config),evidence=evidence,evidence_hash=digest(evidence),report=verdict,report_hash=digest(verdict))
        for table in tables:conn.execute(sql.SQL('ALTER TABLE {} ENABLE TRIGGER USER').format(sql.Identifier(table)))
        artifact=next(row|{'run_id':ids['run']} for row in artifacts if row['name']=='source.tar.gz')
        value=releases.manifest(q,config,batch['policy'],artifact)
        conn.execute('''INSERT INTO strategy_release(id,book_id,variant_id,source_hash,config_hash,qualification_hash,manifest,manifest_hash)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(uuid.UUID(value['id']),ids['book'],ids['variant'],selected['source_hash'],digest(config),
            q['report_hash'],Jsonb(value),digest(value)))
    identity=uuid.UUID(value['id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:job=await rv.enqueue(conn,settings,identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM research_run_job WHERE id=%s',(job,)).fetchone()
        spec=RevalidationSpec.model_validate(original['revalidation_spec']);value=report(spec);value['outcome']='exploratory_only'
        for name,case in value['summary']['cases'].items():
            case['books']['candidate']['summary']=book(spec,pnl='3' if name=='baseline' else '2',recent='0.9')
            case['books']['candidate']['summary']['trade_statistics']['sqn']=40
        for table in ('research_run_job','research_job_assignment','research_job_result'):conn.execute(sql.SQL('ALTER TABLE {} DISABLE TRIGGER USER').format(sql.Identifier(table)))
        conn.execute("UPDATE research_run_job SET state='completed',attempt=1,run_id=%s,finished_at=clock_timestamp() WHERE id=%s",(ids['run'],job))
        conn.execute("INSERT INTO research_job_assignment(job_id,catalog,catalog_hash,catalog_byte_size,dataset_hash,inputs) VALUES(%s,'{}',%s,2,%s,'{}')",(job,digest({}),value['dataset_hash']))
        conn.execute("INSERT INTO research_job_result(job_id,run_id,report,report_hash,outputs,ordinal) VALUES(%s,%s,%s,%s,'{}',2)",(job,ids['run'],Jsonb(value),digest(value)))
        for table in ('research_run_job','research_job_assignment','research_job_result'):conn.execute(sql.SQL('ALTER TABLE {} ENABLE TRIGGER USER').format(sql.Identifier(table)))
        assessment=rv.assess(value,spec,job_id=job,report_hash=digest(value));assert assessment['eligible'],assessment
        conn.execute('INSERT INTO strategy_revalidation(job_id,release_id,ends_at,report_hash,assessment,assessment_hash) VALUES(%s,%s,%s,%s,%s,%s)',
            (job,identity,spec.ends_at,digest(value),Jsonb(assessment),digest(assessment)))
    return identity


async def configured(settings,monkeypatch,*,allow=True):
    settings,authority,envelope,_,incumbent,wallet,risks,_,_=await ready_fixture(settings,monkeypatch)
    replacement=await challenger(settings,incumbent);revision=1
    if allow:
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(replacement,)).fetchone()
        values=envelope.model_dump(mode='json');values['releases'][str(replacement)]=row['manifest_hash']
        authority.approve(uuid.uuid4(),revision,values);revision+=1
    authority.activate(WALLET,uuid.uuid4(),revision,incumbent,'1000000000');revision+=1
    authority.restrict(WALLET,uuid.uuid4(),revision,'reduce_only');revision+=1
    return settings,authority,envelope,incumbent,replacement,wallet,risks,revision


@pytest.mark.asyncio
async def test_weekly_owner_adopts_selected_policy_without_reset_or_automatic_activation_and_restores(settings,monkeypatch,tmp_path):
    if not handover.weekly(datetime.now(timezone.utc)):pytest.skip('Real SQL Monday adoption window; no runtime clock override')
    settings,authority,envelope,incumbent,replacement,wallet,risks,_=await configured(settings,monkeypatch)
    # A real persistent stop is retained by adoption; new rules are not a risk
    # clearance. Refresh the original complete flat wallet after invalidation.
    risks.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'a'*64})
    from test_wallet_reconciliation import make_proof
    proof=make_proof(slot=21,from_slot=20);proof['core']['response']['value'][0]['lamports']=1000000000
    reconciled=wallet.reconcile(WALLET,uuid.uuid4(),proof);risks.record_wallet(WALLET,uuid.uuid4(),reconciled['event_id'])
    before_wallet=wallet.inspect(WALLET);before_risk=risks.inspect(WALLET)
    preview=control.run_request(settings.database_dsn,status(envelope.engineering_hash),Path('config'))['receipt']
    assert len(preview['selection']['library'])==2 and preview['selection']['decision']['candidate']==str(replacement)
    assert preview['selection']['compared_incumbent']==str(incumbent)
    request=adoption(envelope.engineering_hash,replacement,preview)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures=[workers.submit(control.run_request,settings.database_dsn,request,Path('config')) for _ in range(2)]
        results=[future.result(timeout=15) for future in futures]
    assert sorted(item['receipt']['deduplicated'] for item in results)==[False,True]
    result=next(item for item in results if not item['receipt']['deduplicated'])
    assert result['receipt']['state']['mode']=='reduce_only' and result['receipt']['state']['capital_lamports']=='1000000000'
    assert wallet.inspect(WALLET)==before_wallet
    after=risks.inspect(WALLET);assert after['manifest']==before_risk['manifest'] and after['sequence']==before_risk['sequence']+1
    assert after['state']['adopted_policy']['top_n']==1 and before_risk['manifest']['policy']['top_n']!=1
    assert {k:v for k,v in after['state'].items() if k not in ('last_at','adopted_policy')}=={k:v for k,v in before_risk['state'].items() if k!='last_at'}
    assert after['state']['latched_reasons']==['effect_discrepancy']
    with pytest.raises(ValueError,match='current_mode_refused'):authority.activate(WALLET,uuid.uuid4(),5,replacement,'1000000000')
    authority.restrict(WALLET,uuid.uuid4(),5,'halted')
    with pytest.raises(ValueError,match='persistent_risk_stop'):authority.activate(WALLET,uuid.uuid4(),6,replacement,'1000000000')
    assert control.run_request(settings.database_dsn,request,Path('config'))['receipt']==result['receipt']|{'deduplicated':True}
    consumed=control.run_request(settings.database_dsn,status(envelope.engineering_hash),Path('config'))['receipt']
    assert consumed['selection']['adopted_this_week']==str(request.id)
    with pytest.raises(ValueError,match='weekly_adoption_allowance_consumed'):
        control.run_request(settings.database_dsn,adoption(envelope.engineering_hash,incumbent,consumed),Path('config'))
    dump=tmp_path/'adopted-policy.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    assert risks.inspect(WALLET)==after and wallet.inspect(WALLET)==before_wallet
    assert control.run_request(settings.database_dsn,request,Path('config'))['receipt']['deduplicated']
    with psycopg.connect(settings.database_dsn) as conn:
        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- weekly_policy_adoption_restore_v1_begin')
        end=recipe.index('  -- weekly_policy_adoption_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        assert conn.execute("SELECT count(*) FROM execution_control_event WHERE command->>'action'='adopt_release'").fetchone()==(1,)


@pytest.mark.asyncio
async def test_restricted_executor_has_no_policy_adoption_or_owner_command_authority(settings,monkeypatch):
    from test_capture_boundary import ROLE
    from psycopg.conninfo import make_conninfo
    from peritus.execution.wallet_risk_store import RiskStore
    settings,_,envelope,_,replacement,_,risks,_=await configured(settings,monkeypatch)
    preview=control.run_request(settings.database_dsn,status(envelope.engineering_hash),Path('config'))['receipt']
    request=adoption(envelope.engineering_hash,replacement,preview)
    before=risks.inspect(WALLET)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    dsn=make_conninfo(settings.database_dsn,options='-c role='+ROLE)
    with pytest.raises(PermissionError,match='owner_execution_database_identity'):control.run_request(dsn,request,Path('config'))
    with pytest.raises(ValueError,match='operator_database_identity'):
        RiskStore(dsn).append(WALLET,uuid.uuid4(),{'kind':'adopt_policy','policy':before['manifest']['policy'],
            'previous_policy_hash':digest(before['manifest']['policy']),'owner_request':request.model_dump(mode='json')},operator=True)
    assert risks.inspect(WALLET)==before


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['wallet_head','selection','winner','envelope','pending_library','incomplete_wallet','risk_guard'])
async def test_adoption_refuses_changed_scope_unauthorized_winner_and_incomplete_evidence_without_reset(settings,monkeypatch,fault):
    if not handover.weekly(datetime.now(timezone.utc)):pytest.skip('Real SQL Monday adoption window; no runtime clock override')
    settings,authority,envelope,incumbent,replacement,wallet,risks,revision=await configured(settings,monkeypatch,allow=fault!='envelope')
    before=risks.inspect(WALLET);original_wallet=wallet.inspect(WALLET)
    if fault=='pending_library':
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test';conn.execute('ALTER TABLE research_run_job DISABLE TRIGGER USER')
            conn.execute("UPDATE research_run_job SET state='queued',finished_at=NULL WHERE release_id=%s",(replacement,))
            conn.execute('ALTER TABLE research_run_job ENABLE TRIGGER USER')
        with pytest.raises(ValueError,match='full_library_terminal'):control.run_request(settings.database_dsn,status(envelope.engineering_hash),Path('config'))
        return
    if fault=='incomplete_wallet':
        risks.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart','evidence_hash':'b'*64})
        with pytest.raises(ValueError,match='fresh_flat'):control.run_request(settings.database_dsn,status(envelope.engineering_hash),Path('config'))
        return
    preview=control.run_request(settings.database_dsn,status(envelope.engineering_hash),Path('config'))['receipt']
    request=adoption(envelope.engineering_hash,replacement,preview)
    if fault=='wallet_head':request=request.model_copy(update={'wallet_head_hash':'a'*64})
    elif fault=='selection':request=request.model_copy(update={'selection_hash':'a'*64})
    elif fault=='winner':request=request.model_copy(update={'release_id':incumbent})
    elif fault=='risk_guard':
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER execution_policy_adoption_guard')
    with pytest.raises(ValueError):control.run_request(settings.database_dsn,request,Path('config'))
    assert wallet.inspect(WALLET)==original_wallet and risks.inspect(WALLET)==before
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM execution_control_event WHERE command->>'action'='adopt_release'").fetchone()==(0,)
        assert conn.execute('SELECT execution_revision,execution_release_id FROM control').fetchone()==(revision,incumbent)


@pytest.mark.asyncio
async def test_native_new_entry_uses_adopted_policy_on_the_existing_risk_book(settings,monkeypatch):
    if not handover.weekly(datetime.now(timezone.utc)):pytest.skip('Real SQL Monday adoption window; no runtime clock override')
    from test_execution_coordinator import native_wallet,WalletBank
    from test_capture_boundary import ROLE
    from test_execution_journal import node_runtime
    from psycopg.conninfo import make_conninfo
    from peritus.execution.coordinator import Coordinator
    import httpx
    from pydantic import SecretStr
    settings,authority,incumbent,wallet,risks,_,proof,_,_,mint,_=await native_wallet(settings,monkeypatch)
    policy=deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0;policy['collection']['local_disk_floor_bytes']=1024**2
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-rpc'),'jupiter_api_key':SecretStr('fixture-build')})
    actual=settings.trading_wallet_address
    replacement=await challenger(settings,incumbent)
    authority.restrict(actual,uuid.uuid4(),2,'disabled')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        root=authority.root(conn);value=deepcopy(root['execution_envelope'])
        value['releases'][str(replacement)]=conn.execute('SELECT manifest_hash FROM strategy_release WHERE id=%s',(replacement,)).fetchone()['manifest_hash']
    authority.approve(uuid.uuid4(),3,value);authority.activate(actual,uuid.uuid4(),4,incumbent,'1000000000')
    authority.restrict(actual,uuid.uuid4(),5,'halted')
    settings=settings.model_copy(update={'trading_wallet_address':root['execution_wallet']})
    configured_wallet=settings.trading_wallet_address
    # Native fixture uses the published crypto wallet; all owner commands must
    # retain that actual address rather than the generic accounting fixture.
    source=activation.engineering_identity(Path.cwd())
    preview_request=control.HandoverStatus(id=uuid.uuid4(),engineering_hash=source,wallet=configured_wallet,action='handover_status')
    preview=control.run_request(settings.database_dsn,preview_request,Path('config'))['receipt']
    selection=preview['selection']
    request=risk.AdoptionRequest(id=uuid.uuid4(),engineering_hash=source,wallet=configured_wallet,action='adopt_release',
        expected_revision=6,release_id=replacement,risk_head_hash=selection['risk_head_hash'],wallet_head_hash=selection['wallet_head_hash'],
        selection_hash=preview['selection_hash'],reason='Labeled native entry consumes adopted policy without a new book.')
    control.run_request(settings.database_dsn,request,Path('config'))
    authority.activate(configured_wallet,uuid.uuid4(),7,replacement,'1000000000')
    before=risks.inspect(configured_wallet);assert before['state']['adopted_policy']['top_n']==1
    bank=WalletBank(proof);methods=[]
    async def respond(http):
        import json
        body=json.loads(http.content);methods.append(body['method'])
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':bank.response(body['method'],body['params'])})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    execution=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    async with make_pool(execution.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await Coordinator(execution,node_runtime()).step(pool,client=client)
        assert result['state']=='entry_prepared',result
    after=risks.inspect(configured_wallet);assert after['manifest']==before['manifest']
    with psycopg.connect(settings.database_dsn) as conn:
        intent=conn.execute('SELECT intent FROM execution_intent WHERE id=%s',(uuid.UUID(result['intent_id']),)).fetchone()[0]
        assert intent['riskHash']==digest(after['state']['adopted_policy']) and intent['release']==str(replacement)
        assert conn.execute('SELECT count(*) FROM execution_risk_book').fetchone()==(1,)
        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
