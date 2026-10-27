"""Labeled supplied-history fixtures; no vendor purchase or accepted live history."""
import copy
import asyncio
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import uuid
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

import polars as pl
import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.data.segments import Segments,register
from peritus.data.snapshots import policy_record,decode_batches
from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.research import historical as history,historical_acceptance as acceptance
from peritus.research.dataset import catalog
from peritus.research.files import canonical,checksum
from peritus.research.sandbox import command
from peritus.operations import hydrate,job_archive
from psycopg.types.json import Jsonb
from test_capture_boundary import ROLE,install_grants
from test_job_archive import store
from test_private_evaluation import local_settings

NOW=datetime(2026,10,20,12,tzinfo=timezone.utc)


async def packet_fixture(settings,tmp_path,*,change=None,extra=None,graduations=None):
    evidence=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    decoder=Decoder(Path('config'));policy=policy_record(settings)|{'name':'sol-physical-quote-depth-v1'}
    states=decode_batches(evidence['markets'],evidence['batches'],decoder,NOW.isoformat())
    candidates=[{k:s.get(k) for k in ('pool','mint','quote_mint','valid','error','available_at','base_reserve','quote_reserve')}|
        {'graduated_at':m['graduated_at']} for s,m in zip(states,evidence['markets'],strict=True)]
    payload={'due_at':NOW.isoformat(),'decided_at':NOW.isoformat(),'policy':policy,'markets':evidence['markets'],
        'batches':evidence['batches'],'marks_body':evidence['marks_body'],'candidates':candidates}
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for m in evidence['markets']:
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                    verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'fixture',%s,%s,'verified',%s,1,%s,%s)''',
                    (m['mint'],NOW,NOW,m['graduated_at'],m['pool'],m['quote_mint']))
        segment=Segments(settings.data_dir,source='helius_snapshot');segment.append(payload,NOW)
        await register(pool,settings.data_dir,segment.seal(),decoder)
        records,gaps=await catalog(pool,1,NOW+timedelta(minutes=5))
    record=records[0];files={};record['id']=str(record['id'])
    record['selected_pools_sha256']=hashlib.sha256(canonical(record.pop('selected_pools'))).hexdigest()
    for key in ('due_at','decided_at'):record[key]=record[key].isoformat()
    for ordinal,source in enumerate((record['raw'],*record['derived'])):
        data=(settings.data_dir/source['relative_path']).read_bytes()
        source.pop('remote_key');source.pop('remote_verified')
        if ordinal==0:source['kind']='snapshot_round'
        source['relative_path']=f"rounds/00000/{source['kind']}."+('jsonl.gz' if ordinal==0 else 'parquet')
        files[source['relative_path']]=data
    license_text='Fixture permission to retain and use this labeled test export.'
    license_hash=hashlib.sha256(license_text.encode()).hexdigest();review='c'*64
    header={'version':history.VERSION,'provenance':{'source':'fixture vendor','query':'all observed canonical pools, including failures',
        'license':license_text,'license_sha256':license_hash,'exclusions':[],'cost':{'currency':'USD','amount':'0'},
        'acquired_at':(NOW+timedelta(days=1)).isoformat(),'chain_source':'independent fixture RPC capture',
        'chain_evidence_review_sha256':review},'begins_at':NOW.isoformat(),'ends_at':(NOW+timedelta(minutes=1)).isoformat(),
        'warmup_minutes':0,'sampling_seconds':60,'membership':'point_in_time_including_rejected_dead_unsellable',
        'availability':{'mode':'recorded','assumption':'Original received/closed-round clocks retained.','lag_seconds':0},
        'coverage_gaps':gaps,'records':[record],'graduation_rows':len(graduations or [])}
    if change:change(header,files)
    packet=tmp_path/'fixture-export.tar.gz'
    with tarfile.open(packet,'w:gz',format=tarfile.USTAR_FORMAT) as archive:
        receipts=b''.join(canonical(row)+b'\n' for row in (graduations or []))
        for name,data in [('export.json',canonical(header)),('graduations.jsonl.gz',gzip.compress(receipts,mtime=0)),*files.items(),*(extra or [])]:
            member=tarfile.TarInfo(name);member.size=len(data);archive.addfile(member,io.BytesIO(data))
    request={'export_sha256':checksum(packet),'license_sha256':license_hash,'chain_review_sha256':review,
        'source_hash':'a'*64,'now':(NOW+timedelta(days=2)).isoformat()}
    return packet,header,request


@pytest.mark.asyncio
async def test_native_export_keeps_unknown_graduations_provenance_and_never_claims_forward_readiness(settings,tmp_path):
    packet,header,request=await packet_fixture(settings,tmp_path)
    result=history.audit(packet,tmp_path/'audited',Path('config'),request)
    supplied=result['acceptance']['supplied_history']
    assert supplied['observed_pools']==3 and supplied['unproved_graduations']==3
    assert supplied['provenance']==header['provenance']
    assert supplied['state']=='insufficient_evidence'
    assert set(supplied['reasons'])=={'missing_independent_graduation_receipts','fewer_than_24_observed_days_plus_warmup'}
    assert all(result['acceptance'][k] is False for k in ('capture_seven_day_gate','native_sol_seven_day_gate','execution_ready','qualification_eligible','trading_authorized'))
    with gzip.open(tmp_path/'audited/rounds.jsonl.gz','rt') as stream:row=json.loads(stream.read())
    assert len(row['observations'])==3 and row['candidate_count']==3
    again=history.audit(packet,tmp_path/'again',Path('config'),request)
    assert again==result
    assert not list(tmp_path.glob('.export-*'))
    # Labeled aggregate admission checks, not a 24-day financial dataset. The
    # actual native audit above supplies the shape; no live readiness is gained.
    complete=copy.deepcopy(header);complete['ends_at']=(NOW+timedelta(days=24)).isoformat()
    assert history.acceptance_reasons(complete,result,0)==[]
    complete['warmup_minutes']=1
    assert 'fewer_than_24_observed_days_plus_warmup' in history.acceptance_reasons(complete,result,0)
    complete['warmup_minutes']=0;complete['availability']['mode']='declared_historical_lag'
    assert history.acceptance_reasons(complete,result,0)==['historical_availability_is_assumed']


@pytest.mark.asyncio
async def test_export_cannot_bless_tampered_normalized_prices_even_with_recomputed_catalog_checksum(settings,tmp_path):
    def change(header,files):
        source=next(s for s in header['records'][0]['derived'] if s['kind']=='pool_snapshots')
        rows=pl.read_parquet(io.BytesIO(files[source['relative_path']])).to_dicts();rows[0]['spot_quote']='9999'
        out=io.BytesIO();pl.DataFrame(rows).write_parquet(out);data=out.getvalue()
        files[source['relative_path']]=data;source['sha256']=hashlib.sha256(data).hexdigest();source['byte_size']=len(data)
    packet,_,request=await packet_fixture(settings,tmp_path,change=change)
    with pytest.raises(ValueError,match='differs from chain'):history.audit(packet,tmp_path/'audit',Path('config'),request)


@pytest.mark.asyncio
async def test_unlisted_members_and_future_or_assumed_availability_are_not_silently_accepted(settings,tmp_path):
    packet,header,request=await packet_fixture(settings,tmp_path,extra=[('unlisted.json',b'{}')])
    with pytest.raises(ValueError,match='Unlisted'):history.audit(packet,tmp_path/'audit',Path('config'),request)
    altered=copy.deepcopy(header);altered['records'][0]['decided_at']=(NOW-timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError,match='noncausal'):history.validate_header(altered,now=request['now'],license_hash=request['license_sha256'],chain_review_hash=request['chain_review_sha256'])
    altered=copy.deepcopy(header);altered['availability'].update(mode='declared_historical_lag',lag_seconds=30)
    with pytest.raises(ValueError,match='declared lag'):history.validate_header(altered,now=request['now'],license_hash=request['license_sha256'],chain_review_hash=request['chain_review_sha256'])
    altered=copy.deepcopy(header);altered['records'][0]['raw']['relative_path']='../../secret'
    with pytest.raises(ValueError,match='source path'):history.validate_header(altered,now=request['now'],license_hash=request['license_sha256'],chain_review_hash=request['chain_review_sha256'])


@pytest.mark.asyncio
async def test_real_isolated_worker_and_manual_publication_preserve_once_only_result(settings,tmp_path,monkeypatch):
    packet,_,request=await packet_fixture(settings,tmp_path)
    worker=tmp_path/'worker';worker.mkdir();shutil.copy(packet,worker/'export.tar.gz')
    (worker/'request.json').write_bytes(canonical(request));output=tmp_path/'isolated';output.mkdir()
    done=subprocess.run(command(Path.cwd(),worker,output,'peritus.research.historical'),capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    settings=local_settings(settings)
    # /tmp is a small independent tmpfs; use a labeled small packet allowance
    # here. The actual isolated worker still uses the production 8GiB bound.
    monkeypatch.setattr(history,'MAX_COMPRESSED',1024**2)
    monkeypatch.setattr(acceptance,'check_boundary',lambda _:{'state':'passed'})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('UPDATE control SET research_running=true WHERE singleton')
        conn.execute("INSERT INTO service_status(name,state,summary) VALUES('snapshot_collector','observing','labeled test')")
    async with make_pool(settings.database_dsn) as pool:
        first=await acceptance.accept(pool,settings,packet,request['export_sha256'],request['license_sha256'],request['chain_review_sha256'])
        assert not first['deduplicated'] and first['state']=='insufficient_evidence'
        monkeypatch.setattr(acceptance,'check_boundary',lambda _:(_ for _ in ()).throw(AssertionError('must recover original first')))
        packet.unlink()
        again=await acceptance.accept(pool,settings,packet,request['export_sha256'],request['license_sha256'],request['chain_review_sha256'])
        assert again==first|{'deduplicated':True}
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM historical_export')).fetchone();acceptance.verify_publication(row)
            assert (await (await conn.execute('SELECT count(*) AS n FROM historical_artifact')).fetchone())['n']==6
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='development_catalog'")).fetchone())['n']==2
            with pytest.raises(psycopg.Error):
                async with conn.transaction():await conn.execute("UPDATE historical_export SET report='{}'")


@pytest.mark.parametrize('mutate',[
    lambda v:v.update(version='candles_only'),
    lambda v:v.update(membership='surviving_tokens_today'),
    lambda v:v['provenance'].update(license='different license'),
    lambda v:v['provenance'].update(chain_source=v['provenance']['source']),
    lambda v:v['provenance'].update(cost={'currency':'USD','amount':'NaN'}),
])
@pytest.mark.asyncio
async def test_schema_provenance_and_licensing_fail_closed(settings,tmp_path,mutate):
    packet,header,request=await packet_fixture(settings,tmp_path);mutate(header)
    with pytest.raises(ValueError):history.validate_header(header,now=request['now'],license_hash=request['license_sha256'],chain_review_hash=request['chain_review_sha256'])


def test_ambiguous_json_is_refused():
    with pytest.raises(ValueError,match='Duplicate'):history.strict_json(b'{"price":1,"price":2}')
    with pytest.raises(ValueError,match='Nonfinite'):history.strict_json(b'{"price":NaN}')


@pytest.mark.parametrize('wrong_signature',[False,True])
@pytest.mark.asyncio
async def test_real_graduation_receipt_cannot_cover_another_historical_universe(settings,tmp_path,wrong_signature):
    receipt=json.loads(Path('tests/fixtures/migration.json').read_text())
    if wrong_signature:receipt['signature']='wrong-signature'
    packet,_,request=await packet_fixture(settings,tmp_path,graduations=[receipt])
    if wrong_signature:
        with pytest.raises(ValueError,match='signature'):history.audit(packet,tmp_path/'audit',Path('config'),request)
    else:
        report=history.audit(packet,tmp_path/'audit',Path('config'),request)['acceptance']['supplied_history']
        assert report['unproved_graduations']==3 and report['unused_graduation_receipts']==1
        assert report['state']=='insufficient_evidence'


async def published_fixture(settings,tmp_path,monkeypatch):
    packet,_,request=await packet_fixture(settings,tmp_path)
    settings=local_settings(settings)
    monkeypatch.setattr(history,'MAX_COMPRESSED',1024**2)
    monkeypatch.setattr(acceptance,'check_boundary',lambda _:{'state':'passed'})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('UPDATE control SET research_running=true WHERE singleton')
        conn.execute("INSERT INTO service_status(name,state,summary) VALUES('snapshot_collector','observing','labeled test')")
    async with make_pool(settings.database_dsn) as pool:
        await acceptance.accept(pool,settings,packet,request['export_sha256'],request['license_sha256'],request['chain_review_sha256'])
    return settings,packet,request


@pytest.mark.asyncio
async def test_archive_readback_failure_keeps_unknown_then_exact_db_and_file_loss_recovery(settings,tmp_path,monkeypatch,store):
    settings,packet,request=await published_fixture(settings,tmp_path,monkeypatch)
    export_hash=request['export_sha256'];store.fault='checksum'
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(ValueError,match='checksum'):await job_archive.packet_pending(pool,settings,6,'history')
        async with pool.connection() as conn:
            assert not await (await conn.execute('SELECT 1 FROM historical_artifact WHERE verified_remote_at IS NOT NULL')).fetchone()
        store.fault=None
        assert await job_archive.packet_pending(pool,settings,6,'history')==6
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM historical_export').fetchone()
        plan={name:acceptance.restore_plan(conn,export_hash,name) for name in acceptance.FILES}
        source=Path('deploy/restore-check.sh').read_text();start=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='058_supplied_history.sql')")
        end=source.index("  IF EXISTS(SELECT FROM schema_migration WHERE name='022_model_operations.sql')",start)
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
    dump=tmp_path/'historical.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE')
        conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    shutil.rmtree(acceptance.directory(settings,export_hash));shutil.rmtree(settings.data_dir/'job-archive/objects')
    for name,row in plan.items():
        assert hydrate.restore_file(settings,row,('evaluation/history',),private=True)
        target=settings.data_dir/row['relative_path'];assert checksum(target)==row['sha256'] and target.stat().st_mode&0o777==0o400
    monkeypatch.setattr(acceptance,'check_boundary',lambda _:(_ for _ in ()).throw(AssertionError('old result must not reaudit')))
    packet.unlink()
    async with make_pool(settings.database_dsn) as pool:
        again=await acceptance.accept(pool,settings,packet,export_hash,request['license_sha256'],request['chain_review_sha256'])
        assert again['dataset_hash']==original['dataset_hash'] and again['report']==original['report'] and again['deduplicated']


@pytest.mark.asyncio
async def test_collector_can_transport_but_cannot_read_or_rewrite_private_acceptance(settings,tmp_path,monkeypatch):
    settings,_,request=await published_fixture(settings,tmp_path,monkeypatch)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_collector')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            row=conn.execute('SELECT * FROM historical_artifact LIMIT 1').fetchone()
            conn.execute('UPDATE historical_artifact SET upload_attempts=upload_attempts+1 WHERE export_hash=%s AND name=%s',(row['export_hash'],row['name']))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT report FROM historical_export')
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute("UPDATE historical_artifact SET sha256=%s",('d'*64,))
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_sql_rejects_forward_authority_even_from_trusted_publisher(settings,tmp_path,monkeypatch):
    settings,_,request=await published_fixture(settings,tmp_path,monkeypatch)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM historical_export').fetchone()
        for key in ('qualification_eligible','execution_ready','capture_seven_day_gate','native_sol_seven_day_gate','trading_authorized'):
            report=copy.deepcopy(row['report']);report[key]=True
            # Exercise INSERT guard before the duplicate primary-key check.
            with pytest.raises(psycopg.errors.RaiseException,match='unqualified'):
                with conn.transaction():conn.execute('''INSERT INTO historical_export(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,begins_at,ends_at,report,files)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(row['export_hash'],row['license_hash'],row['chain_review_hash'],row['source_hash'],row['dataset_hash'],row['begins_at'],row['ends_at'],Jsonb(report),Jsonb(row['files'])))


def test_oversized_hidden_first_header_is_rejected_before_tarfile_expansion(tmp_path):
    packet=tmp_path/'pax.tar.gz'
    first=tarfile.TarInfo('pax');first.type=tarfile.XHDTYPE;first.size=2*1024**3
    with gzip.open(packet,'wb') as output:output.write(first.tobuf(format=tarfile.USTAR_FORMAT))
    with pytest.raises(ValueError,match='start with a bounded'):history.header(packet,now=NOW,license_hash='a'*64,chain_review_hash='b'*64)


@pytest.mark.asyncio
async def test_verified_bulk_can_be_pruned_and_recovered_while_small_original_receipts_remain(settings,tmp_path,monkeypatch,store):
    settings,packet,request=await published_fixture(settings,tmp_path,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        assert await job_archive.packet_pending(pool,settings,6,'history')==6
        now=datetime.now(timezone.utc)+timedelta(days=30)
        async with pool.connection() as conn:
            assert await job_archive.prune(conn,settings,now)==8  # six staged + two private bulk copies
        root=acceptance.directory(settings,request['export_sha256'])
        assert {p.name for p in root.iterdir()}==set(acceptance.FILES)-{'export.tar.gz','rounds.jsonl.gz'}
        assert not list((settings.data_dir/'job-archive/objects').iterdir())
        receipt=await acceptance.accept(pool,settings,packet,request['export_sha256'],request['license_sha256'],request['chain_review_sha256'])
        assert receipt['deduplicated'] and receipt['state']=='insufficient_evidence'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        plan=acceptance.restore_plan(conn,request['export_sha256'],'export.tar.gz')
    assert hydrate.restore_file(settings,plan,('evaluation/history',),private=True)


@pytest.mark.asyncio
async def test_pause_refuses_new_import_without_disclosure_or_private_copy(settings,tmp_path,monkeypatch):
    packet,_,request=await packet_fixture(settings,tmp_path)
    monkeypatch.setattr(acceptance,'check_boundary',lambda _:{'state':'passed'})
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(RuntimeError,match='enablement'):
            await acceptance.accept(pool,local_settings(settings),packet,request['export_sha256'],request['license_sha256'],request['chain_review_sha256'])
        async with pool.connection() as conn:
            assert not await (await conn.execute('SELECT 1 FROM historical_export')).fetchone()
    assert not acceptance.directory(settings,request['export_sha256']).exists()


@pytest.mark.asyncio
async def test_original_export_runs_through_counted_shared_study_and_cannot_supply_native_qualification(settings,tmp_path,monkeypatch,store):
    from peritus.research.run import study
    settings,packet,request=await published_fixture(settings,tmp_path,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        assert await job_archive.packet_pending(pool,settings,6,'history')==6
    result=await study(settings,export_hash=request['export_sha256'])
    assert result['outcome']=='insufficient_evidence'
    data=result['summary']['data'];assert data['scope']=='supplied_exposed_development'
    assert not data['native_sol_seven_day_gate'] and not data['execution_ready']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==3
        run=conn.execute('SELECT * FROM research_run WHERE id=%s',(result['run_id'],)).fetchone()
        manifest=json.loads((settings.data_dir/run['relative_path']/'input/manifest.json').read_text())
        assert manifest['supplied_acceptance']['export_sha256']==request['export_sha256']
        from peritus.research.files import development_scope
        assert development_scope(manifest)
        forged=copy.deepcopy(manifest);forged['acceptance']['native_sol_seven_day_gate']=True
        assert not development_scope(forged)
    again=await study(settings,export_hash=request['export_sha256'])
    assert again['deduplicated'] and again['run_id']==result['run_id']
    # The exposed original can remain useful as labelled research evidence,
    # while its insufficient acceptance cannot establish measured novelty.
    from peritus.research.similarity import compare_published
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            with pytest.raises(ValueError,match='Original supplied signal scope or acceptance differs'):
                await compare_published(conn,settings,uuid.UUID(result['run_id']),uuid.UUID(result['run_id']))


@pytest.mark.asyncio
async def test_actual_evaluator_recipe_can_read_and_publish_original_private_packet(settings,tmp_path,monkeypatch):
    settings,_,_=await published_fixture(settings,tmp_path,monkeypatch)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            row=conn.execute('SELECT * FROM historical_export').fetchone()
            # Real grant/guard execution: identity already exists, so a valid
            # INSERT must reach the unique constraint rather than permissions.
            with pytest.raises(psycopg.errors.UniqueViolation):
                with conn.transaction():conn.execute('''INSERT INTO historical_export(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,begins_at,ends_at,report,files)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(row['export_hash'],row['license_hash'],row['chain_review_hash'],row['source_hash'],row['dataset_hash'],row['begins_at'],row['ends_at'],Jsonb(row['report']),Jsonb(row['files'])))
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_manual_research_cannot_publish_after_its_dedicated_singleton_backend_is_lost(settings,tmp_path,monkeypatch,store):
    from peritus.research import run
    from peritus.research.job_fence import FenceLost
    settings,_,request=await published_fixture(settings,tmp_path,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:await job_archive.packet_pending(pool,settings,6,'history')
    original=run.compute
    async def lose_fence(project,input_dir,output_dir,pool,guard,settings,**kwargs):
        await original(project,input_dir,output_dir,pool,guard,settings,**kwargs)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            assert conn.execute('SELECT pg_terminate_backend(%s)',(guard.connection.info.backend_pid,)).fetchone()==(True,)
        await asyncio.sleep(1)
    monkeypatch.setattr(run,'compute',lose_fence)
    with pytest.raises((asyncio.CancelledError,FenceLost)):
        await run.study(settings,export_hash=request['export_sha256'])
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM research_run WHERE state='completed'").fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM research_artifact').fetchone()==(0,)
