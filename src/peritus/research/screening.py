"""Trusted forward-only screen-to-study evidence gate (no model-provided returns)."""
from peritus.research.spec import EdgeScreenSpec, MomentumSpec, StudySpec
from peritus.research.gates import development_coverage
from peritus.research.policy import load_policy


async def required(conn,graph_task_id,spec):
    if spec.opportunity_policy is not None:return True
    if not graph_task_id:return False
    row=await (await conn.execute("""SELECT manifest->'context'->'research_plan'->>'version' AS version
        FROM research_graph_task WHERE id=%s""",(str(graph_task_id),))).fetchone()
    return bool(row and row['version']=='bounded_research_agenda_v2')


def matched(screen,study):
    keys=set(MomentumSpec.model_fields)-{'name','mechanism','falsifier','maximum_trials'}
    if screen.model_dump(include=keys)!=study.model_dump(include=keys):return False
    return all(getattr(screen.edge_costs,name)==getattr(study,name) for name in (
        'network_fee_lamports','account_rent_lamports','uncertain_friction_bps',
        'maximum_pool_participation_bps','maximum_entry_cost_bps','maximum_operation_lamports','exit_delay_seconds'))


async def evidence(conn,settings,request,spec,health,graph_task_id,*,source_hash=None):
    """Recheck the original published report at proposal and serial admission."""
    if isinstance(spec,EdgeScreenSpec):return None
    if spec.feature=='depth_deficit_avoidance':return None  # original non-qualifying matched protocol
    if not await required(conn,graph_task_id,spec):return None
    if not isinstance(spec,StudySpec) or spec.opportunity_policy is None or request.screen_run_id is None:
        raise ValueError('Edge discovery requires a counted edge_screen before a matching stability study')
    from peritus.research.tools import report
    from peritus.engine.edge import supports
    row,original,sha=await report(conn,settings,request.screen_run_id)
    if row['kind']!='factor_screen' or row['config'].get('cost_model')!='independent_native_round_trips_v1':
        raise ValueError('Original cost-aware edge screen required, not a gross diagnostic')
    screen=EdgeScreenSpec.model_validate(row['config'])
    if not matched(screen,spec):raise ValueError('Study changes the original screened formation, horizon, eligibility or costs')
    batch=await (await conn.execute('SELECT program_id,starts_at,development_end FROM research_batch WHERE id=%s',(row['batch_id'],))).fetchone()
    if not batch or not batch['program_id'] or str(batch['program_id'])!=health['data'].get('program_id'):
        raise ValueError('Screen must belong to the current sealed development program')
    if source_hash is not None and row['source_hash']!=source_hash:
        raise ValueError('Screen and study must use the same verified source')
    diagnostic=original['summary']['edge_diagnostic'];policy=load_policy(settings.config_file.parent)
    if (original.get('qualification_eligible') is not False or original.get('scope')!='development_independent_edge_diagnostic'
        or diagnostic.get('original_coverage_complete') is not True or not development_coverage(row['summary']['data'],policy)
        or diagnostic.get('screen_supports_portfolio_study') is not True or not supports(diagnostic['roles'],screen.feature)):
        raise ValueError('Original edge evidence lacks positive complete cost-aware support')
    return {'run_id':str(row['id']),'report_sha256':sha,'config_hash':row['config_hash'],
        'dataset_hash':row['dataset_hash'],'source_hash':row['source_hash'],'program_id':str(batch['program_id']),
        'maximum_complete_experiment_configurations':6,'screen_supports_portfolio_study':True,
        'qualification_eligible':False}
