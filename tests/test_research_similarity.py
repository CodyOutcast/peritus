"""Labelled original development signal diagnostics, not measured alpha."""
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import json
from pathlib import Path
import uuid
import subprocess

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import registry,similarity,tools
from peritus.research.files import canonical
from peritus.research.spec import ReplaySpec
from test_capture_boundary import ROLE,install_grants
from test_private_evaluation import local_settings

START=datetime(2026,9,1,tzinfo=timezone.utc)


def points(*,days=2,per_day=10,order=None,names=5):
    values=order or list(range(names))
    return [(START+timedelta(days=day,minutes=minute),{f'm{i}':float(value) for i,value in enumerate(values)})
        for day in range(days) for minute in range(per_day)]


@pytest.mark.parametrize('order,relationship',[(None,'same_direction'),([4,3,2,1,0],'opposite_direction')])
def test_common_two_day_full_cohort_signals_flag_signed_redundancy_without_fresh_allowance(order,relationship):
    result=similarity.compare(points(),points(order=order))
    assert result['state']=='substantial_redundancy' and result['relationship']==relationship
    assert result['common_decisions']==20 and result['common_points']==100 and result['common_utc_days']==2
    assert result['incremental_prediction_required']
    assert not result['fresh_family_allowance'] and not result['profitability_established']


def test_weaker_correlation_never_establishes_independence_or_a_new_family():
    result=similarity.compare(points(),points(order=[2,0,4,1,3]))
    assert result['state']=='no_substantial_redundancy_measured'
    assert not result['independence_established'] and not result['fresh_family_allowance']


def test_changing_sign_cannot_hide_shared_rank_structure_in_a_zero_signed_mean():
    right=[(when,{name:value*(-1 if when.date()!=START.date() else 1) for name,value in values.items()})
        for when,values in points()]
    result=similarity.compare(points(),right)
    assert result['state']=='substantial_redundancy' and result['relationship']=='sign_changes_or_mixed'
    assert result['mean_cross_sectional_rank_correlation']==pytest.approx(0)
    assert result['mean_absolute_cross_sectional_rank_correlation']==pytest.approx(1)
    assert result['incremental_prediction_required'] and not result['fresh_family_allowance']


@pytest.mark.parametrize('right',[points(days=1,per_day=30),points(per_day=9),points(order=[1,1,1,1,1]),
    [(when+timedelta(days=10),scores) for when,scores in points()],points(names=10)])
def test_missing_days_overlap_variation_or_common_cohort_does_not_establish_novelty(right):
    result=similarity.compare(points(),right)
    assert result['state']=='insufficient_overlap'
    assert result['mean_cross_sectional_rank_correlation'] is None
    assert not result['fresh_family_allowance'] and not result['independence_established']


def test_original_stream_is_validated_after_last_common_observation():
    def corrupted():
        yield from points()
        raise ValueError('late original corruption')
    with pytest.raises(ValueError,match='late original corruption'):
        similarity.compare(points(),corrupted())


def records(rows):
    return [{'type':'formation','stream':'normal','lookback_minutes':15,'decision_at':when.isoformat(),
        'status':'formed','cohort_signal':{'version':'causal_cohort_signal_v1',
            'scores':[{'mint':name,'score':score} for name,score in values.items()]},
        'unused_future_label':'not part of the signal projection'} for when,values in rows]


def compressed(path,values):
    with path.open('wb') as output,gzip.GzipFile(filename='',fileobj=output,mode='wb',mtime=0) as stream:
        for value in values:stream.write(canonical(value)+b'\n')


def test_parser_uses_original_full_cohort_trace_without_labels_or_old_selected_only_guesses(tmp_path):
    path=tmp_path/'signals.gz';compressed(path,records(points()))
    read=list(similarity.observations(path,'portfolio_replay',15,START,START+timedelta(days=2)))
    assert read==points()
    compressed(path,[{'type':'decision','at':START.isoformat(),'selected':[{'mint':'m0','score':1}]}])
    assert list(similarity.observations(path,'portfolio_replay',15,START,START+timedelta(days=2)))==[]


@pytest.mark.parametrize('change',['outside_scope','duplicate_mint','duplicate_time','nonfinite','large_integer'])
def test_parser_refuses_invalid_original_clock_or_score(tmp_path,change):
    path=tmp_path/'signals.gz';values=records(points())
    if change=='outside_scope':values[-1]['decision_at']=(START+timedelta(days=3)).isoformat()
    elif change=='duplicate_mint':values[0]['cohort_signal']['scores'].append(values[0]['cohort_signal']['scores'][0])
    elif change=='duplicate_time':values[1]['decision_at']=values[0]['decision_at']
    elif change=='large_integer':values[0]['cohort_signal']['scores'][0]['score']=10**400
    else:
        # Literal nonfinite JSON is deliberately written as corrupt evidence.
        body=json.dumps(values[0]).replace('0.0','NaN',1).encode();path.write_bytes(gzip.compress(body+b'\n'))
    if change!='nonfinite':compressed(path,values)
    with pytest.raises(ValueError):list(similarity.observations(path,'portfolio_replay',15,START,START+timedelta(days=2)))


async def original(conn,settings,top_n=1,*,calibration=False,finished=True,supplied=False,span_days=2,summary=None,complete_coverage=False,components=None):
    """Synthetic published originals in peritus_test; never real market evidence."""
    assert conn.info.dbname=='peritus_test'
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text()).model_copy(update={'top_n':top_n})
    if components:
        spec=ReplaySpec.model_validate(spec.model_dump()|{'feature':'rank_blend',
            'components':[{'feature':feature,'weight':1} for feature in components]})
    registration=await registry.prepare(conn,settings,spec,now=START-timedelta(minutes=1),
        idea_file=Path('config/research/momentum_idea.json') if components else None)
    ends=START+timedelta(days=15) if calibration else START+timedelta(days=span_days)
    manifest={'schema_version':2,'scope':'development_observed_cohort','source_hash':'a'*64,'rounds_sha256':'b'*64,
        'acceptance':{'integrity':'passed','period_start':START.isoformat(),
            'period_end':(ends-timedelta(minutes=1)).isoformat(),'capture_seven_day_gate':False,'execution_ready':False}}
    if complete_coverage:
        # Explicit owner-seeded coverage for queue mechanics, not real capture.
        count=int((ends-START).total_seconds()/60)
        manifest['acceptance'].update(rounds=count,expected_rounds=count,missing_rounds=0,
            unverified_remote_artifacts=0,quality_counts={})
    if supplied:
        export=await historical_original(conn)
        manifest['scope']='supplied_exposed_development'
        manifest['acceptance'].update(export['report'])
        manifest['supplied_acceptance']={'export_sha256':export['export_hash'],'original_dataset_hash':export['dataset_hash'],
            'original_source_hash':export['source_hash'],'original_manifest_sha256':export['files']['manifest.json']['sha256']}
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    identity=uuid.uuid4();relative='research/runs/'+str(identity)
    await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,outcome,search_family,config_hash,source_hash,
        dataset_hash,relative_path,config,variant_id,batch_id,finished_at,summary) VALUES(%s,%s,'portfolio_replay','completed',
        'insufficient_evidence',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,identity.hex*2,spec.name,spec.digest,'a'*64,
        manifest['dataset_hash'],relative,Jsonb(spec.model_dump()),registration['variant_id'],registration['batch_id'],
        datetime.now(timezone.utc) if finished else None,Jsonb({'replay':summary} if summary else {})))
    root=settings.data_dir/relative;(root/'input').mkdir(parents=True);(root/'output').mkdir()
    report={'kind':'portfolio_replay','config_hash':spec.digest,'source_hash':'a'*64,'dataset_hash':manifest['dataset_hash'],
        'summary':summary or {},'qualification_eligible':False,'execution_pnl':None,'trading_authorized':False}
    files={'manifest.json':root/'input/manifest.json','report.json':root/'output/report.json','decisions.jsonl.gz':root/'output/decisions.jsonl.gz'}
    files['manifest.json'].write_bytes(canonical(manifest));files['report.json'].write_bytes(canonical(report))
    compressed(files['decisions.jsonl.gz'],records(points()))
    for name,path in files.items():
        await conn.execute('INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size) VALUES(%s,%s,%s,%s,%s)',
            (identity,name,str(path.relative_to(settings.data_dir)),hashlib.sha256(path.read_bytes()).hexdigest(),path.stat().st_size))
    return identity,files,registration


@pytest.mark.asyncio
async def test_original_published_reader_keeps_hashes_times_and_does_not_compute_or_change_trial_counts(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a,_,_=await original(conn,settings);b,_,_=await original(conn,settings,2)
            result=await similarity.compare_published(conn,settings,a,b)
            repeated=await similarity.compare_published(conn,settings,a,b)
            assert result==repeated and result['state']=='substantial_redundancy'
            assert [row['run_id'] for row in result['originals']]==[str(a),str(b)]
            assert result['originals'][0]['source_hash']=='a'*64
            assert not result['private_periods_disclosed'] and not result['new_signal_compute_performed']
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==2


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['corrupt','missing','symlink','calibration','private_only','missing_finished'])
async def test_reader_refuses_changed_missing_or_non_development_originals(settings,fault):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a,files,_=await original(conn,settings,calibration=fault=='calibration',finished=fault!='missing_finished')
            path=files['decisions.jsonl.gz']
            if fault=='corrupt':path.write_bytes(b'changed')
            elif fault=='missing':path.unlink()
            elif fault=='symlink':
                path.unlink();path.symlink_to(files['report.json'])
            elif fault=='private_only':a=uuid.uuid4()
            with pytest.raises(ValueError):await similarity.compare_published(conn,settings,a,a)


@pytest.mark.asyncio
async def test_real_evaluator_grants_allow_the_reader_without_broadening_model_roles(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:a,_,_=await original(conn,settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE);install_grants(conn,'peritus_evaluator')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await conn.execute('SET LOCAL ROLE '+ROLE)
            result=await similarity.compare_published(conn,settings,a,a)
            assert result['state']=='substantial_redundancy'


@pytest.mark.asyncio
async def test_reader_respects_existing_collection_resource_reserve_before_opening_signal_stream(settings,monkeypatch):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            a,_,_=await original(conn,settings)
            import importlib
            coordinator=importlib.import_module('peritus.research.run')
            def preempted(_):raise RuntimeError('Research paused for fixture collection reserve')
            monkeypatch.setattr(coordinator,'check_resources',preempted)
            with pytest.raises(RuntimeError,match='collection reserve'):
                await similarity.compare_published(conn,settings,a,a)


async def historical_original(conn):
    """Owner-seeded synthetic acceptance; no real export/license is accepted."""
    assert conn.info.dbname=='peritus_test'
    export=uuid.uuid4().hex*2
    report={'scope':'supplied_exposed_development','integrity':'passed','capture_seven_day_gate':False,
        'native_sol_seven_day_gate':False,'execution_ready':False,'qualification_eligible':False,'trading_authorized':False,
        'supplied_history':{'version':'supplied_native_snapshots_v1','export_sha256':export,
            'provenance':{'license_sha256':'c'*64,'chain_evidence_review_sha256':'d'*64},
            'state':'accepted_for_retrospective_development'}}
    files={name:{'sha256':'b'*64,'byte_size':1} for name in ('export.tar.gz','request.json','source.tar.gz',
        'manifest.json','acceptance.json','rounds.jsonl.gz')}
    files['export.tar.gz']['sha256']=export;files['source.tar.gz']['sha256']='f'*64
    files['acceptance.json']={'sha256':hashlib.sha256(canonical(report)+b'\n').hexdigest(),'byte_size':len(canonical(report))+1}
    await conn.execute("INSERT INTO research_disclosure(id,begins_at,ends_at,kind) VALUES(%s,%s,%s,'development_catalog')",
        (uuid.uuid4(),START,START+timedelta(days=24)))
    await conn.execute('''INSERT INTO historical_export(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,
        begins_at,ends_at,report,files) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (export,'c'*64,'d'*64,'f'*64,'e'*64,START,START+timedelta(days=24),Jsonb(report),Jsonb(files)))
    return {'export_hash':export,'source_hash':'f'*64,'dataset_hash':'e'*64,'report':report,'files':files}


@pytest.mark.asyncio
async def test_supplied_original_acceptance_links_actual_packet_identities_without_native_readiness(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,_=await original(conn,settings,supplied=True)
            result=await similarity.compare_published(conn,settings,identity,identity)
            assert result['state']=='substantial_redundancy'
            assert result['originals'][0]['scope']=='supplied_exposed_development'
            assert not result['fresh_family_allowance'] and not result['profitability_established']


@pytest.mark.asyncio
async def test_protected_period_collision_refuses_before_opening_report_or_signal_stream(settings,monkeypatch):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,registration=await original(conn,settings)
            assert conn.info.dbname=='peritus_test'
            await conn.execute('ALTER TABLE validation_commitment DISABLE TRIGGER validation_commitment_guard')
            await conn.execute('ALTER TABLE validation_commitment DISABLE TRIGGER validation_observed_coverage')
            await conn.execute('''INSERT INTO validation_commitment(id,batch_id,variant_id,source_run_id,config_hash,
                source_hash,policy_hash,relative_path,begins_at,ends_at,committed_at)
                SELECT %s,r.batch_id,r.variant_id,r.id,r.config_hash,r.source_hash,b.policy_hash,%s,%s,%s,%s
                FROM research_run r JOIN research_batch b ON b.id=r.batch_id WHERE r.id=%s''',
                (uuid.uuid4(),'fixture/protected-source.tar.gz',START,START+timedelta(days=7),START-timedelta(days=1),identity))
            await conn.execute('ALTER TABLE validation_commitment ENABLE TRIGGER validation_commitment_guard')
            await conn.execute('ALTER TABLE validation_commitment ENABLE TRIGGER validation_observed_coverage')
            original_verify=similarity.verify_copy
            def metadata_only(root,relative,expected,allowed):
                assert not relative.endswith(('report.json','decisions.jsonl.gz'))
                return original_verify(root,relative,expected,allowed)
            monkeypatch.setattr(similarity,'verify_copy',metadata_only)
            async def forbidden_report(*args,**kwargs):raise AssertionError('Protected report opened before scope refusal')
            monkeypatch.setattr(tools,'report',forbidden_report)
            with pytest.raises(ValueError,match='Protected financial periods'):
                await similarity.compare_published(conn,settings,identity,identity)


@pytest.mark.parametrize('bound',['line','expanded','formations'])
def test_stream_bounds_refuse_instead_of_truncating_or_claiming_partial_novelty(tmp_path,monkeypatch,bound):
    path=tmp_path/'signals.gz';compressed(path,records(points()))
    if bound=='line':monkeypatch.setattr(similarity,'MAX_LINE',10)
    elif bound=='expanded':monkeypatch.setattr(similarity,'MAX_EXPANDED',10)
    else:monkeypatch.setattr(similarity,'MAX_FORMATIONS',2)
    with pytest.raises(ValueError,match='bound'):
        similarity.compare(similarity.observations(path,'portfolio_replay',15,START,START+timedelta(days=2)),points())


@pytest.mark.asyncio
async def test_signal_comparison_after_actual_dump_restore_keeps_original_hashes_clocks_and_counts(settings,tmp_path):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity,_,_=await original(conn,settings)
            before=await similarity.compare_published(conn,settings,identity,identity)
    dump=tmp_path/'signal.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert await similarity.compare_published(conn,settings,identity,identity)==before
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_typed_memory_comparison_receipt_reuses_original_and_refuses_unseen_or_borrowed_task_evidence(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            left,files,_=await original(conn,settings);right,_,_=await original(conn,settings,2)
        retrieval=uuid.uuid4();await tools.call(pool,settings,retrieval,{'action':'read_research_memory','query':'momentum'})
        request={'action':'read_signal_similarity','memory_call_id':str(retrieval),'left_run_id':str(left),'right_run_id':str(right)}
        identity=uuid.uuid4();first=await tools.call(pool,settings,identity,request)
        assert first['data']['state']=='substantial_redundancy' and not first['qualification_eligible']
        assert 'unused_future_label' not in str(first) and not first['data']['fresh_family_allowance']
        assert await tools.call(pool,settings,identity,request)==first
        with pytest.raises(ValueError,match='retrieved development evidence'):
            await tools.call(pool,settings,uuid.uuid4(),request|{'right_run_id':str(uuid.uuid4())})
        # Same-task retrieval is checked before opening any candidate artifact.
        from peritus.research.tool_contracts import TOOL_REQUEST
        from peritus.research import memory
        typed=TOOL_REQUEST.validate_json(canonical(request),strict=True)
        async with pool.connection() as conn:
            with pytest.raises(ValueError,match='another task'):
                await memory.signal_similarity(conn,settings,typed,uuid.uuid4())
        files['decisions.jsonl.gz'].write_bytes(b'corrupt after original receipt')
        assert await tools.call(pool,settings,identity,request)==first
        with pytest.raises(ValueError,match='integrity'):
            await tools.call(pool,settings,uuid.uuid4(),request)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_model','peritus_lab','peritus_research','peritus_collector','peritus_check'])
def test_upgrade_revokes_stale_private_calendar_helper_authority_from_all_non_evaluator_roles(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
        conn.execute('GRANT EXECUTE ON FUNCTION research_round_scope_clear(timestamptz,timestamptz) TO '+ROLE)
        install_grants(conn,identity);conn.execute('SET LOCAL ROLE '+ROLE)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute('SELECT research_round_scope_clear(%s,%s)',(START,START+timedelta(days=2)))


def test_model_cannot_override_signal_diagnostic_floors_or_supply_a_path():
    from peritus.research.tool_contracts import TOOL_REQUEST
    request={'action':'read_signal_similarity','memory_call_id':str(uuid.uuid4()),
        'left_run_id':str(uuid.uuid4()),'right_run_id':str(uuid.uuid4())}
    for change in ({'minimum_common_decisions':0},{'path':'/private/evaluation'},{'fresh_family_allowance':True}):
        with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical(request|change),strict=True)


@pytest.mark.parametrize('seconds,expected',[(864,True),(865,False)])
def test_original_eligible_day_coverage_checks_sealed_intervals_and_gaps(seconds,expected):
    from test_eligible_day_program import segmented_packet
    from peritus.research.calendar import windows
    from peritus.research.historical_quality import ELIGIBLE_VERSION,attach
    manifest,dates=segmented_packet('development',seconds)
    attach(manifest,'development',dates,version=ELIGIBLE_VERSION)
    assigned=windows(dates)
    begin,end=assigned[0]['begins_at'],assigned[-1]['ends_at']
    assert similarity.original_coverage(manifest,begin,end,assigned) is expected
    assert not similarity.original_coverage(manifest,begin+timedelta(minutes=1),end,assigned)
    with pytest.raises(ValueError,match='assigned development'):
        similarity.original_coverage(manifest,begin,end,list(reversed(assigned)))
    manifest['acceptance']['missing_rounds']=1
    if expected:
        with pytest.raises(ValueError,match='receipt changed'):
            similarity.original_coverage(manifest,begin,end,assigned)


def test_original_clock_between_outer_bounds_but_inside_excluded_day_rejected(tmp_path):
    path=tmp_path/'signals.gz';compressed(path,records(points()))
    intervals=[dict(begins_at=START,ends_at=START+timedelta(days=1)),
        dict(begins_at=START+timedelta(days=2),ends_at=START+timedelta(days=3))]
    with pytest.raises(ValueError,match='excluded development day'):
        list(similarity.observations(path,'portfolio_replay',15,START,START+timedelta(days=3),intervals=intervals))
