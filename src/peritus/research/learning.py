"""Small deterministic agendas and scoped lessons over published development.

No signal previews, model calls, new scheduler or allowance. The immutable task
manifest and experiment receipt retain every plan version and its original facts.
"""
import hashlib
from decimal import Decimal, InvalidOperation

from peritus.research.files import canonical

QUESTIONS={
    'momentum':'Does recent repricing persist after the frozen costs and holding period?',
    'residual_momentum':'Does price persistence contain information beyond observed age and depth?',
    'price_reversal':'Does recent repricing reverse rather than persist?',
    'steady_return_fraction':'Does a sustained price path distinguish persistence from a single jump?',
    'depth_deficit_avoidance':'Do price-stable physical-depth groups supply comparable pre-entry pairs?',
    'low_volatility':'Does sampled price-path stability distinguish subsequent cross-sectional returns?',
    'downside_resilience':'Does limited sampled downside distinguish subsequent cross-sectional returns?',
    'trend_acceleration':'Does changing sampled trend speed contain information beyond total repricing?',
    'price_path_efficiency':'Does directional path efficiency distinguish persistence from oscillation?',
    'range_position':'Does position inside the observed price range distinguish subsequent returns?',
    'physical_depth_growth':'Does observed physical SOL depth growth distinguish subsequent returns?',
    'rank_blend':'Does a bounded weighted combination of reviewed causal ranks distinguish subsequent returns?',
    'observed_activity_imbalance':'Do fresh vendor buy/sell count imbalances contain incremental information beyond sampled prices?',
    'observed_activity_intensity':'Does the ratio of short to longer rolling observed vendor volume distinguish future returns?',
}


def finite(value):
    if isinstance(value,bool) or not isinstance(value,(str,int,float,Decimal)):return None
    try:result=Decimal(str(value))
    except InvalidOperation:return None
    return result if result.is_finite() else None


def diagnostics(value):
    """Project original book facts, keeping financial observations separate from coverage.

    A large drawdown does not prove that the original entry latch fired. Missing
    metrics stay unknown; reference books never supply the candidate's result.
    """
    books={}
    for role,book in sorted((value.get('books') or {}).items()):
        metrics=book.get('metrics') or {};stats=metrics.get('trade_statistics') or {}
        pnl=finite(metrics.get('modeled_net_pnl_account'));sqn=finite(stats.get('sqn'))
        fraction=metrics.get('maximum_drawdown_fraction') or {}
        loss=finite(fraction.get('loss_units'));peak=finite(fraction.get('peak_units'))
        large_drawdown=loss*5>=peak*2 if loss is not None and peak is not None and peak>0 and loss>=0 else None
        costs=metrics.get('costs_account') or {}
        known_costs=[finite(amount) for amount in costs.values()]
        total_costs=sum(known_costs,Decimal(0)) if known_costs and all(amount is not None for amount in known_costs) else None
        books[role]={
            'variant_id':book.get('variant_id'),'config_hash':book.get('config_hash'),
            'account_currency':metrics.get('account_currency'),
            'modeled_net_pnl_account':str(pnl) if pnl is not None else None,
            'sqn':str(sqn) if sqn is not None else None,
            'round_trips':(metrics.get('counts') or {}).get('round_trips'),
            'mints':stats.get('mints'),'utc_trade_days':stats.get('utc_trade_days'),
            'maximum_drawdown_fraction':fraction,
            'negative_observed_pnl':pnl<0 if pnl is not None else None,
            'negative_observed_sqn':sqn<0 if sqn is not None else None,
            'recorded_costs_account':costs,
            'recorded_cost_total_account':str(total_costs) if total_costs is not None else None,
            'drawdown_at_least_40_percent':large_drawdown}
    return {'books':books,'scope':'Original tested books and dataset only; modeled results, no mechanism verdict or qualification.'}


def lesson(value):
    """Compact facts; never convert insufficient support into alpha rejection."""
    sample=value.get('sample') or {}
    result={k:value.get(k) for k in ('run_id','calculation_hash','dataset_hash','report_sha256','configuration',
        'disposition','numeric_outcome','applicability','next_action')}|{
        'insufficient_reasons':value.get('insufficient_reasons',[])[:8],
        'observed_diagnostics':diagnostics(value),
        'sample':{k:sample.get(k) for k in ('decision_counts','complete_decisions','detail_state')},
        'funnel':{k:(sample.get('funnel') or {}).get(k) for k in ('measured_decisions','maximum_per_decision','pre_entry_traits')}}
    if 'edge_diagnostic' in value:
        edge=value['edge_diagnostic'];candidate=edge['roles']['candidate']
        counts=candidate.get('counts',{});known=candidate.get('complete_net_return');gross=candidate.get('observed_gross_reference_return')
        reason=('supported_for_study' if edge['screen_supports_portfolio_study'] else
            'insufficient_original_data_coverage' if edge.get('original_coverage_complete') is not True else
            'insufficient_executable_outcomes' if known is None or counts.get('observed',0)<100 else
            'positive_observed_gross_but_nonpositive_net' if known<=0 and gross is not None and gross>0 else
            'nonpositive_observed_gross_and_net' if known<=0 and gross is not None and gross<=0 else
            'negative_or_zero_after_cost' if known<=0 else 'incremental_or_temporal_support_missing')
        result['edge_evidence']={'support':edge['screen_supports_portfolio_study'],
            'reason':reason,'formed_decisions':edge.get('formed_decisions'),'abstained_decisions':edge['abstained_decisions'],'opportunity_policy':value.get('opportunity_policy'),
            'roles':{name:{k:metrics.get(k) for k in ('complete_net_return','observed_net_return','observed_gross_reference_return','explicit_cost_over_entry_notional',
                'net_per_reserved_lamport','net_lamports_per_formed_decision','zero_recovery_stress_pnl_lamports','observed_utc_days','positive_observed_days','distinct_observed_mints')}|{
                    'counts':{k:metrics.get('counts',{}).get(k,0) for k in ('observed','entry_unavailable','exit_unavailable','right_censored','selected_opportunities','modeled_cost_lamports')}}
                for name,metrics in edge['roles'].items()}}
    return result


# Both the agenda and the exact slot inventory use the same definition.
MEASURED_SCREEN="""d.value#>>'{edge_diagnostic,original_coverage_complete}'='true'
                  AND d.value#>>'{edge_diagnostic,roles,candidate,complete_net_return}' IS NOT NULL
                  AND d.value#>>'{edge_diagnostic,roles,simple_momentum,complete_net_return}' IS NOT NULL
                  AND d.value#>>'{edge_diagnostic,roles,uniform_top_n,complete_net_return}' IS NOT NULL"""


async def counted_coverage(conn,program_id):
    """Count every debit. Separately count distinct, fully measured screen questions."""
    rows=await (await conn.execute(f'''SELECT v.config->>'feature' AS feature,count(*) AS total,
        count(*) FILTER(WHERE b.program_id::text=%s) AS program,
        count(*) FILTER(WHERE v.config->>'kind'='factor_screen') AS screens,
        count(DISTINCT (v.config->'horizon_minutes',v.config->'opportunity_policy',v.config->'components'))
            FILTER(WHERE EXISTS (SELECT FROM research_run r JOIN research_learning_digest d ON d.run_id=r.id
                WHERE r.variant_id=v.id AND r.batch_id=b.id AND r.kind='factor_screen' AND r.state='completed'
                  AND {MEASURED_SCREEN})) AS measured
        FROM strategy_trial t JOIN strategy_variant v ON v.id=t.variant_id
        JOIN research_batch b ON b.id=t.batch_id GROUP BY 1''',(program_id,))).fetchall()
    return {r['feature']:(r['total'],r['program'],r['screens'],r['measured']) for r in rows if r['feature'] in QUESTIONS}


def mechanism_group(feature):
    if feature.startswith('observed_activity_'):return 'observed_activity'
    if feature=='physical_depth_growth':return 'physical_depth'
    if feature=='depth_deficit_avoidance':return 'matched_depth'
    if feature=='rank_blend':return 'rank_combination'
    return 'sampled_price'


def agenda(health,allowance,digests,primitives,coverage=None):
    data=health.get('data',{});remaining=allowance.get('remaining')
    tracks=[]
    for feature in primitives:
        books=4 if feature=='depth_deficit_avoidance' else 1
        state=('awaiting_data' if data.get('development_data_ready') is not True else
            'capacity_unknown' if type(remaining) is not int else 'awaiting_capacity' if remaining<books else 'question_available')
        track={'feature':feature,'question':QUESTIONS[feature],'state':state,
            'minimum_counted_configurations':books}
        if books==4:track.update(comparison_plan='stable, matched deficient, momentum and uniform books',
            qualification_path='requires_separate_reviewed_protocol')
        tracks.append(track)
    if coverage is not None:
        groups={}
        for feature in primitives:
            group=mechanism_group(feature);old=groups.get(group,(0,0,0))
            groups[group]=tuple(a+b for a,b in zip(old,coverage.get(feature,(0,0,0))))
        def priority(track):
            feature=track['feature'];total,program,screens,*measured=coverage.get(feature,(0,0,0))
            group_total,group_program,_=groups[mechanism_group(feature)]
            # Only a preference between otherwise feasible measures. Every
            # historical count, including exhausted attempts, remains counted.
            return (track['state']!='question_available',track['minimum_counted_configurations']>1,
                feature=='rank_blend',group_program,group_total,program,measured[0] if measured else 0,total,screens)
        tracks.sort(key=priority)
    recorded=[]
    for digest in digests[:3]:
        traits=((digest.get('sample') or {}).get('funnel') or {}).get('pre_entry_traits') or {}
        if traits:
            recorded.append({'run_id':digest['run_id'],'report_sha256':digest['report_sha256'],
                'signal_currency':digest['sample'].get('signal_currency'),
                'traits':{name:traits[name] for name in ('age_minutes','initial_physical_depth_sol',
                    'current_physical_depth_account','price_log_change') if name in traits},
                'scope':'Original tested causal eligible cohorts; conditions may differ from a new question.'})
    profile={'version':'research_sample_profile_v1','development_dates':data.get('development_dates',[]),
        'auditor_hash':data.get('auditor_hash'),'development_data_ready':data.get('development_data_ready') is True,
        'historical_exception':bool(data.get('history_exception')),
        'available_inputs':['causal_prices','graduation_age','physical_quote_depth','age_depth_controls','observed_vendor_activity (coverage conditional)'],
        'unavailable_inputs':['exact_swap_volume','distinct_buyers','order_flow','verified_LP_withdrawals'],
        'sample_traits':'recorded_for_prior_tested_cohorts' if recorded else 'unknown_until_recorded_by_a_counted_experiment',
        'recorded_profiles':recorded,
        'limitations':'Capture selection and missing histories limit inference to observed eligible pools.'}
    value={'version':'bounded_research_agenda_v2','round_id':allowance.get('round_id'),
        'capacity_kind':allowance.get('allowance_kind','counted_round'),
        'remaining_configurations':remaining,'sample_profile':profile,'questions':tracks,
        'comparison_policy':'Ordinary fresh mechanisms use one counted edge_screen first. Full stability study needs positive matching original edge evidence; all five books count. Explore distinct horizons, market/individual conditions, lifecycle and observed activity; no arbitrary filters.',
        'qualification_rule':'Original stability and future gates remain required; a single development book cannot qualify.',
        'lessons':[lesson(d) for d in digests[:3]],
        'selection_rule':'Choose causal coherence, faithful measurement and information gained within remaining capacity; never rank predicted profits.',
        'dependencies':['original jobs first','review relevant original lessons','bind an original draft and its discriminating test',
            'reserve all mandatory configurations atomically','publish an evidence digest before any justified follow-up'],
        'revisit_when':'New admissible observations or reviewed evidence addressing the specific limitation; clocks, names and restarts grant no new opportunity.',
        'stop_when':'No faithful affordable unanswered test exists; waiting is successful and creates no paid cycle.',
        'scope':'planning_only_no_trial_or_data_authority'}
    if coverage is not None:
        columns=['feature','all_counted','current_program_counted','screen_counted']
        if any(len(row)==4 for row in coverage.values()):columns.append('complete_screen_questions')
        value['breadth_coverage']={'columns':columns,
            'rows':[[t['feature'],*coverage.get(t['feature'],(0,)*(len(columns)-1))] for t in tracks],
            'rule':'Question order prefers less-covered causal measurement groups and configurations, never expected return or extra allowance.'}
    return value|{'plan_hash':hashlib.sha256(canonical(value)).hexdigest()}


async def recent(conn):
    return (await (await conn.execute('SELECT research_learning_recent() AS value')).fetchone())['value']


def prompt_agenda(value,*,minimal=False):
    """Narrow repeated planning prose, retaining original scoped evidence and costs.

    The task manifest retains the complete plan under its original plan_hash.
    This is only a prompt view; it cannot change the plan or an admission gate.
    """
    if not isinstance(value,dict):return value
    result={key:value[key] for key in ('version','plan_hash','round_id','remaining_configurations','capacity_kind',
        'scope','revisit_when','stop_when') if key in value}
    result['projection_narrowed']=True
    result['questions']=[{key:row[key] for key in ('feature','question','state',
        'minimum_counted_configurations') if key in row} for row in value.get('questions',[])]
    result['sample_profile']={key:item for key,item in value.get('sample_profile',{}).items()
        if key not in ('development_dates','auditor_hash','development_data_ready','historical_exception')}
    result['lessons']=[{key:item for key,item in row.items()
        if key not in ('applicability','next_action') and item is not None}
        for row in value.get('lessons',[])]
    result['lesson_scope']='Each original calculation, protocol and dataset only; insufficient support does not reject a mechanism. Retrieve original evidence before advancement.'
    if minimal:
        profile=result['sample_profile']
        if profile.get('recorded_profiles'):
            result['sample_profile']={**profile,'recorded_profiles':[
                {key:row[key] for key in ('run_id','report_sha256','signal_currency','scope') if key in row}
                for row in profile['recorded_profiles']],
                'traits_projection':'Full prior-cohort traits remain in the original plan and invention context; retrieve original runs if needed.'}
        result['questions']=[{key:row[key] for key in ('feature','state','minimum_counted_configurations')
            if key in row} for row in result['questions']]
        result['lessons']=[{key:item for key,item in row.items() if key in ('run_id','calculation_hash',
            'dataset_hash','report_sha256','configuration','disposition','numeric_outcome','insufficient_reasons','observed_diagnostics','edge_evidence')}|{
                'sample':{key:item for key,item in row.get('sample',{}).items()
                    if key in ('detail_state','complete_decisions')}} for row in result['lessons']]
        result['projection_mode']='identities_costs_and_limitations'
    return result


async def related(conn,spec):
    """Target original public lessons, rather than letting unrelated newer jobs hide them.

    Parameter/weight changes within the same reviewed component set are nearby
    tests, not proof of a new mechanism. This never previews a proposed signal.
    """
    from psycopg.types.json import Jsonb
    config=spec.model_dump()
    components=sorted(c['feature'] for c in config.get('components',[]))
    rows=await (await conn.execute('''SELECT d.value FROM research_learning_digest d
        JOIN research_run r ON r.id=d.run_id
        WHERE r.config->>'feature'=%s AND r.config->>'signal_currency'=%s
          AND r.config->'depth_protocol' IS NOT DISTINCT FROM %s::jsonb
          AND (%s<>'rank_blend' OR
            (SELECT jsonb_agg(c->'feature' ORDER BY c->>'feature')
             FROM jsonb_array_elements(r.config->'components') c)=%s::jsonb)
        ORDER BY d.recorded_at DESC,d.run_id LIMIT 3''',
        (spec.feature,config['signal_currency'],Jsonb(config.get('depth_protocol')) if 'depth_protocol' in config else None,
         spec.feature,Jsonb(components)))).fetchall()
    return [row['value'] for row in rows]


def follow_up(lessons,body,request,calculation):
    """Require an auditable new-information argument for a nearby failed test.

    This is a documentation gate, not automated scientific/financial approval.
    Exact evidence reuse and original admission/data/financial gates still own
    compute authority. A scoped insufficient result never bans its mechanism.
    """
    relevant=[]
    for value in lessons:
        # Exact repeats use original reuse/scope gates, including genuinely new
        # admissible observations. Never make a cached answer require a new draft.
        if value.get('calculation_hash')==calculation:
            return {'version':'nearby_follow_up_review_v1','required':False,'blockers':[],
                'exact_calculation_uses_original_reuse_gates':True,'scientific_approval':False,'trials_reserved':0}
        candidate=diagnostics(value)['books'].get('candidate',{})
        # V2 independent opportunity screens are exploratory results, never
        # portfolio books. A completed unsupported screen (including a
        # complete nonpositive after-cost return) is still relevant nearby
        # counterevidence. Require the same original citation/contrast as
        # older insufficient or losing portfolio tests; do not ban a family.
        edge=value.get('edge_diagnostic')
        needs_edge_review=False
        if isinstance(edge,dict):
            net=finite((edge.get('roles') or {}).get('candidate',{}).get('complete_net_return'))
            needs_edge_review=edge.get('screen_supports_portfolio_study') is not True or (net is not None and net<=0)
        if (value.get('disposition') in ('insufficient_evidence','prediction_not_supported')
            or value.get('numeric_outcome')=='rejected' or candidate.get('negative_observed_pnl') is True
            or needs_edge_review):
            relevant.append(value)
    references=set(body['hypothesis'].get('development_run_ids',[]))
    cited=[value for value in relevant if value['run_id'] in references]
    blockers=[]
    if relevant:
        if not cited:blockers.append('nearby_follow_up_requires_original_run_reference')
        if len(request.incremental_prediction.strip())<60:
            blockers.append('nearby_follow_up_requires_new_information_argument')
    return {'version':'nearby_follow_up_review_v1','required':bool(relevant),'blockers':blockers,
        'relevant_originals':[lesson(value) for value in relevant],
        'cited_run_ids':[value['run_id'] for value in cited],
        'new_information_argument':request.incremental_prediction if relevant else None,
        'rule':'Cite relevant original development_run_ids and explain in incremental_prediction what unresolved contrast or limitation the faithful test addresses; parameter changes alone do not establish information gain.',
        'scientific_approval':False,'trials_reserved':0}


def experiment_plan(body,spec,request,counted,lessons):
    card=body['hypothesis'];invention=body['evidence'].get('invention') or {}
    return {'version':'question_experiment_plan_v1','hypothesis_card_id':str(request.hypothesis_card_id),
        'question':card['title'],'prediction':card['prediction'],'falsifier':card['falsifier'],
        'competing_explanation':invention.get('competing_explanation','not_recorded_in_original'),
        'discriminating_test':invention.get('discriminating_test',request.unresolved_question),
        'measurement':spec.feature,'horizon_minutes':spec.horizon_minutes,'counted_configurations':counted,
        'configuration_hash':spec.digest,'analysis':request.analysis,'required_inputs':card['required_inputs'],
        'measurement_limitations':'Physical reserves do not identify LP withdrawals or order flow; matched contrasts are observational.'
            if spec.feature=='depth_deficit_avoidance' else 'Sampled price paths do not identify independent buyers or transaction flow.',
        'qualification_path':'requires_separate_reviewed_protocol' if spec.feature=='depth_deficit_avoidance' else
            'original_stability_and_future_gates_required',
        'related_evidence':[d['run_id'] for d in lessons if d.get('configuration',{}).get('feature')==spec.feature][:3],
        'continue_when':'Original input, scope, sample, comparison and resource gates allow an informative test.',
        'defer_when':'Measurement is unsupported, capacity unavailable or observations insufficient.',
        'stop_when':'Existing calculation already answers this request on the same development scope.',
        'amendments':'Create a new receipt; preserve original draft, tested scope and verdict.'}


async def preflight(conn,health,calculation,counted,policy_hash):
    """Exact reuse precedes capacity checks. Never fit or preview a new signal."""
    from peritus.research.admission import development_window
    if not health.get('data',{}).get('development_begins_at'):return None
    latest=await (await conn.execute('SELECT starts_at,development_end FROM research_round ORDER BY starts_at DESC LIMIT 1')).fetchone()
    try:window=development_window(health,latest)
    except (ValueError,KeyError,TypeError):return None
    from peritus.research.calendar import development_batches
    from peritus.research.job_fence import RETRYABLE
    batches=await development_batches(conn,window,health,policy_hash)
    existing=await (await conn.execute('''SELECT d.value FROM research_learning_digest d
        JOIN research_run r ON r.id=d.run_id
        WHERE r.batch_id=ANY(%s) AND d.value->>'calculation_hash'=%s
        ORDER BY r.finished_at DESC,r.id LIMIT 1''',(batches,calculation))).fetchone()
    if existing:
        return {'state':'evidence_reused','existing_evidence':lesson(existing['value']),
            'reason':'same_calculation_and_development_scope','compute_admitted':False,'trials_reserved':0}
    failed=await (await conn.execute('''SELECT j.id,j.attempt,j.error_code FROM research_run_job j
        JOIN strategy_variant v ON v.id=j.variant_id
        WHERE j.batch_id=ANY(%s) AND j.period='development' AND research_calculation_hash_v1(v.config)=%s
          AND j.state='technical_failure' AND (j.attempt>=2 OR j.error_code<>ALL(%s)) ORDER BY j.created_at DESC LIMIT 1''',
        (batches,calculation,list(RETRYABLE)))).fetchone()
    if failed:return {'state':'blocked_evidence','blockers':['original_technical_attempts_exhausted'],
        'original_job_id':str(failed['id']),'technical_failure_is_not_alpha_rejection':True}
    allowance=(await (await conn.execute('SELECT research_round_status() AS value')).fetchone())['value']
    if not window['advances_round'] and type(allowance.get('remaining')) is int and counted>allowance['remaining']:
        return {'state':'blocked_evidence','blockers':['complete_comparison_set_exceeds_remaining_capacity'],
            'required_configurations':counted,'remaining_configurations':allowance['remaining']}
    return None
