"""Original qualification/release boundary for the labelled whole rehearsal."""
import json
from pathlib import Path
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row

from peritus.execution import activation,shadow_publication,shadow_acceptance
from peritus.operations import boundary,cos,execution_control,shadow_archive
from peritus.operations.records import status
from peritus.research import qualification,releases,llm,tools
from peritus.research.files import canonical
from peritus.research.inference_contracts import ResearchReview
from test_job_archive import Store
from test_model_fence import configured
from test_model_schema_repair import reply


async def finish(pool,settings,book,clock,monkeypatch):
    clock.refresh();dsn=settings.database_dsn;identity=uuid.UUID(book['id'])
    async with pool.connection() as conn:
        source=await (await conn.execute('''SELECT r.*,v.idea_id FROM research_run r
            JOIN strategy_variant v ON v.id=r.variant_id WHERE r.id=%s''',(uuid.UUID(book['source_run_id']),))).fetchone()
        report=await (await conn.execute("SELECT sha256 FROM research_artifact WHERE run_id=%s AND name='report.json'",(source['id'],))).fetchone()
    settings=configured(settings)
    monkeypatch.setattr(boundary,'check',lambda _: {'state':'passed','fixture_label':'Host permissions covered separately'})
    monkeypatch.setattr(shadow_publication,'check_boundary',boundary.check)
    store=Store();monkeypatch.setattr(cos,'client',lambda _:store)
    await status(pool,'snapshot_collector','observing','Synthetic period closed')
    await status(pool,'collection_monitor','healthy','Synthetic local supervision')
    publication=await shadow_publication.publish(pool,settings,identity)
    assert await shadow_archive.archive_pending(pool,settings,20)==8
    async with pool.connection() as conn:
        accepted=await shadow_acceptance.record(conn,identity)
        assert accepted['outcome']=='accepted' and accepted['operational_ok'],accepted
        assert accepted['counts']['quote_events']==48 and accepted['counts']['verified_quote_execution']==48
    review={'recommendation':'wait_for_evidence','rationale':'Synthetic mechanics are complete; actual native data, runtime and operator acceptance remain missing.',
        'referenced_runs':[str(source['id'])],'evidence_gaps':['This entire packet is labelled synthetic and establishes no live market acceptance.']}
    operation=uuid.uuid5(source['id'],'lifecycle-source-review')
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda http:reply(settings,http,review))) as client:
        result=await llm.ModelRouter(settings,pool,client).complete([{'role':'user','content':'Labelled local source review fixture; no claim of actual market acceptance.'}],
            profile='review',operation_id=operation,response_model=ResearchReview)
    assert result['profile']=='review'
    assert ResearchReview.model_validate_json(canonical(result['result']),strict=True).model_dump(mode='json')==review
    note={'version':'graph_source_review_v1','source_hash':source['source_hash'],'run_id':str(source['id']),
        'report_sha256':report['sha256'],'review':review,'scope':'untrusted_model_review',
        'model_operation_id':str(operation),'review_sha256':qualification.digest(review)}
    await tools.call(pool,settings,uuid.uuid5(operation,'note'),{'action':'record_note','idea_id':str(source['idea_id']),
        'run_id':str(source['id']),'kind':'source_review','text':canonical(note).decode()})
    verdict=await qualification.qualify(settings,identity)
    assert verdict['outcome']=='qualified_for_proposal' and verdict['qualification_eligible'] and not verdict['trading_authorized'],verdict
    release=await releases.prepare(settings,identity);assert not release['trading_authorized']
    with psycopg.connect(dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(uuid.UUID(release['release_id']),)).fetchone();releases.verify(row)
        root=conn.execute('SELECT execution_revision,execution_mode,authorized_capital FROM control WHERE singleton').fetchone()
    release_root=settings.data_dir/'fixture-releases';release_root.mkdir(mode=0o700)
    assert releases.publish_files(settings,row,release_root)
    assert not releases.publish_files(settings,row,release_root)
    assert (release_root/release['release_id']).stat().st_mode&0o777==0o555
    command=execution_control.Activate(action='activate',id=uuid.uuid4(),engineering_hash=activation.engineering_identity(Path.cwd()),
        wallet=book['wallet'],expected_revision=root['execution_revision'],release_id=uuid.UUID(release['release_id']),capital_lamports='1')
    try:execution_control.run_request(dsn,command,settings.config_file.parent)
    except (ValueError,PermissionError) as error:denial=type(error).__name__
    else:raise AssertionError('Qualification cannot activate without a funded owner envelope')
    with psycopg.connect(dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT execution_mode,authorized_capital FROM control WHERE singleton').fetchone()=={'execution_mode':'disabled','authorized_capital':0}
        assert conn.execute('SELECT count(*) AS n FROM execution_control_event').fetchone()['n']==0
    return {'fixture_label':'Synthetic time/input/provider only; actual calculations/guards/publication; no live acceptance.',
        'publication':publication,'shadow_acceptance':accepted,'qualification':verdict,'release':release,'activation_denied':denial,
        'book_id':str(identity),'immutable_release_directory':str(release_root/release['release_id']),'trading_authorized':False}
