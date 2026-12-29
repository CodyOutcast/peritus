"""Freeze actual counted development inputs before starting isolated compute.

The permanent tool ledger owns these internal receipts. Historical publications
are left alone; a recovery receipt declares the next compute, never a past test.
"""
from datetime import timedelta
import hashlib
import threading
import uuid

from psycopg.types.json import Jsonb

from peritus.research.files import canonical,development_scope
from peritus.research.spec import ScreenSpec,ReplaySpec,StudySpec,parse_screen

ACTION='freeze_experiment_plan'
KINDS=('factor_screen','portfolio_replay','replay_study')


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def packet(settings,directory,kind,stopped):
    from peritus.research.jobs import path,read_json
    from peritus.research.run import check_resources,INPUTS
    metadata={}
    for name in INPUTS:
        file=path(settings,str((directory/name).relative_to(settings.data_dir)))
        if not file.is_file() or not 0<file.stat().st_size<=32*1024**3:
            raise ValueError('Experiment input file missing or unbounded')
        sha=hashlib.sha256();size=0
        with file.open('rb') as stream:
            while chunk:=stream.read(4*1024**2):
                if stopped.is_set():raise RuntimeError('Experiment input verification preempted')
                check_resources(settings);size+=len(chunk);sha.update(chunk)
                if size>32*1024**3:raise ValueError('Experiment input exceeds its bound')
        if size!=file.stat().st_size:raise ValueError('Experiment input changed while freezing')
        metadata[name]={'sha256':sha.hexdigest(),'byte_size':size}
    manifest=read_json(directory/'manifest.json',128*1024**2)
    configuration=read_json(directory/'spec.json')
    spec=parse_screen(configuration) if kind=='factor_screen' else {'portfolio_replay':ReplaySpec,'replay_study':StudySpec}[kind].model_validate(configuration)
    if (getattr(spec,'kind','factor_screen')!=kind or spec.model_dump()!=configuration or manifest.get('schema_version')!=2
        or not development_scope(manifest) or manifest.get('acceptance',{}).get('integrity')!='passed'
        or manifest.get('dataset_hash')!=digest({k:v for k,v in manifest.items() if k!='dataset_hash'})
        or manifest.get('source_hash')!=metadata['source.tar.gz']['sha256']
        or manifest.get('rounds_sha256')!=metadata['rounds.jsonl.gz']['sha256']):
        raise ValueError('Experiment input manifest/configuration identity rejected')
    return manifest,spec,metadata


async def freeze(settings,guard,directory,kind):
    """Commit the original actual scope, policy and all counted books before I/O."""
    from peritus.research import run
    from peritus.research.dataset import stamp
    stopped=threading.Event()
    if getattr(guard,'job_id',None) is not None:
        # The final multi-GB digest pass also needs the checked job heartbeat.
        # Supervision uses the original guard connection, never another lease.
        from peritus.research.jobs import threaded
        manifest,spec,metadata=await threaded(packet,None,guard,settings,stopped,settings,directory,kind,stopped)
    else:
        from peritus.research.historical_acceptance import joined_thread
        manifest,spec,metadata=await joined_thread(packet,settings,directory,kind,stopped,stopped=stopped)
    identity=digest({'kind':kind,'dataset':manifest['dataset_hash'],'config':spec.digest,'source':manifest['source_hash']})
    run_id=uuid.uuid5(run.NAMESPACE,identity);call_id=uuid.uuid5(run_id,ACTION)
    await guard.check();conn=guard.connection
    async with conn.transaction():
        await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
        await conn.execute('SELECT pg_advisory_xact_lock(71933509)')
        intact=await (await conn.execute('SELECT research_round_guards_intact() AS value')).fetchone()
        if not intact['value']:raise ValueError('Experiment requires intact shared research guards')
        row=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(run_id,))).fetchone()
        if (row is None or row['identity_hash']!=identity or row['state']!='running' or row['config']!=spec.model_dump()
            or row['kind']!=kind or row['config_hash']!=spec.digest or row['source_hash']!=manifest['source_hash']
            or row['dataset_hash']!=manifest['dataset_hash']):raise ValueError('Experiment requires its original running counted result')
        counted=await (await conn.execute('''SELECT t.*,r.maximum_trials,r.manifest_hash,r.policy_hash,b.policy
            FROM research_round_trial t JOIN research_round r ON r.id=t.round_id JOIN research_batch b ON b.id=t.batch_id
            WHERE t.batch_id=%s AND t.variant_id=%s''',(row['batch_id'],row['variant_id']))).fetchone()
        if counted is None:raise ValueError('Experiment requires its permanent shared trial reservation')
        acceptance=manifest['acceptance'];begins=acceptance.get('period_start');ends=acceptance.get('period_end')
        if bool(begins)!=bool(ends):raise ValueError('Experiment observed data scope is incomplete')
        if begins:
            begin=stamp(begins);end=stamp(ends)+timedelta(minutes=1)
            from datetime import datetime,timezone
            if not begin<end<=datetime.now(timezone.utc):raise ValueError('Experiment scope must be observed, settled data')
            clear=await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS value',(begin,end))).fetchone()
            if not clear['value']:raise ValueError('Experiment cannot disclose protected financial dates')
        if manifest['scope']=='supplied_exposed_development':
            from peritus.research.historical_acceptance import verify_publication
            origin=manifest['supplied_acceptance']
            export=await (await conn.execute('SELECT * FROM historical_export WHERE export_hash=%s',(origin['export_sha256'],))).fetchone()
            if export is None:raise ValueError('Experiment supplied acceptance unavailable')
            verify_publication(export)
            if (origin['original_dataset_hash']!=export['dataset_hash'] or origin['original_source_hash']!=export['source_hash']
                or origin['original_manifest_sha256']!=export['files']['manifest.json']['sha256']):
                raise ValueError('Experiment supplied provenance differs from its original acceptance')
        references={};protocol={'version':'single_reviewed_development_configuration_v1'}
        if isinstance(spec,StudySpec):
            from peritus.engine.study import plan,reference_specs
            from peritus.engine.money import account_scope
            with account_scope(spec.account_currency):protocol=plan(spec)
            for role,reference in reference_specs(spec).items():
                if role=='candidate':continue
                original=await (await conn.execute('''SELECT t.*,v.config_hash,v.config FROM research_run_reference ref
                    JOIN research_round_trial t ON t.variant_id=ref.variant_id AND t.batch_id=%s
                    JOIN strategy_variant v ON v.id=t.variant_id WHERE ref.run_id=%s AND ref.role=%s''',
                    (row['batch_id'],run_id,role))).fetchone()
                if original is None or original['round_id']!=counted['round_id'] or original['config']!=reference.model_dump():
                    raise ValueError('Experiment lacks an original counted mandatory reference or coarse neighbor')
                references[role]={'variant_id':str(original['variant_id']),'calculation_hash':original['calculation_hash'],
                    'config_hash':original['config_hash'],'configuration':original['config']}
        value={'version':'frozen_experiment_plan_v1','run_id':str(run_id),'variant_id':str(row['variant_id']),
            'batch_id':str(row['batch_id']),'round_id':str(counted['round_id']),'round_manifest_hash':counted['manifest_hash'],
            'policy_hash':counted['policy_hash'],'policy':counted['policy'],'maximum_trials':counted['maximum_trials'],
            'family_key':counted['family_key'],'family_allowance':counted['family_allowance'],
            'calculation_hash':counted['calculation_hash'],'configuration':spec.model_dump(),'config_hash':spec.digest,
            'source_hash':manifest['source_hash'],'dataset_hash':manifest['dataset_hash'],'inputs':metadata,
            'actual_data_scope':{'scope':manifest['scope'],'acceptance':acceptance,
                'supplied_acceptance':manifest.get('supplied_acceptance'),'coverage_gaps_hash':digest(manifest.get('coverage_gaps',[]))},
            'mechanism':spec.mechanism,'falsifier':spec.falsifier,'protocol':protocol,'references':references,
            'counted_configurations':1+len(references),'planning_scope':'before_next_compute_with_original_inputs',
            'historical_predeclaration_claimed':False,'trading_authorized':False,'qualification_eligible':False}
        request={'action':ACTION,'run_id':str(run_id)}
        result={'action':ACTION,'data':value,'trading_authorized':False,'qualification_eligible':False}
        old=await (await conn.execute('SELECT * FROM research_tool_call WHERE id=%s',(call_id,))).fetchone()
        if old:
            if (old['request']!=request or old['request_hash']!=digest(request) or old['result']!=result
                or old['result_hash']!=digest(result)):raise ValueError('Original frozen experiment plan changed')
        else:
            await conn.execute('''INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash)
                VALUES(%s,%s,%s,%s,%s,%s)''',(call_id,ACTION,Jsonb(request),digest(request),Jsonb(result),digest(result)))
        from peritus.research.admission import bind_plan
        await bind_plan(conn,run_id,call_id,digest(result))
    return call_id
