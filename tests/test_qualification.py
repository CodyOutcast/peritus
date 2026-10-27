"""Original qualification mechanics; synthetic positives grant no live authority."""
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import shutil
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import qualification as q,releases
from peritus.research.gates import assess
from peritus.research.metrics import TradeStatistics
from peritus.research.policy import load_policy
from peritus.research.spec import ReplaySpec,StudySpec
from peritus.research.files import canonical,checksum
from peritus.execution import shadow_acceptance,shadow_publication
from test_shadow_publication import finished_fixture
from test_capture_boundary import ROLE,install_grants
from test_research_jobs import job_settings,queued
from test_private_evaluation import private_settings,past_commitment,add_native


def summary(n=120,days=14):
    stats=TradeStatistics();start=datetime(2026,8,1,tzinfo=timezone.utc)
    for i in range(n):stats.add((1+i%5)*1000000,1000000000,start+timedelta(days=i%days),'mint'+str(i%20))
    return {'account_currency':'SOL','counts':{'round_trips':n},'distinct_closed_mints':20,
        'trade_statistics':stats.summary(),'positions':[],'terminal_stranded_mints':[],
        'modeled_net_pnl_account':'1','maximum_drawdown_bps':100,
        'maximum_drawdown_fraction':{'loss_units':'1','peak_units':'100'}}


def evidence():
    policy=load_policy();spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    ids={key:str(uuid.uuid4()) for key in ('book_id','finalist_id','variant_id','batch_id')}
    value={'version':'original_qualification_evidence_v1',**ids,'source_hash':'a'*64,'config_hash':spec.digest,
        'policy':policy.model_dump(),'trials':[ids['variant_id']],'shadow_report_hash':'b'*64,
        'shadow':{'summary':summary(24,3),'coverage_complete':True,'begins_at':'2026-10-01T00:00:00+00:00','ends_at':'2026-10-04T00:00:00+00:00'},
        'execution':None,'configuration':spec.model_dump(),'risk':q.risk_manifest(spec),'dependencies':{'pyproject.toml':'c'*64,'uv.lock':'d'*64}}
    value['source_reviews']=[{'scope':'synthetic_positive_contract_fixture_only'}]
    for stage in ('development','validation','calibration'):
        value[stage]={'numeric_gate':assess(summary(60 if stage=='validation' else 120,7 if stage=='validation' else 14),
            'validation' if stage=='validation' else 'development',policy,coverage_complete=True,config_hash=spec.digest),
            'outcome':'exploratory_only','plateau_selected':True}
    return value


def positive_fixture():
    """Hypothetical complete trusted receipt, pure contract test only.

    This pure fixture supplies no original SQL receipt. The actual publisher
    requires the complete original prospective shadow/whole technical bridge.
    """
    value=evidence();value['execution']={k:value[k] for k in ('book_id','source_hash','config_hash','shadow_report_hash')}
    value['execution'].update(outcome='accepted',original_evidence_verified=True,operational_ok=True)
    return value


def test_numeric_success_cannot_qualify_without_complete_accepted_execution_and_operations():
    value=evidence();result=q.verdict(value)
    assert result['outcome']=='insufficient_evidence' and not result['qualification_eligible']
    assert 'accepted_execution_receipt_missing' in result['missing_reasons'] and 'operational_acceptance_missing' in result['missing_reasons']
    complete=positive_fixture();result=q.verdict(complete)
    assert result['outcome']=='qualified_for_proposal' and result['qualification_eligible'] and not result['trading_authorized']
    assert result['activation_required'] and not result['shadow_gate']['qualification_eligible']
    complete['execution']['operational_ok']=False
    assert not q.verdict(complete)['qualification_eligible']
    complete['execution']['book_id']=str(uuid.uuid4())
    with pytest.raises(ValueError,match='another original'):q.verdict(complete)


@pytest.mark.parametrize('stage',['development','validation','calibration'])
def test_original_stage_failure_or_missingness_cannot_be_overwritten_by_positive_shadow(stage):
    value=positive_fixture();value[stage]['numeric_gate']['outcome']='rejected'
    result=q.verdict(value);assert result['outcome']=='rejected' and not result['qualification_eligible']
    value[stage]=None;assert q.verdict(value)['outcome']=='insufficient_evidence'


def test_strict_drawdown_inventory_calendar_budget_and_registered_plateau_cannot_be_relaxed():
    value=positive_fixture();value['shadow']['summary']['maximum_drawdown_fraction']={'loss_units':'40000000000000000','peak_units':'100000000000000000'}
    assert 'shadow_maximum_drawdown' in q.verdict(value)['failed_reasons']
    value=positive_fixture();value['shadow']['summary']['positions']=[{'mint':'unresolved'}]
    assert 'shadow_unresolved_inventory' in q.verdict(value)['missing_reasons']
    value=positive_fixture();value['calibration']['plateau_selected']=False
    assert not q.verdict(value)['qualification_eligible']
    value=positive_fixture();value['trials']=[str(uuid.uuid4()) for _ in range(11)]
    with pytest.raises(ValueError,match='trial allowance'):q.verdict(value)
    value=positive_fixture();value['trials']*=2
    with pytest.raises(ValueError,match='trial allowance'):q.verdict(value)


async def published(settings,monkeypatch):
    settings,book=await finished_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:await shadow_publication.publish(pool,settings,book)
    return settings,book


async def fixture_loader(conn,settings,book_id):
    """Bind actual immutable DB identities, label the synthetic stage metrics."""
    value=evidence()
    p=await (await conn.execute('SELECT * FROM shadow_publication WHERE book_id=%s',(book_id,))).fetchone()
    f=await (await conn.execute('SELECT * FROM finalist_commitment WHERE id=%s',(p['finalist_id'],))).fetchone()
    b=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(f['batch_id'],))).fetchone()
    v=await (await conn.execute('SELECT * FROM validation_commitment WHERE batch_id=%s',(b['id'],))).fetchone()
    value.update(book_id=str(book_id),finalist_id=str(f['id']),variant_id=str(f['variant_id']),batch_id=str(b['id']),
        source_hash=f['source_hash'],config_hash=f['config_hash'],policy=b['policy'],shadow=p['report'],shadow_report_hash=p['report_hash'])
    value['trials']=[str(r['variant_id']) for r in await (await conn.execute('SELECT variant_id FROM strategy_trial WHERE batch_id=%s ORDER BY variant_id',(b['id'],))).fetchall()]
    for stage,c in (('development',v),('calibration',f)):
        source=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(c['source_run_id'],))).fetchone()
        artifact=await (await conn.execute("SELECT sha256 FROM research_artifact WHERE run_id=%s AND name='report.json'",(source['id'],))).fetchone()
        value[stage].update(run_id=str(source['id']),source_hash=source['source_hash'],dataset_hash=source['dataset_hash'],
            outcome=source['outcome'],report_hash=artifact['sha256'])
    value['validation']=None
    value['execution']={**await shadow_acceptance.record(conn,book_id),'original_evidence_verified':True}
    return value


@pytest.mark.asyncio
async def test_real_original_assessment_sql_publication_retry_and_db_restore_reuse_the_first_verdict(settings,monkeypatch,tmp_path):
    settings,book=await published(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE research_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
    from peritus.operations import boundary
    monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    monkeypatch.setattr(q,'collect',fixture_loader)
    first=await q.qualify(settings,book)
    assert first['outcome']=='insufficient_evidence' and not first['qualification_eligible']
    assert 'accepted_execution_receipt_missing' in first['missing_reasons']
    source=Path('deploy/restore-check.sh').read_text();start=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='065_strategy_releases.sql')")
    end=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='022_model_operations.sql')",start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        with pytest.raises(psycopg.errors.RaiseException,match='guards missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE strategy_qualification DISABLE TRIGGER strategy_qualification_guard')
                conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
    def forbidden(*a,**k):raise AssertionError('Original verdict must not be recomputed or current files consulted')
    monkeypatch.setattr(q,'collect',forbidden);monkeypatch.setattr(boundary,'check',forbidden)
    assert await q.qualify(settings,book)==first|{'deduplicated':True}
    dump=tmp_path/'qualification.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    shutil.rmtree(settings.data_dir/'evaluation')
    assert await q.qualify(settings,book)==first|{'deduplicated':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM strategy_qualification').fetchone()
        q.verify_receipt(row)
        forged=copy.deepcopy(row);forged['evidence']['trials']=[str(uuid.uuid4())]
        with pytest.raises(ValueError,match='evidence changed'):q.verify_receipt(forged)
        positive=row['report']|{'qualification_eligible':True,'outcome':'qualified_for_proposal'}
        with pytest.raises(psycopg.errors.RaiseException,match='pre-freeze batch winners'):
            with conn.transaction():conn.execute('''INSERT INTO strategy_qualification(book_id,finalist_id,variant_id,batch_id,source_hash,config_hash,
                policy_hash,shadow_report_hash,evidence,evidence_hash,report,report_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (row['book_id'],row['finalist_id'],row['variant_id'],row['batch_id'],row['source_hash'],row['config_hash'],row['policy_hash'],
                    row['shadow_report_hash'],Jsonb(row['evidence']),row['evidence_hash'],Jsonb(positive),q.digest(positive)))
        for table in ('strategy_qualification','shadow_execution_acceptance'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('DELETE FROM '+table)
        execution=conn.execute('SELECT * FROM shadow_execution_acceptance').fetchone()
        assert execution['outcome']=='insufficient_evidence'
        assert execution['evidence']['counts']=={}
        assert 'no_prospective_quote_execution_evidence' in execution['evidence']['reasons']


@pytest.mark.asyncio
async def test_sql_refuses_forged_positive_diagnostic_even_from_evaluator_and_release_stays_denied(settings,monkeypatch):
    settings,book=await published(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:await shadow_acceptance.record(conn,book)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM shadow_execution_acceptance').fetchone()
        evidence=row['evidence']|{'outcome':'accepted','execution_accepted':True,'operational_ok':True}
        with pytest.raises(psycopg.Error):
            with conn.transaction():conn.execute('''INSERT INTO shadow_execution_acceptance(id,book_id,source_hash,config_hash,shadow_report_hash,outcome,evidence,evidence_hash)
                VALUES(%s,%s,%s,%s,%s,'accepted',%s,%s)''',(uuid.uuid4(),book,row['source_hash'],row['config_hash'],row['shadow_report_hash'],Jsonb(evidence),q.digest(evidence)))
        assert conn.execute('SELECT count(*) FROM strategy_release').fetchone()['count']==0
    with pytest.raises(RuntimeError,match='original qualification'):await releases.prepare(settings,book)


def test_hypothetical_eligible_release_binds_full_evidence_policy_risk_and_is_immutable_on_disk(tmp_path):
    value=positive_fixture();policy=value['policy'];spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    source=tmp_path/'research/runs'/str(uuid.uuid4())/'input/source.tar.gz';source.parent.mkdir(parents=True);source.write_bytes(b'labeled source fixture')
    value['source_hash']=checksum(source);value['execution']['source_hash']=value['source_hash']
    report=q.verdict(value)
    original={'report':report,'evidence':value,'report_hash':q.digest(report),'evidence_hash':q.digest(value)}
    artifact={'run_id':uuid.UUID(source.parent.parent.name),'relative_path':str(source.relative_to(tmp_path)),'sha256':checksum(source),'byte_size':source.stat().st_size,
        'remote_key':'peritus/research/objects/'+checksum(source),'verified_remote_at':datetime.now(timezone.utc)}
    manifest=releases.manifest(original,spec.model_dump(),policy,artifact)
    row={k:manifest[k] for k in ('id','book_id','variant_id','source_hash','config_hash','qualification_hash')}
    row.update(manifest=manifest,manifest_hash=q.digest(manifest))
    from types import SimpleNamespace
    settings=SimpleNamespace(data_dir=tmp_path);root=tmp_path/'releases';root.mkdir(mode=0o755)
    assert releases.publish_files(settings,row,root)
    assert not releases.publish_files(settings,row,root)
    target=root/manifest['id'];assert target.stat().st_mode&0o777==0o555
    assert all(p.stat().st_mode&0o777==0o444 for p in target.iterdir())
    broken=copy.deepcopy(row);broken['manifest']['risk']['token_allocation_bps']=10000
    with pytest.raises(ValueError,match='identity'):releases.verify(broken)
    (target/'manifest.json').chmod(0o644);(target/'manifest.json').write_text('{}')
    with pytest.raises(ValueError,match='mutable'):releases.publish_files(settings,row,root)
    linked=tmp_path/'linked-runs';linked.mkdir()
    # A sibling replacement cannot redirect the administrator reader through
    # an evaluator-owned link, even if it points at identical bytes.
    other=tmp_path/'release-two';other.mkdir(mode=0o755)
    source.parent.rename(linked/'input');source.parent.symlink_to(linked/'input',target_is_directory=True)
    with pytest.raises(OSError):releases.publish_files(settings,row,other)


@pytest.mark.asyncio
async def test_loader_validates_actual_original_native_worker_report_and_requires_its_complete_archive(job_settings):
    from peritus.research import jobs
    settings=job_settings;job,candidate,_=await queued(settings)
    result=await jobs.work(settings,job)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            with pytest.raises(RuntimeError,match='complete original research archive'):
                await q.original_run(conn,settings,uuid.UUID(result['run_id']),candidate['spec'].digest if 'spec' in candidate else
                    (await (await conn.execute('SELECT config_hash FROM strategy_variant WHERE id=%s',(candidate['variant_id'],))).fetchone())['config_hash'])
        async with pool.connection() as conn:
            # Mocked archival receipt; this fixture proves loader integrity and
            # report binding, not deployment object retention.
            await conn.execute("UPDATE research_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
        async with pool.connection() as conn:
            variant=await (await conn.execute('SELECT * FROM strategy_variant WHERE id=%s',(candidate['variant_id'],))).fetchone()
            loaded=await q.original_run(conn,settings,uuid.UUID(result['run_id']),variant['config_hash'])
            assert loaded[0]['id']==uuid.UUID(result['run_id']) and loaded[1]['outcome']=='insufficient_evidence'
            artifact=await (await conn.execute("SELECT * FROM research_artifact WHERE run_id=%s AND name='manifest.json'",(result['run_id'],))).fetchone()
        path=settings.data_dir/artifact['relative_path'];path.chmod(0o600);path.write_text('{}')
        async with pool.connection() as conn:
            with pytest.raises(ValueError,match='integrity'):await q.original_run(conn,settings,uuid.UUID(result['run_id']),variant['config_hash'])


@pytest.mark.asyncio
async def test_real_qualification_loader_refuses_synthetic_stub_files_without_publishing_false_financial_verdict(settings,monkeypatch):
    settings,book=await published(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE research_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
        conn.execute("UPDATE shadow_artifact SET remote_key='peritus/research/job-objects/'||sha256,verified_remote_at=clock_timestamp()")
    from peritus.operations import boundary
    monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    with pytest.raises((KeyError,ValueError)):await q.qualify(settings,book)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM strategy_qualification').fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM strategy_release').fetchone()==(0,)


@pytest.mark.asyncio
async def test_actual_evaluator_can_insert_bound_negative_assessment_but_agent_and_collector_cannot_read_private_financial_rows(settings,monkeypatch):
    settings,book=await published(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:value=await shadow_acceptance.assess_original(conn,book)
    for identity in ('peritus_agent','peritus_collector','peritus_evaluator'):
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            try:
                conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity)
                conn.execute(f'SET LOCAL ROLE {ROLE}')
                if identity=='peritus_evaluator':
                    conn.execute('''INSERT INTO shadow_execution_acceptance(id,book_id,source_hash,config_hash,shadow_report_hash,outcome,evidence,evidence_hash)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(uuid.uuid4(),book,value['source_hash'],value['config_hash'],value['shadow_report_hash'],
                        value['outcome'],Jsonb(value),q.digest(value)))
                    assert conn.execute('SELECT outcome FROM shadow_execution_acceptance').fetchone()['outcome']=='insufficient_evidence'
                else:
                    for table in ('shadow_execution_acceptance','strategy_qualification','strategy_release'):
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            with conn.transaction():conn.execute('SELECT * FROM '+table)
            finally:conn.rollback()


def test_administrator_publication_entrypoint_refuses_nonroot_before_any_database_or_credentials(monkeypatch):
    from peritus.operations import hydrate
    monkeypatch.setattr(hydrate.os,'geteuid',lambda:1000)
    monkeypatch.setattr(hydrate,'load_settings',lambda *a:(_ for _ in ()).throw(AssertionError('No credential or config access')))
    with pytest.raises(PermissionError,match='requires root'):hydrate.publish_release(uuid.uuid4())


@pytest.mark.asyncio
async def test_validation_loader_reuses_actual_private_publication_and_requires_exact_original_report(private_settings):
    from peritus.research.evaluate import evaluate
    settings=private_settings;facts=await past_commitment(settings,'validation');await add_native(settings,facts)
    result=await evaluate(settings,facts['commitment_id'],'validation')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            c=await (await conn.execute('SELECT * FROM validation_commitment WHERE id=%s',(facts['commitment_id'],))).fetchone()
            with pytest.raises(RuntimeError,match='complete validation archive'):await q.validation_result(conn,settings,c)
        async with pool.connection() as conn:
            await conn.execute("UPDATE evaluation_artifact SET remote_key='peritus/research/objects/'||sha256,verified_remote_at=clock_timestamp()")
        async with pool.connection() as conn:
            loaded=await q.validation_result(conn,settings,c)
            assert loaded['run_id']==result['run_id'] and loaded['outcome']=='insufficient_evidence'
            artifact=await (await conn.execute("SELECT * FROM evaluation_artifact WHERE run_id=%s AND name='report.json'",(result['run_id'],))).fetchone()
        path=settings.data_dir/artifact['relative_path'];path.chmod(0o600);path.write_text('{}')
        async with pool.connection() as conn:
            with pytest.raises(ValueError,match='integrity'):await q.validation_result(conn,settings,c)


@pytest.mark.asyncio
async def test_completed_final_compute_diagnostic_remains_incomplete_and_cannot_be_relabelled(settings):
    import httpx
    from test_final_simulation import measured
    from peritus.execution import final_simulate
    settings,_,measurement,_,respond=await measured(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await final_simulate.run(pool,settings,uuid.UUID(measurement['id']),50000,client=client)
    row={'diagnostic':result['diagnostic'],'diagnostic_hash':q.digest(result['diagnostic']),
        'candidate_hash':result['prepared'].digest}
    assessed=shadow_acceptance.diagnostic(row)
    assert assessed['state']=='incomplete' and 'complete_financial_effects_not_verified' in assessed['reasons']
    assert 'pre_state_bank_identity_unproven' in assessed['reasons']
    forged=copy.deepcopy(row);forged['diagnostic']['effects_verified']=True
    forged['diagnostic_hash']=q.digest(forged['diagnostic'])
    with pytest.raises(ValueError,match='financial authority'):shadow_acceptance.diagnostic(forged)
    corrupted=copy.deepcopy(row);corrupted['diagnostic']['message_fee_lamports']='1'
    with pytest.raises(ValueError,match='checksum'):shadow_acceptance.diagnostic(corrupted)


@pytest.mark.asyncio
async def test_review_note_requires_its_actual_typed_model_result_and_original_source_report(settings,monkeypatch):
    import httpx
    from peritus.research import llm,tools
    from peritus.research.inference_contracts import ResearchReview
    from test_model_schema_repair import reply
    from test_model_fence import configured
    settings,book=await published(settings,monkeypatch);settings=configured(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        source=conn.execute('''SELECT r.*,v.idea_id FROM shadow_book b JOIN research_run r ON r.id=b.source_run_id
            JOIN strategy_variant v ON v.id=r.variant_id WHERE b.id=%s''',(book,)).fetchone()
        report=conn.execute("SELECT sha256 FROM research_artifact WHERE run_id=%s AND name='report.json'",(source['id'],)).fetchone()
    review={'recommendation':'wait_for_evidence','rationale':'The original source and sparse fixture report do not establish accepted future execution.',
        'referenced_runs':[str(source['id'])],'evidence_gaps':['Whole financial effects and operational acceptance are still missing.']}
    operation=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:reply(settings,http,review))) as client:
        result=await llm.ModelRouter(settings,pool,client).complete([{'role':'user','content':'Labeled independent review context with exact original source/report.'}],
            profile='review',operation_id=operation,response_model=ResearchReview)
        text={'version':'graph_source_review_v1','source_hash':source['source_hash'],'run_id':str(source['id']),
            'report_sha256':report['sha256'],'review':review,'scope':'untrusted_model_review',
            'model_operation_id':str(operation),'review_sha256':q.digest(review)}
        await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(source['idea_id']),
            'run_id':str(source['id']),'kind':'source_review','text':canonical(text).decode()})
        async with pool.connection() as conn:
            retained=await q.source_reviews(conn,source['id'],source['source_hash'])
            assert len(retained)==1 and retained[0]['model_result_hash']==q.digest(result)
            assert await q.source_reviews(conn,source['id'],'f'*64)==[]
        # An untrusted note can preserve a claim, but cannot fabricate a new
        # completed model operation or review of another retained report.
        text['report_sha256']='f'*64
        await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(source['idea_id']),
            'run_id':str(source['id']),'kind':'source_review','text':canonical(text).decode()})
        async with pool.connection() as conn:assert len(await q.source_reviews(conn,source['id'],source['source_hash']))==1
