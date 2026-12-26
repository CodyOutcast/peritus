"""Trusted forward-only screen-to-study evidence gate (no model-provided returns)."""
from peritus.research.spec import EdgeScreenSpec, MomentumSpec, StudySpec
from peritus.research.gates import development_coverage
from peritus.research.policy import load_policy
from peritus.research.files import canonical


async def required(conn,graph_task_id,spec):
    if spec.opportunity_policy is not None:return True
    if not graph_task_id:return False
    row=await (await conn.execute("""SELECT manifest->'context'->'research_plan'->>'version' AS version,
        manifest->>'version'='bounded_research_graph_v1' AND NOT (manifest->'context' ? 'research_plan') AS legacy
        FROM research_graph_task WHERE id=%s""",(str(graph_task_id),))).fetchone()
    if not row:raise ValueError('Original graph task unavailable')
    return not (row.get('legacy') or row['version']=='bounded_research_agenda_v1')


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
    mandatory=await required(conn,graph_task_id,spec)
    data=health.get('data') if isinstance(health,dict) else None
    if not mandatory and isinstance(data,dict) and not data.get('program_id'):return None
    if (not isinstance(spec,StudySpec) or spec.study_version!='matched_replay_stability_v2'
            or spec.opportunity_policy is None or request.screen_run_id is None):
        raise ValueError('Edge discovery requires a counted edge_screen before a matching stability study')
    if not isinstance(data,dict) or not data.get('program_id'):
        raise ValueError('Current sealed development program unavailable')
    from peritus.research.tools import report
    row,original,sha=await report(conn,settings,request.screen_run_id)
    if row['kind']!='factor_screen' or row['config'].get('cost_model')!='independent_native_round_trips_v1':
        raise ValueError('Original cost-aware edge screen required, not a gross diagnostic')
    screen=EdgeScreenSpec.model_validate(row['config'])
    if not matched(screen,spec):raise ValueError('Study changes the original screened formation, horizon, eligibility or costs')
    batch=await (await conn.execute('SELECT program_id,starts_at,development_end FROM research_batch WHERE id=%s',(row['batch_id'],))).fetchone()
    if not batch or not batch['program_id'] or str(batch['program_id'])!=data['program_id']:
        raise ValueError('Screen must belong to the current sealed development program')
    if source_hash is not None and row['source_hash']!=source_hash:
        raise ValueError('Screen and study must use the same verified source')
    diagnostic=original['summary']['edge_diagnostic'];policy=load_policy(settings.config_file.parent)
    if (original.get('qualification_eligible') is not False or original.get('scope')!='development_independent_edge_diagnostic'
        or diagnostic.get('original_coverage_complete') is not True or not development_coverage(row['summary']['data'],policy)
        or diagnostic.get('screen_supports_portfolio_study') is not True
        or not checked_support(diagnostic,screen,row['summary']['data'])):
        raise ValueError('Original edge evidence lacks positive complete cost-aware support')
    return {'run_id':str(row['id']),'report_sha256':sha,'config_hash':row['config_hash'],
        'dataset_hash':row['dataset_hash'],'source_hash':row['source_hash'],'program_id':str(batch['program_id']),
        'maximum_complete_experiment_configurations':6,'screen_supports_portfolio_study':True,
        'qualification_eligible':False}


def checked_support(diagnostic,spec,acceptance):
    """Verify daily sufficient statistics before trusting the engine's verdict."""
    from collections import Counter
    from datetime import date
    import math
    from peritus.engine.edge import ROLES,supports

    def require(valid):
        if not valid:raise ValueError('Inconsistent edge diagnostic or missing positive complete evidence')

    def count(value):
        return type(value) is int and value>=0

    roles=diagnostic.get('roles')
    require(isinstance(roles,dict) and set(roles)==set(ROLES))
    formed=diagnostic.get('formed_decisions')
    abstained=diagnostic.get('abstained_decisions')
    require(count(formed) and count(abstained) and formed>=abstained)
    windows=acceptance.get('evidence_windows',[])
    selections=None
    for book in roles.values():
        require(isinstance(book,dict) and isinstance(book.get('daily'),dict))
        totals=Counter()
        active=positive=0
        by_day={}
        for day,values in sorted(book['daily'].items()):
            require(date.fromisoformat(day).isoformat()==day and isinstance(values,dict))
            require(not windows or any(w['begins_at'][:10]<=day<w['ends_at'][:10] for w in windows))
            for key,value in values.items():
                if key=='gross_reference_sum':require(type(value) in (int,float) and math.isfinite(value))
                elif key=='net_pnl_lamports':require(type(value) is int)
                else:require(count(value))
            d=Counter(values)
            by_day[day]=d['selected_opportunities']
            require(by_day[day]>0 and by_day[day]==sum(d[k] for k in
                ('observed','entry_unavailable','exit_unavailable','right_censored')))
            require(d['wins']<=d['observed'] and d['gross_reference_observed']<=d['observed'])
            require(bool(d['observed'])==bool(d['entry_notional_lamports']))
            require(d['observed'] or not (d['net_pnl_lamports'] or d['modeled_cost_lamports']))
            require(bool(d['exit_unavailable'])==bool(d['unrecovered_entry_cost_lamports']))
            active+=int(d['observed']>0)
            positive+=int(d['net_pnl_lamports']>0)
            totals.update(d)
        if selections is None:selections=by_day
        require(selections==by_day)
        n=totals['selected_opportunities']
        require(formed-abstained<=n<=(formed-abstained)*spec.top_n)
        mints=book.get('distinct_observed_mints')
        require(count(mints) and int(totals['observed']>0)<=mints<=totals['observed'])
        pnl=totals['net_pnl_lamports']
        base=totals['entry_notional_lamports']
        complete=not (totals['exit_unavailable'] or totals['right_censored'])
        observed=pnl/base if base else None
        gross=totals['gross_reference_observed']
        expected={'counts':dict(totals),'observed_utc_days':active,'positive_observed_days':positive,
            'observed_net_return':observed,'complete_net_return':observed if complete else None,
            'observed_gross_reference_return':totals['gross_reference_sum']/gross if gross else None,
            'explicit_cost_over_entry_notional':totals['modeled_cost_lamports']/base if base else None,
            'net_per_reserved_lamport':pnl/(n*spec.edge_costs.reservation_lamports) if complete and n else None,
            'net_lamports_per_formed_decision':pnl/formed if complete and formed else None,
            'zero_recovery_stress_pnl_lamports':pnl-totals['unrecovered_entry_cost_lamports'] if not totals['right_censored'] else None}
        require(canonical({k:book[k] for k in expected if k in book})==canonical(expected))
    return supports(roles,spec.feature)
