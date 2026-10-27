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
from peritus.research import tools,registry
from peritus.research.files import canonical,checksum
from peritus.research.spec import ReplaySpec
from peritus.research.tool_contracts import TOOL_REQUEST
from peritus.settings import load_settings
from test_capture_boundary import install_grants,ROLE
from test_finalists import evidence

PARAMETERS={'feature':'residual_momentum','lookback_minutes':15,'horizon_minutes':15,'top_n':3}


def registration(analysis='portfolio_replay',**changes):
    return {'action':'register_candidate','analysis':analysis,'parameters':PARAMETERS|changes}


async def completed(conn,settings,*,idea_file=None,spec=None,**changes):
    spec=spec or ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    facts=await evidence(conn,settings,spec,idea_file=idea_file)
    spec=facts['spec']
    # Replace only the synthetic test fixture report registration. The
    # source tree never executes or publishes this synthetic evidence.
    row=await (await conn.execute("SELECT * FROM research_artifact WHERE run_id=%s AND name='report.json'",(facts['run_id'],))).fetchone()
    report={'kind':'portfolio_replay','source_hash':facts['source_hash'],'config_hash':spec.digest,'dataset_hash':'d'*64,
        'summary':{'account_currency':'SOL','config_hash':spec.digest,'modeled_net_pnl_account':'0.01',
            'maximum_drawdown_bps':100,'counts':{'round_trips':2},'trade_statistics':{'n':2,'sqn':None},
            'positions':[],'numeric_gate':{'outcome':'insufficient_evidence'}},
        'execution_pnl':None,'qualification_eligible':False,'trading_authorized':False}|changes
    path=settings.data_dir/row['relative_path'];path.write_bytes(canonical(report))
    # Restricted to the isolated fixture database; production records stay immutable.
    assert conn.info.dbname=='peritus_test'
    await conn.execute('ALTER TABLE research_artifact DISABLE TRIGGER research_artifact_identity')
    try:
        await conn.execute("UPDATE research_artifact SET sha256=%s,byte_size=%s WHERE run_id=%s AND name='report.json'",
            (checksum(path),path.stat().st_size,facts['run_id']))
    finally:await conn.execute('ALTER TABLE research_artifact ENABLE TRIGGER research_artifact_identity')
    return facts,path,report


@pytest.mark.parametrize('payload',[{'action':'shell','command':'cat .env'}, {'action':'sql','query':'SELECT * FROM snapshot_round'},
    {'action':'read_run','run_id':str(uuid.uuid4()),'path':'../.env'},
    {'action':'submit_run','variant_id':str(uuid.uuid4()),'batch_id':str(uuid.uuid4()),'period':'holdout'},
    registration(top_n=6),registration(feature='generated_python'),registration(top_n=True),
    {'action':'register_candidate','analysis':'portfolio_replay','parameters':PARAMETERS|{'token_allocation_bps':10000}}])
def test_tool_contract_rejects_sql_paths_wallets_unsupported_features_and_risk_edits(payload):
    with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical(payload),strict=True)


@pytest.mark.asyncio
async def test_registration_freezes_financial_policy_and_deduplicates_before_counting_another_trial(settings):
    identity=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool:
        first=await tools.call(pool,settings,identity,registration())
        assert await tools.call(pool,settings,identity,registration())==first
        again=await tools.call(pool,settings,uuid.uuid4(),registration())
        assert first['data']['variant_id']==again['data']['variant_id']
        spec=first['data']['configuration']
        assert spec['token_allocation_bps']==2000 and spec['maximum_drawdown_bps']==4000
        assert spec['account_currency']==spec['signal_currency']=='SOL' and spec['position_budget_units']==0
        assert spec['network_fee_lamports']==50000 and spec['maximum_operation_lamports']==1000000000
        assert not first['trading_authorized'] and not first['qualification_eligible']
        with pytest.raises(tools.ToolError,match='immutable'):
            await tools.call(pool,settings,identity,registration(top_n=5))
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_tool_call')).fetchone())['n']==2
        catalog=await tools.call(pool,settings,uuid.uuid4(),{'action':'search_catalog','query':'momentum','limit':5})
        assert len(catalog['data']['candidates'])==1
        candidate=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_candidate','variant_id':first['data']['variant_id']})
        assert candidate['data']['eligibility']=='research_only' and candidate['data']['trials'][0]['used_trials']==1


@pytest.mark.asyncio
async def test_stability_registers_all_five_counted_variants_atomically_and_budget_failure_rolls_back(settings):
    async with make_pool(settings.database_dsn) as pool:
        first=await tools.call(pool,settings,uuid.uuid4(),registration('replay_stability'))
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==5
            reference=await (await conn.execute("SELECT id FROM strategy_variant WHERE config->>'selection_role'='shorter_lookback'")).fetchone()
        with pytest.raises(tools.ToolError,match='free independent'):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','variant_id':str(reference['id']),
                'batch_id':first['data']['batch_id']})
        await tools.call(pool,settings,uuid.uuid4(),registration('replay_stability',top_n=2))
        with pytest.raises((ValueError,psycopg.errors.RaiseException)):
            await tools.call(pool,settings,uuid.uuid4(),registration('replay_stability',top_n=1))
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==10
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_variant')).fetchone())['n']==10


@pytest.mark.asyncio
async def test_concurrent_same_call_has_one_receipt_and_same_configuration_does_not_reset_trial_budget(settings):
    identity=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool:
        results=await asyncio.gather(*(tools.call(pool,settings,identity,registration()) for _ in range(3)))
        assert results[0]==results[1]==results[2]
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_tool_call')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('period',['development','calibration'])
async def test_submit_queues_one_source_bound_anchored_run_without_starting_compute_or_touching_reserved_data(settings,period):
    async with make_pool(settings.database_dsn) as pool:
        candidate=(await tools.call(pool,settings,uuid.uuid4(),registration()))['data']
        request={'action':'submit_run','variant_id':candidate['variant_id'],'batch_id':candidate['batch_id'],'period':period}
        if period=='calibration':
            with pytest.raises(ValueError,match='passing actual validation'):
                await tools.call(pool,settings,uuid.uuid4(),request)
            async with pool.connection() as conn:
                assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==0
            return
        identity=uuid.uuid4();first=await tools.call(pool,settings,identity,request)
        assert await tools.call(pool,settings,identity,request)==first
        second=await tools.call(pool,settings,uuid.uuid4(),request)
        assert first['data']['job_id']==second['data']['job_id'] and first['data']['state']=='queued'
        assert not first['data']['compute_started_by_tool']
        job=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_job','job_id':first['data']['job_id']})
        assert job['data']['state']=='queued' and job['data']['attempt']==0
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM research_run_job')).fetchone()
            batch=await (await conn.execute('SELECT * FROM research_batch')).fetchone()
            assert row['begins_at']==batch['starts_at']
            assert row['ends_at']==batch['development_end' if period=='development' else 'validation_end']
            assert row['ready_at']==row['ends_at']+timedelta(minutes=2)
            assert checksum(settings.data_dir/row['source_path'])==row['source_hash']
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run')).fetchone())['n']==0
            with pytest.raises(psycopg.errors.RaiseException):
                async with conn.transaction():await conn.execute("UPDATE research_run_job SET state='running',attempt=1")


@pytest.mark.asyncio
async def test_notes_are_scoped_untrusted_records_and_advancement_cannot_write_a_gate_or_activation(settings):
    async with make_pool(settings.database_dsn) as pool:
        candidate=(await tools.call(pool,settings,uuid.uuid4(),registration()))['data']
        request={'action':'record_note','idea_id':candidate['idea_id'],'variant_id':candidate['variant_id'],
            'kind':'limitation','text':'A model note cannot establish qualified alpha or execution acceptance.'}
        identity=uuid.uuid4();first=await tools.call(pool,settings,identity,request)
        assert await tools.call(pool,settings,identity,request)==first
        notes=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_notes','idea_id':candidate['idea_id']})
        assert len(notes['data']['notes'])==1 and notes['data']['scope']=='untrusted_research_notes'
        with pytest.raises(tools.ToolError):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_advancement','run_id':str(uuid.uuid4()),'stage':'canary',
                'rationale':'Fabricated model confidence is never deterministic financial acceptance.'})
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_advancement_proposal')).fetchone())['n']==0
            control=await (await conn.execute('SELECT * FROM control')).fetchone()
            assert control['execution_mode']=='disabled' and control['authorized_capital']==0


@pytest.mark.asyncio
async def test_registered_source_read_is_checksum_bound_bounded_and_never_an_instruction_or_fetch(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            identity=await tools.cache_reference(conn,'https://example.org/paper','A primary source reference',
                'This source is recorded without accepting its empirical claim.',b'<h1>Evidence text</h1><script>hidden script</script>')
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_source','source_id':str(identity)})
        assert result['data']['excerpt']=='Evidence text' and not result['data']['claim_accepted']
        assert 'content' not in result['data'] and 'hidden script' not in result['data']['excerpt']
        section=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_source','source_id':str(identity),'offset':9,'limit':256})
        assert section['data']['excerpt']=='text' and section['data']['sha256']==result['data']['sha256']
        with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical({'action':'fetch_source','url':'file:///etc/passwd'}))


@pytest.mark.asyncio
async def test_published_report_projection_binds_original_hashes_and_proposal_stays_separate_from_gates(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:facts,path,value=await completed(conn,settings)
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_run','run_id':str(facts['run_id'])})
        assert result['data']['evidence']['modeled_net_pnl_account']=='0.01'
        assert result['data']['report_sha256']==checksum(path) and result['data']['scope']=='published_development_only'
        for fields in ({'role':'simple_momentum'},{'case':'stale_feed'},{'section':'robustness'}):
            with pytest.raises(tools.ToolError,match='unavailable'):
                await tools.call(pool,settings,uuid.uuid4(),{'action':'read_run','run_id':str(facts['run_id'])}|fields)
        proposal=await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_advancement','run_id':str(facts['run_id']),
            'stage':'validation','rationale':'The deterministic report is available; request trusted gate review before advancement.'})
        assert proposal['data']['scope']=='proposal_only' and not proposal['data']['gate_verdict_written']
        assert not proposal['qualification_eligible']
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM validation_commitment')).fetchone())['n']==0
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_run')).fetchone())['n']==0
            note=await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':str(facts['idea_id']),
                'variant_id':str(facts['variant_id']),'run_id':str(facts['run_id']),'kind':'finding',
                'text':'Development-only modeled results are insufficient for financial qualification.'})
            assert note['data']['scope']=='untrusted_research_note'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['checksum','foreign_source','foreign_dataset','authority','symlink'])
async def test_report_tampering_or_wrong_scope_cannot_become_model_evidence(settings,fault,tmp_path):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            changes={'source_hash':'e'*64} if fault=='foreign_source' else {'dataset_hash':'e'*64} if fault=='foreign_dataset' else {'trading_authorized':True} if fault=='authority' else {}
            facts,path,value=await completed(conn,settings,**changes)
        if fault=='checksum':path.write_text('{"changed":true}')
        if fault=='symlink':
            outside=tmp_path/'outside.json';outside.write_bytes(path.read_bytes());path.unlink();path.symlink_to(outside)
        with pytest.raises(tools.ToolError):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'read_run','run_id':str(facts['run_id'])})
        with pytest.raises(tools.ToolError):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_advancement','run_id':str(facts['run_id']),
                'stage':'validation','rationale':'A corrupt report must not become a source-bound advancement proposal.'})
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_tool_call')).fetchone())['n']==0


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_model_web_and_collection_roles_cannot_write_tool_receipts_jobs_notes_or_cached_source_bytes(settings,identity):
    tables={'research_tool_call':'result','research_note':'text','research_advancement_proposal':'rationale',
        'research_run_job':'state','research_source_reference':'content'}
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            for table,column in tables.items():
                conn.execute(f'GRANT SELECT,INSERT,UPDATE ON {table} TO {ROLE}')
                conn.execute(f'GRANT SELECT({column}),UPDATE({column}) ON {table} TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for table,column in tables.items():
                for statement in (f'SELECT {column} FROM {table}',f'INSERT INTO {table} DEFAULT VALUES',f'UPDATE {table} SET {column}={column}'):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.parametrize('lookback',[1,240])
def test_portfolio_tool_preserves_supported_lookback_edges_while_stability_requires_neighbors(lookback):
    request=TOOL_REQUEST.validate_json(canonical(registration(lookback_minutes=lookback)),strict=True)
    spec=tools.configuration(load_settings(),request)
    assert spec.lookback_minutes==lookback and spec.warmup_minutes>=lookback
    with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical(registration('replay_stability',lookback_minutes=lookback)),strict=True)


@pytest.mark.asyncio
async def test_tool_receipts_queue_and_source_archive_survive_database_restore_without_repeating_actions(settings,tmp_path,monkeypatch):
    async with make_pool(settings.database_dsn) as pool:
        registration_id=uuid.uuid4();registered=await tools.call(pool,settings,registration_id,registration())
        candidate=registered['data'];submit_id=uuid.uuid4()
        submitted={'action':'submit_run','variant_id':candidate['variant_id'],'batch_id':candidate['batch_id']}
        queued=await tools.call(pool,settings,submit_id,submitted)
    dump=tmp_path/'tools.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(*args,**kwargs):raise AssertionError('Replay cannot re-register or refreeze completed tool effects')
    monkeypatch.setattr(registry,'prepare',forbidden);monkeypatch.setattr(tools,'frozen_source',forbidden)
    async with make_pool(settings.database_dsn) as pool:
        assert await tools.call(pool,settings,registration_id,registration())==registered
        assert await tools.call(pool,settings,submit_id,submitted)==queued
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run_job')).fetchone())['n']==1
            job=await (await conn.execute('SELECT * FROM research_run_job')).fetchone()
            assert checksum(settings.data_dir/job['source_path'])==job['source_hash']
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('ALTER TABLE research_run_job DISABLE TRIGGER research_run_job_guard');conn.execute(sql)


@pytest.mark.asyncio
async def test_sql_tool_receipt_cannot_promote_authority_and_terminal_mutations_are_refused(settings):
    async with make_pool(settings.database_dsn) as pool:
        first=await tools.call(pool,settings,uuid.uuid4(),registration())
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM research_tool_call').fetchone()
        for flag in ('trading_authorized','qualification_eligible'):
            changed=first|{flag:True}
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('''INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash)
                    VALUES(%s,%s,%s,%s,%s,%s)''',(uuid.uuid4(),original['action'],Jsonb(original['request']),original['request_hash'],
                        Jsonb(changed),tools.digest(changed)))
        for statement in ('DELETE FROM research_tool_call','TRUNCATE research_tool_call CASCADE',
            "UPDATE research_tool_call SET result='{}'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_job_can_bind_one_run_before_compute_and_terminal_replay_never_requeues_completed_result(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
            facts=await evidence(conn,settings,spec,now=datetime.now(timezone.utc)-timedelta(days=15))
        request={'action':'submit_run','variant_id':str(facts['variant_id']),'batch_id':str(facts['batch_id'])}
        queued=await tools.call(pool,settings,uuid.uuid4(),request);identity=uuid.uuid4()
        async with pool.connection() as conn:
            job=await (await conn.execute('SELECT * FROM research_run_job')).fetchone()
            await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,source_hash,dataset_hash,
                relative_path,config,variant_id,batch_id) VALUES(%s,%s,'portfolio_replay','running',%s,%s,%s,%s,%s,%s,%s,%s)''',
                (identity,identity.hex*2,spec.name,spec.digest,job['source_hash'],'d'*64,'research/runs/'+str(identity),
                    Jsonb(spec.model_dump()),facts['variant_id'],facts['batch_id']))
            await conn.execute("UPDATE research_run_job SET state='running',attempt=1 WHERE id=%s",(job['id'],))
            await conn.execute('UPDATE research_run_job SET run_id=%s WHERE id=%s',(identity,job['id']))
            with pytest.raises(psycopg.errors.RaiseException):
                async with conn.transaction():await conn.execute('UPDATE research_run_job SET run_id=%s WHERE id=%s',(facts['run_id'],job['id']))
            await conn.execute("UPDATE research_run SET state='completed',finished_at=now(),outcome='insufficient_evidence' WHERE id=%s",(identity,))
            await conn.execute("UPDATE research_run_job SET state='completed' WHERE id=%s",(job['id'],))
        again=await tools.call(pool,settings,uuid.uuid4(),request)
        assert again['data']['job_id']==queued['data']['job_id'] and again['data']['state']=='completed'
        assert again['data']['run_id']==str(identity) and not again['data']['compute_started_by_tool']


@pytest.mark.asyncio
async def test_jobs_serialize_compute_and_preserve_two_attempt_ceiling_after_failure(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
            facts=await evidence(conn,settings,spec,now=datetime.now(timezone.utc)-timedelta(days=15))
        second=(await tools.call(pool,settings,uuid.uuid4(),registration(top_n=2)))['data']
        jobs=[]
        for candidate in (facts,second):
            value=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run',
                'variant_id':str(candidate['variant_id']),'batch_id':str(candidate['batch_id'])})
            jobs.append(value['data']['job_id'])
        async with pool.connection() as conn:
            await conn.execute("UPDATE research_run_job SET state='running',attempt=1 WHERE id=%s",(jobs[0],))
            with pytest.raises(psycopg.errors.UniqueViolation):
                async with conn.transaction():
                    await conn.execute("UPDATE research_run_job SET state='running',attempt=1 WHERE id=%s",(jobs[1],))
            with pytest.raises(psycopg.errors.CheckViolation):
                async with conn.transaction():
                    await conn.execute("UPDATE research_run_job SET state='technical_failure' WHERE id=%s",(jobs[0],))
            await conn.execute("UPDATE research_run_job SET state='technical_failure',error_code='WorkerInterrupted' WHERE id=%s",(jobs[0],))
            await conn.execute("UPDATE research_run_job SET state='running',attempt=2,error_code=NULL WHERE id=%s",(jobs[0],))
            await conn.execute("UPDATE research_run_job SET state='technical_failure',error_code='WorkerInterrupted' WHERE id=%s",(jobs[0],))
            with pytest.raises(psycopg.errors.RaiseException):
                async with conn.transaction():
                    await conn.execute("UPDATE research_run_job SET state='running',attempt=3,error_code=NULL WHERE id=%s",(jobs[0],))
            await conn.execute("UPDATE research_run_job SET state='running',attempt=1 WHERE id=%s",(jobs[1],))
            row=await (await conn.execute('SELECT * FROM research_run_job WHERE id=%s',(jobs[0],))).fetchone()
            assert row['attempt']==2 and row['state']=='technical_failure' and row['finished_at'] is not None


@pytest.mark.asyncio
async def test_notes_filter_by_idea_variant_and_text_and_cannot_borrow_unrelated_receipt(settings):
    async with make_pool(settings.database_dsn) as pool:
        first=(await tools.call(pool,settings,uuid.uuid4(),registration()))['data']
        second=(await tools.call(pool,settings,uuid.uuid4(),registration(top_n=2)))['data']
        for candidate,text in ((first,'Liquidity assumptions require a prospective falsifier.'),
            (second,'Concentration evidence remains development only.')):
            await tools.call(pool,settings,uuid.uuid4(),{'action':'record_note','idea_id':candidate['idea_id'],
                'variant_id':candidate['variant_id'],'kind':'limitation','text':text})
        selected=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_notes','idea_id':first['idea_id'],
            'variant_id':first['variant_id'],'query':'prospective'})
        assert len(selected['data']['notes'])==1 and selected['data']['notes'][0]['variant_id']==first['variant_id']
        empty=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_notes','idea_id':str(uuid.uuid4())})
        assert empty['data']['notes']==[]
        async with pool.connection() as conn:
            receipt=await (await conn.execute("SELECT id FROM research_tool_call WHERE action='register_candidate' LIMIT 1")).fetchone()
            with pytest.raises(psycopg.errors.RaiseException,match='exact tool receipt'):
                async with conn.transaction():
                    await conn.execute('INSERT INTO research_note(id,tool_call_id,idea_id,kind,text) VALUES(%s,%s,%s,%s,%s)',
                        (uuid.uuid4(),receipt['id'],first['idea_id'],'finding','Unrelated receipts cannot support fabricated notes.'))
                    await conn.execute('SET CONSTRAINTS ALL IMMEDIATE')


@pytest.mark.asyncio
async def test_corrupted_cached_receipt_is_not_replayed_or_used_to_repeat_registration(settings):
    identity=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool:
        await tools.call(pool,settings,identity,registration())
        async with pool.connection() as conn:
            assert conn.info.dbname=='peritus_test'
            await conn.execute('ALTER TABLE research_tool_call DISABLE TRIGGER research_tool_call_permanent')
            try:await conn.execute("UPDATE research_tool_call SET result_hash=%s WHERE id=%s",('0'*64,identity))
            finally:await conn.execute('ALTER TABLE research_tool_call ENABLE TRIGGER research_tool_call_permanent')
        with pytest.raises(tools.ToolError,match='checksum'):
            await tools.call(pool,settings,identity,registration())
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
