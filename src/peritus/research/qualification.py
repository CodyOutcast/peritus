"""Trusted original-evidence qualification and immutable release manifests.

Numerical success is separate from accepted execution and operational evidence.
Neither model proposals nor unsigned diagnostic labels are admission receipts.
No key, provider call, source deployment or activation happens in this module.
"""
import hashlib
import json
from pathlib import Path
import uuid

from psycopg.types.json import Jsonb

from peritus.research.files import canonical,checksum
from peritus.research.gates import assess,development_coverage
from peritus.research.policy import ResearchPolicy
from peritus.research.spec import ReplaySpec,StudySpec
from peritus.research.calendar import serialized
from peritus.research import run
from peritus.research.evaluate import audit_compatible
from peritus.research.job_fence import singleton
from peritus.execution import shadow_publication
from peritus.operations.evaluation_cache import verify_copy


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def verifier_identity():
    root=Path(__file__).resolve().parents[1]
    return digest({name:checksum(root/name) for name in ('research/qualification.py','research/releases.py',
        'execution/shadow_acceptance.py','execution/acceptance.py','execution/simulation.py','execution/effect_accounts.py','research/gates.py','research/policy.py','research/metrics.py',
        'research/evaluate.py','research/files.py','research/spec.py','research/batch_selection.py','research/finalists.py',
        'research/historical_quality.py','research/history_exception.py','research/calendar.py')})


def verify_receipt(row):
    report=row['report'];evidence=row['evidence']
    if (digest(report)!=row['report_hash'] or digest(evidence)!=row['evidence_hash']
        or report.get('evidence_hash')!=row['evidence_hash'] or report.get('version')!='strategy_qualification_v1'
        or report.get('trading_authorized') is not False or report.get('activation_required') is not True
        or any(report.get(key)!=str(row[key]) for key in ('book_id','finalist_id','variant_id','batch_id'))
        or any(report.get(key)!=row[key] for key in ('source_hash','config_hash','policy_hash','shadow_report_hash'))):
        raise ValueError('Original qualification receipt identity or evidence changed')
    return report


def risk_manifest(spec):
    return {key:spec.model_dump()[key] for key in ('account_currency','signal_currency','cost_model','initial_cash_units',
        'token_allocation_bps','normalization','top_n','maximum_drawdown_bps','minimum_cash_units',
        'maximum_operation_lamports','maximum_pool_participation_bps','network_fee_lamports','account_rent_lamports',
        'uncertain_friction_bps','maximum_entry_cost_bps')}


def comparison_risk_manifest(spec):
    # Selection rules within one aggregate allocation do not create separate
    # cash/cost budgets. Actual shared limits and assumptions must still match.
    return {key:value for key,value in risk_manifest(spec).items() if key not in ('top_n','normalization')}


def source_model(config):
    return (StudySpec if config.get('kind')=='replay_study' else ReplaySpec).model_validate(config)


def book_summary(report,config_hash):
    if report['kind']=='portfolio_replay':return report['summary']
    if report['kind']!='replay_study':raise ValueError('Qualification needs a net portfolio study')
    for book in report['summary']['cases']['baseline']['books'].values():
        if book['config_hash']==config_hash:return book['summary']
    raise ValueError('Counted candidate is absent from original source study')


def numeric_development(report,manifest,spec,policy,config_hash):
    metrics=book_summary(report,config_hash)
    return assess(metrics,'development',policy,coverage_complete=development_coverage(manifest['acceptance'],policy)
        and not metrics.get('counts',{}).get('unresolved_evidence_boundary',0),config_hash=config_hash)


async def original_run(conn,settings,run_id,config_hash):
    from peritus.research.tools import report
    row,value,report_hash=await report(conn,settings,run_id)
    artifacts=await (await conn.execute('SELECT * FROM research_artifact WHERE run_id=%s',(run_id,))).fetchall()
    expected=set(run.INPUTS+run.OUTPUTS)
    if ({a['name'] for a in artifacts}!=expected or any(a['verified_remote_at'] is None or
        a['remote_key']!='peritus/research/objects/'+a['sha256'] for a in artifacts)):
        raise RuntimeError('Qualification waits for the complete original research archive')
    files={a['name']:a for a in artifacts}
    for name in ('manifest.json','spec.json','source.tar.gz','report.json'):
        verify_copy(settings.data_dir,files[name]['relative_path'],files[name],('research/runs',))
    manifest=json.loads((settings.data_dir/files['manifest.json']['relative_path']).read_text())
    spec=source_model(row['config'])
    if (manifest['dataset_hash']!=row['dataset_hash'] or digest({k:v for k,v in manifest.items() if k!='dataset_hash'})!=row['dataset_hash']
        or files['source.tar.gz']['sha256']!=row['source_hash']):raise ValueError('Qualification original run identity changed')
    from peritus.research.jobs import directory
    scratch=directory(settings,'evaluation/qualification')
    async with run.pinned_kernel(settings.config_file.parent.parent,settings.data_dir/files['source.tar.gz']['relative_path'],
        row['source_hash'],scratch) as frozen:
        audit_compatible(settings.config_file.parent.parent,frozen)
        for name in ('engine/evaluation.py','engine/study.py','engine/replay.py','engine/risk.py','research/gates.py','research/policy.py','research/metrics.py'):
            if checksum(frozen/'src/peritus'/name)!=checksum(settings.config_file.parent.parent/'src/peritus'/name):
                raise ValueError('Qualification verifier differs from the frozen original runtime')
        if manifest['acceptance'].get('historical_quality') is not None:
            for name in ('src/peritus/research/historical_quality.py','src/peritus/research/history_exception.py',
                'src/peritus/research/calendar.py','config/research/historical_quality_policy.json'):
                if checksum(frozen/name)!=checksum(settings.config_file.parent.parent/name):
                    raise ValueError('Qualification historical quality source differs')
    run.validate_report(value,spec,manifest,row['source_hash'],row['kind'])
    book_summary(value,config_hash)
    return row,value,manifest,spec,report_hash


async def validation_result(conn,settings,commitment):
    row=await (await conn.execute('''SELECT p.*,r.spec,r.spec_hash,r.inputs,r.relative_path,r.dataset_hash,
        a.result,a.outputs FROM evaluation_release p JOIN evaluation_run r ON r.id=p.run_id
        JOIN evaluation_attempt a ON a.id=p.attempt_id WHERE r.validation_id=%s''',(commitment['id'],))).fetchone()
    if row is None:return None
    from peritus.research.evaluation_spec import EvaluationSpec
    from peritus.engine.evaluation import validate_report
    spec=EvaluationSpec.model_validate(row['spec'])
    if (spec.digest!=row['spec_hash'] or spec.begins_at!=commitment['begins_at'] or spec.ends_at!=commitment['ends_at']
        or spec.source_hash!=commitment['source_hash'] or spec.bindings()['candidate'].digest!=commitment['config_hash']):
        raise ValueError('Qualification validation calendar identity changed')
    artifacts=await (await conn.execute('SELECT * FROM evaluation_artifact WHERE run_id=%s',(row['run_id'],))).fetchall()
    expected=row['inputs']|row['outputs']
    if ({a['name'] for a in artifacts}!=set(expected) or any(a['verified_remote_at'] is None or
        a['remote_key']!='peritus/research/objects/'+a['sha256'] or any(a[k]!=expected[a['name']][k] for k in ('sha256','byte_size')) for a in artifacts)):
        raise RuntimeError('Qualification waits for the original complete validation archive')
    files={a['name']:a for a in artifacts}
    for name in ('manifest.json','report.json'):
        verify_copy(settings.data_dir,files[name]['relative_path'],files[name],('research/evaluations',))
    manifest=json.loads((settings.data_dir/files['manifest.json']['relative_path']).read_text())
    report=json.loads((settings.data_dir/files['report.json']['relative_path']).read_text())
    if (report!=row['result'] or report['summary']!=row['summary'] or report['outcome']!=row['outcome']
        or manifest['dataset_hash']!=row['dataset_hash']
        or digest({k:v for k,v in manifest.items() if k!='dataset_hash'})!=row['dataset_hash']):
        raise ValueError('Original validation report changed')
    validate_report(report,spec,manifest)
    return {'run_id':str(row['run_id']),'report_hash':files['report.json']['sha256'],'outcome':row['outcome'],
        'numeric_gate':row['summary'].get('numeric_gate'),'coverage':row['summary']['coverage'],
        'insufficient_reasons':row['summary']['insufficient_reasons']}


def verdict(evidence):
    """Pure final decision over a trusted loader's exact original evidence.

    This function alone is not a public acceptance API. SQL publication binds
    the referenced original rows; an accepted execution receipt needs its own
    trusted producer, not a caller-supplied boolean or a review-note label.
    """
    policy=ResearchPolicy.model_validate(evidence['policy']);missing=[];failed=[]
    for stage in ('development','validation','calibration'):
        record=evidence.get(stage)
        if record is None:missing.append(stage+'_evidence_missing');continue
        gate=record.get('numeric_gate')
        if gate is None:missing.append(stage+'_numeric_evidence_missing');continue
        if gate['policy_hash']!=policy.digest or gate['stage']!=('validation' if stage=='validation' else 'development'):
            raise ValueError('Qualification gate policy/stage changed')
        if gate['outcome']=='rejected':failed.append(stage+'_numeric_rejection')
        elif gate['outcome']!='passed':missing.append(stage+'_numeric_evidence_insufficient')
        if record.get('outcome')!='exploratory_only':missing.append(stage+'_complete_study_insufficient')
    if (evidence.get('development') or {}).get('plateau_selected') is not True:missing.append('development_batch_winner_not_selected_before_freeze')
    if (evidence.get('calibration') or {}).get('plateau_selected') is not True:missing.append('registered_robust_plateau_not_selected')
    if not evidence.get('source_reviews'):missing.append('frozen_source_review_missing')
    if not 1<=len(set(evidence['trials']))==len(evidence['trials'])<=(1000 if evidence.get('program') else policy.maximum_trials):raise ValueError('Qualification counted trial allowance changed')
    shadow=evidence['shadow'];execution=evidence.get('execution')
    accepted=bool(execution and execution.get('outcome')=='accepted' and execution.get('original_evidence_verified') is True)
    operational=bool(accepted and execution.get('operational_ok') is True)
    gate=assess(shadow['summary'],'shadow',policy,coverage_complete=shadow['coverage_complete'],
        execution_accepted=accepted,operational_ok=operational,evidence_begins_at=shadow['begins_at'],
        evidence_ends_at=shadow['ends_at'],config_hash=evidence['config_hash'])
    if not accepted:missing.append('accepted_execution_receipt_missing')
    if not operational:missing.append('operational_acceptance_missing')
    if gate['failed_reasons']:failed.extend('shadow_'+reason for reason in gate['failed_reasons'])
    missing.extend('shadow_'+reason for reason in gate['insufficient_reasons'])
    if execution and (execution['book_id']!=evidence['book_id'] or execution['shadow_report_hash']!=evidence['shadow_report_hash']
        or execution['source_hash']!=evidence['source_hash'] or execution['config_hash']!=evidence['config_hash']):
        raise ValueError('Execution acceptance belongs to another original experiment')
    eligible=not missing and not failed
    return {'version':'strategy_qualification_v1','verifier_hash':verifier_identity(),'book_id':evidence['book_id'],'finalist_id':evidence['finalist_id'],
        'variant_id':evidence['variant_id'],'batch_id':evidence['batch_id'],'source_hash':evidence['source_hash'],
        'config_hash':evidence['config_hash'],'policy_hash':policy.digest,'shadow_report_hash':evidence['shadow_report_hash'],
        'evidence_hash':digest(evidence),'outcome':'insufficient_evidence' if missing else 'rejected' if failed else 'qualified_for_proposal',
        'missing_reasons':sorted(set(missing)),'failed_reasons':sorted(set(failed)),'shadow_gate':gate,
        'qualification_eligible':eligible,'scope':'trusted_qualification_assessment','trading_authorized':False,
        'activation_required':True}


async def collect(conn,settings,book_id):
    publication=await (await conn.execute('SELECT * FROM shadow_publication WHERE book_id=%s',(book_id,))).fetchone()
    if publication is None:raise RuntimeError('Qualification waits for the original completed shadow publication')
    shadow_publication.verify_publication(publication)
    artifacts=await (await conn.execute('SELECT * FROM shadow_artifact WHERE book_id=%s',(book_id,))).fetchall()
    if ({a['name'] for a in artifacts}!=set(shadow_publication.FILES) or any(a['verified_remote_at'] is None
        or a['remote_key']!='peritus/research/job-objects/'+a['sha256']
        or any(a[k]!=publication['files'][a['name']][k] for k in ('sha256','byte_size')) for a in artifacts)):
        raise RuntimeError('Qualification waits for the entire original shadow archive')
    finalist=await (await conn.execute('SELECT * FROM finalist_commitment WHERE id=%s',(publication['finalist_id'],))).fetchone()
    batch=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(finalist['batch_id'],))).fetchone()
    validation=await (await conn.execute('SELECT * FROM validation_commitment WHERE batch_id=%s',(batch['id'],))).fetchone()
    if batch['calendar_version']!='prospective_v2' or validation is None:raise ValueError('Qualification requires the actual prospective calendar')
    policy=ResearchPolicy.model_validate(batch['policy'])
    trials=await (await conn.execute('SELECT variant_id FROM strategy_trial WHERE batch_id=%s ORDER BY variant_id',(batch['id'],))).fetchall()
    result={'version':'original_qualification_evidence_v1','book_id':str(book_id),'finalist_id':str(finalist['id']),
        'variant_id':str(finalist['variant_id']),'batch_id':str(batch['id']),'source_hash':finalist['source_hash'],
        'config_hash':finalist['config_hash'],'policy':batch['policy'],'shadow_report_hash':publication['report_hash'],
        'trials':[str(t['variant_id']) for t in trials],'shadow':publication['report'],'execution':None}
    if batch.get('program_id'):
        program=await (await conn.execute('SELECT * FROM research_effective_program(%s)',(batch['program_id'],))).fetchone()
        from peritus.research.tools import json_value
        result['program']=json_value(program)
        result['calibration_mode']='frozen_development_candidate_reused_without_oos_retuning'
    result['calendar']={'development':serialized([{'begins_at':batch['starts_at'],'ends_at':batch['development_end']}]),
        'validation':serialized([{'begins_at':validation['begins_at'],'ends_at':validation['ends_at']}]),
        'validation_frozen_at':validation['committed_at'].isoformat(),'finalist_frozen_at':finalist['committed_at'].isoformat(),
        'shadow':serialized([{'begins_at':finalist['begins_at'],'ends_at':finalist['ends_at']}])}
    rows=await (await conn.execute('''SELECT r.id,r.variant_id,r.kind,r.state,r.outcome,r.config_hash,r.source_hash,r.dataset_hash,
        r.error_type,a.sha256 AS report_hash,a.remote_key AS report_remote_key,a.verified_remote_at
        FROM research_run r LEFT JOIN research_artifact a ON a.run_id=r.id AND a.name='report.json'
        WHERE r.batch_id=%s ORDER BY r.created_at,r.id LIMIT 1001''',(batch['id'],))).fetchall()
    if len(rows)>1000:raise RuntimeError('Qualification trial evidence exceeds bounded manifest capacity')
    from peritus.research.tools import json_value
    result['trial_evidence']=json_value(rows)
    if publication['report']['source_hash']!=finalist['source_hash'] or publication['report']['config_hash']!=finalist['config_hash']:
        raise ValueError('Qualification shadow finalist identity changed')
    for stage,commitment in (('development',validation),('calibration',finalist)):
        row,report,manifest,spec,report_hash=await original_run(conn,settings,commitment['source_run_id'],commitment['config_hash'])
        actual=[{'begins_at':batch['starts_at'],'ends_at':batch['development_end']}]
        if stage=='calibration' and not batch.get('program_id'):actual.append({'begins_at':validation['begins_at'],'ends_at':validation['ends_at']})
        if (row['batch_id']!=batch['id'] or row['source_hash']!=commitment['source_hash']
            or manifest['acceptance'].get('evidence_windows')!=serialized(actual)):
            raise ValueError('Qualification data includes unassigned or intervening dates')
        result[stage]={'run_id':str(row['id']),'source_hash':row['source_hash'],'dataset_hash':row['dataset_hash'],
            'report_hash':report_hash,'outcome':report['outcome'],
            'numeric_gate':numeric_development(report,manifest,spec,policy,commitment['config_hash']),
            'plateau_selected':False}
        from peritus.research.batch_selection import selected_before_commitment
        receipt=await selected_before_commitment(conn,commitment,'development' if stage=='development' or batch.get('program_id') else 'calibration')
        result[stage]['selection']=receipt
        result[stage]['plateau_selected']=bool(receipt and receipt['selected'])
        if stage=='calibration':
            result['risk']=risk_manifest(spec)
            result['configuration']=spec.model_dump()
            result['dependencies']={name:checksum(settings.config_file.parent.parent/name) for name in ('pyproject.toml','uv.lock')}
    result['validation']=await validation_result(conn,settings,validation)
    result['source_reviews']=await source_reviews(conn,finalist['source_run_id'],finalist['source_hash'])
    from peritus.execution.shadow_acceptance import record
    result['execution']={**await record(conn,book_id),'original_evidence_verified':True}
    return result


async def source_reviews(conn,run_id,source_hash):
    """Retain independently generated model opinions as provenance, never gates."""
    from peritus.research.inference_contracts import ResearchReview
    from peritus.research.model_contracts import Contract
    rows=await (await conn.execute("SELECT id,text,tool_call_id FROM research_note WHERE run_id=%s AND kind='source_review' ORDER BY created_at,id LIMIT 20",(run_id,))).fetchall()
    report=await (await conn.execute("SELECT sha256 FROM research_artifact WHERE run_id=%s AND name='report.json'",(run_id,))).fetchone()
    result=[]
    for row in rows:
        try:value=json.loads(row['text'])
        except (ValueError,TypeError):continue
        if (not isinstance(value,dict) or value.get('version')!='graph_source_review_v1' or value.get('source_hash')!=source_hash
            or value.get('run_id')!=str(run_id) or value.get('scope')!='untrusted_model_review'
            or not report or value.get('report_sha256')!=report['sha256']):continue
        try:operation_id=uuid.UUID(value['model_operation_id'])
        except (ValueError,KeyError,TypeError):continue
        operation=await (await conn.execute("SELECT * FROM model_operation WHERE id=%s AND state='completed'",(operation_id,))).fetchone()
        if operation is None:continue
        if digest(operation['result'])!=operation['result_hash']:raise ValueError('Original review model result changed')
        original=operation['result']
        if original.get('response_contract_hash')!=Contract(ResearchReview).identity or original.get('profile')!='review':continue
        review=ResearchReview.model_validate_json(canonical(original['result']),strict=True).model_dump(mode='json')
        if digest(review)!=value.get('review_sha256') or review['referenced_runs']!=[str(run_id)]:continue
        result.append({'note_id':str(row['id']),'tool_call_id':str(row['tool_call_id']),'model_operation_id':str(operation_id),
            'source_hash':source_hash,'report_sha256':value['report_sha256'],'review_sha256':digest(review),
            'model_result_hash':operation['result_hash'],'scope':'untrusted_model_review'})
    return result


async def qualify(settings,book_id):
    """Once-only original verdict. Retries return the committed receipt first."""
    async with singleton(settings.database_dsn) as guard:
        if guard is None:return {'state':'waiting','reason':'research_or_retention_active','trading_authorized':False}
        old=await (await guard.execute('SELECT * FROM strategy_qualification WHERE book_id=%s',(book_id,))).fetchone()
        if old:
            return {'deduplicated':True,**verify_receipt(old)}
        from peritus.operations.boundary import check
        if check(settings)['state']!='passed':raise RuntimeError('Qualification requires the evaluator permission boundary')
        run.check_resources(settings)
        # Configure before BEGIN: the fence watcher may probe the connection
        # between awaits, so SET TRANSACTION after BEGIN is not reliable here.
        await guard.execute("SET default_transaction_isolation='repeatable read'")
        async with guard.connection.transaction():
            evidence=await collect(guard.connection,settings,book_id);report=verdict(evidence)
            await guard.check()
            await guard.execute('''INSERT INTO strategy_qualification(book_id,finalist_id,variant_id,batch_id,source_hash,config_hash,
                policy_hash,shadow_report_hash,evidence,evidence_hash,report,report_hash)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(book_id,uuid.UUID(report['finalist_id']),uuid.UUID(report['variant_id']),
                uuid.UUID(report['batch_id']),report['source_hash'],report['config_hash'],report['policy_hash'],report['shadow_report_hash'],
                Jsonb(evidence),digest(evidence),Jsonb(report),digest(report)))
        return {'deduplicated':False,**report}
