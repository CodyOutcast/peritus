"""Grounded untested opportunities in the existing permanent tool ledger.

These proposals reserve no trial and create no compute job. A serial trusted
admission step must freeze the actual data scope and reserve the shared budget.
"""
from datetime import datetime,timedelta,time,timezone
from decimal import Decimal,InvalidOperation
import hashlib
import uuid
from psycopg.types.json import Jsonb

from peritus.research.files import canonical
from peritus.research import graph_spec,registry
from peritus.research.policy import load_policy

MAX_PENDING=16
PENDING=('proposed_untested','waiting_data')
SIGNAL_FIELDS=('feature','signal_currency','lookback_minutes','warmup_minutes',
    'minimum_age_minutes','minimum_names','observation_max_age_seconds')
INPUT_ALIASES={'causal prices':'causal_prices','causal price path':'causal_prices','minute prices':'causal_prices',
    'minute price path':'causal_prices','point in time prices':'causal_prices','price history':'causal_prices',
    'graduation age':'graduation_age','age':'graduation_age','physical quote depth':'physical_quote_depth',
    'physical depth':'physical_quote_depth','age depth controls':'age_depth_controls',
    'observed vendor activity':'observed_vendor_activity'}


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def signal_definition(configuration):
    # Outcome horizons, costs and portfolio top-N do not change the causal
    # full-cohort score. Eligibility/history inputs can change residual scores.
    fields=SIGNAL_FIELDS+(('depth_protocol',) if configuration.get('depth_protocol') is not None else ())+(
        ('components',) if configuration.get('components') is not None else ())+( 
        ('opportunity_policy',) if configuration.get('opportunity_policy') is not None else ())
    return {name:configuration.get(name) for name in fields}


def input_review(card):
    bindings=[INPUT_ALIASES.get(registry.normalized(row['name'])) for row in card['required_inputs']]
    return {'bindings':bindings,'unbound_inputs':[row['name'] for row,binding in zip(card['required_inputs'],bindings) if binding is None],
        'canonical_names':['causal_prices','graduation_age','physical_quote_depth','age_depth_controls','observed_vendor_activity'],
        'scope':'name_binding_only_not_data_acceptance','data_availability_accepted':False}


def blend_inputs(spec):
    required=set()
    for component in spec.components or ():
        if component.feature=='physical_depth_growth':required.add('physical_quote_depth')
        else:required.add('causal_prices')
        if component.feature=='residual_momentum':required.add('age_depth_controls')
    return required


def number(value):
    if type(value) not in (str,int,float):raise ValueError('Original development amount unavailable')
    try:result=Decimal(str(value))
    except InvalidOperation:raise ValueError('Original development amount invalid') from None
    if not result.is_finite():raise ValueError('Original development amount nonfinite')
    return result


def repeatability(value,scope,policy):
    """Queue worthiness only; preserve all independent financial/SQN gates."""
    summary=value['summary']
    if value['kind']=='replay_study':summary=summary['cases']['baseline']['books']['candidate']['summary']
    if scope.get('original_coverage_complete') is not True:
        raise ValueError('Improvement requires complete original development input coverage')
    if summary.get('account_currency')!='SOL':raise ValueError('Improvement requires original after-cost SOL evidence')
    pnl=number(summary.get('modeled_net_pnl_account'))
    costs=summary.get('costs_account',{})
    if not isinstance(costs,dict) or not costs:raise ValueError('Original development cost accounting unavailable')
    amounts=[number(amount) for amount in costs.values()]
    if any(amount<0 for amount in amounts) or sum(amounts)<=0:
        raise ValueError('Improvement requires observed modeled costs, not a gross endpoint claim')
    count=summary.get('counts',{}).get('round_trips',0)
    if type(count) is not int or count<policy.minimum_round_trips or pnl<=0:
        raise ValueError('Repeatable positive after-cost development evidence missing')
    positive=set();seen=set();changes=Decimal(0)
    for row in summary.get('daily',[]):
        begin=datetime.combine(datetime.fromisoformat(row['utc_date']).date(),time(),tzinfo=timezone.utc)
        if begin.date() in seen:raise ValueError('Original development daily accounting duplicates a UTC day')
        seen.add(begin.date());change=number(row['change_account']);changes+=change
        if not scope['begins']<=begin<begin+timedelta(days=1)<=scope['ends']:
            continue
        if change>0:positive.add(begin.date())
    if changes!=pnl:raise ValueError('Original development daily after-cost changes do not reconcile to total P&L')
    if len(positive)<policy.minimum_trade_days:
        raise ValueError('Repeatable complete positive UTC development days missing')
    return {'run_id':scope['original']['run_id'],'report_sha256':scope['original']['report_sha256'],
        'source_hash':scope['original']['source_hash'],'dataset_hash':scope['original']['dataset_hash'],
        'positive_complete_utc_days':len(positive),'round_trips':count,'modeled_net_sol_pnl':str(pnl),
        'scope':'unqualified_development_queue_evidence','financial_qualification':False}


async def propose(conn,settings,call_id,request,graph_task_id):
    from peritus.research import memory,similarity,tools
    from peritus.research.run import check_resources
    check_resources(settings)
    note,body,retrieval=await memory.card_receipt(conn,request.memory_call_id,request.hypothesis_card_id,graph_task_id)
    card=body['hypothesis'];spec=tools.configuration(settings,request);policy=load_policy(settings.config_file.parent)
    if card['horizon_minutes']!=spec.horizon_minutes:raise ValueError('Experiment horizon must match the original frozen prediction')
    source=graph_spec.identity(settings.config_file.parent.parent)
    lineage=(await (await conn.execute('SELECT research_reviewed_signal_lineage(%s) AS value',(spec.feature,))).fetchone())['value']
    if lineage is None:raise ValueError('Reviewed primitive required; model names do not create a lineage')
    calculation=(await (await conn.execute('SELECT research_calculation_hash_v1(%s) AS value',
        (Jsonb(spec.model_dump()),))).fetchone())['value']
    health=(await (await conn.execute('SELECT research_graph_health() AS value')).fetchone())['value']
    bindings=input_review(card)['bindings']
    blockers=[];proofs=[];comparison=None
    if any(value is None for value in bindings):blockers.append('required_inputs_not_bound_to_reviewed_capture')
    if spec.feature=='rank_blend' and not blend_inputs(spec).issubset(bindings):
        blockers.append('rank_blend_component_inputs_not_declared')
    if spec.feature.startswith('observed_activity_') and 'observed_vendor_activity' not in bindings:
        blockers.append('observed_vendor_activity_input_not_declared')
    from peritus.engine.study import reference_specs
    from peritus.research.spec import StudySpec
    from peritus.research import learning
    slots=len(reference_specs(spec)) if isinstance(spec,StudySpec) else 1
    lessons=await learning.recent(conn)
    plan=learning.experiment_plan(body,spec,request,slots,lessons)
    from peritus.research import screening
    try:
        edge_proof=await screening.evidence(conn,settings,request,spec,health,graph_task_id)
        if edge_proof:
            plan['original_edge_screen']=edge_proof
            if edge_proof['run_id'] not in card['development_run_ids']:
                blockers.append('edge_screen_original_run_not_cited_in_card')
    except ValueError as exc:
        blockers.append('edge_screen_gate:'+str(exc)[:200])
    if graph_task_id:
        task=await (await conn.execute('SELECT manifest FROM research_graph_task WHERE id=%s',(str(graph_task_id),))).fetchone()
        if task:plan['agenda_hash']=task['manifest'].get('context',{}).get('research_plan',{}).get('plan_hash')
    preflight=await learning.preflight(conn,health,calculation,slots,policy.digest) if not blockers else None
    if preflight:
        return {'version':'research_experiment_disposition_v1','proposal_id':str(call_id),
            'purpose':request.purpose,
            'hypothesis_card_id':str(note['id']),'research_plan':plan,'calculation_hash':calculation,
            'configuration':spec.model_dump(),'config_hash':spec.digest,'engineering_hash':source,
            'experiment_admission':False,'qualification_eligible':False,**preflight}
    follow_up=learning.follow_up(await learning.related(conn,spec),body,request,calculation)
    plan['follow_up_review']=follow_up
    blockers.extend(follow_up['blockers'])
    if request.purpose=='improvement':
        if not card['development_run_ids']:blockers.append('repeatable_after_cost_development_missing')
        else:
            for identity in card['development_run_ids']:
                try:
                    scope=await similarity.published(conn,settings,uuid.UUID(identity))
                    _,value,_=await tools.report(conn,settings,uuid.UUID(identity))
                    if value['kind']=='factor_screen':raise ValueError('Gross screen cannot justify an improvement')
                    proofs.append(repeatability(value,scope,policy))
                except (ValueError,KeyError,TypeError):blockers.append('repeatable_after_cost_development_missing')
    if request.comparison_call_id is not None:
        row=await (await conn.execute("SELECT * FROM research_tool_call WHERE id=%s AND action='read_signal_similarity'",
            (request.comparison_call_id,))).fetchone()
        if (row is None or row['graph_task_id']!=(str(graph_task_id) if graph_task_id else None)
            or digest(row['result'])!=row['result_hash']):raise ValueError('Original same-task signal comparison required')
        comparison=row['result']['data']
        matches=False
        for original in comparison.get('originals',[]):
            known=await (await conn.execute('SELECT config FROM research_run WHERE id=%s',
                (uuid.UUID(original['run_id']),))).fetchone()
            matches=matches or bool(known and signal_definition(known['config'])==signal_definition(spec.model_dump()))
        if not matches:raise ValueError('Signal comparison must include the original signal definition of the requested calculation')
        if comparison.get('incremental_prediction_required') and len(request.incremental_prediction.strip())<30:
            blockers.append('explicit_incremental_prediction_required')
    closest=[]
    for identity in card['closest_ideas']:
        idea=await (await conn.execute('SELECT id,mechanism,mechanism_key FROM alpha_idea WHERE id=%s',(uuid.UUID(identity),))).fetchone()
        if idea is None:raise ValueError('Original related mechanism unavailable')
        candidate={word for word in registry.normalized(card['mechanism']).split() if len(word)>=4}
        related={word for word in registry.normalized(idea['mechanism']).split() if len(word)>=4}
        existing=await (await conn.execute('''SELECT DISTINCT research_reviewed_signal_lineage(v.config->>'feature') AS lineage
            FROM strategy_variant v JOIN strategy_trial t ON t.variant_id=v.id WHERE v.idea_id=%s''',(idea['id'],))).fetchall()
        known_lineages=sorted({row['lineage'] for row in existing if row['lineage'] is not None})
        closest.append({'idea_id':str(idea['id']),'mechanism_key':idea['mechanism_key'],
            'original_mechanism_hash':digest(idea['mechanism']),
            'descriptive_word_overlap':len(candidate&related)/max(1,len(candidate|related)),
            'reviewed_existing_lineages':known_lineages,'lineage_relationship':'shared' if lineage in known_lineages else 'uncertain',
            'semantic_novelty_accepted':False})
    hint=health.get('data',{}).get('development_dates',[])
    key=digest({'calculation_hash':calculation,'engineering_hash':source,'development_hint':hint})
    state='blocked_evidence' if blockers else 'proposed_untested' if health.get('data',{}).get('development_data_ready') is True else 'waiting_data'
    fingerprint=digest({'evidence':body['evidence'],'blockers':sorted(set(blockers)),
        'incremental_prediction':request.incremental_prediction,'follow_up_review':follow_up,'purpose':request.purpose})
    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
    previous=await (await conn.execute("""SELECT id,result FROM research_tool_call WHERE action='propose_experiment'
        AND result->'data'->>'opportunity_key'=%s AND result->'data'->>'proposal_id'=id::text
        AND ((result->'data'->>'state'=ANY(%s) AND NOT EXISTS(SELECT FROM research_tool_call a
          WHERE a.action='admit_experiment' AND a.request->>'proposal_id'=research_tool_call.id::text))
          OR result->'data'->>'eligibility_fingerprint'=%s
          OR EXISTS(SELECT FROM research_tool_call a WHERE a.action='admit_experiment'
            AND a.request->>'proposal_id'=research_tool_call.id::text AND a.result->'data'->>'state' IN ('queued','reused_job')))
        ORDER BY CASE WHEN result->'data'->>'state'=ANY(%s) THEN 0 ELSE 1 END,created_at,id LIMIT 1""",
        (key,list(PENDING),fingerprint,list(PENDING)))).fetchone()
    if previous:return previous['result']['data']|{'deduplicated':True}
    pending=(await (await conn.execute("""SELECT count(*) AS n FROM research_tool_call WHERE action='propose_experiment'
        AND result->'data'->>'proposal_id'=id::text AND result->'data'->>'engineering_hash'=%s
        AND result->'data'->>'state'=ANY(%s) AND NOT EXISTS(SELECT FROM research_tool_call a
          WHERE a.action='admit_experiment' AND a.request->>'proposal_id'=research_tool_call.id::text)""",(source,list(PENDING)))).fetchone())['n']
    if state in PENDING and pending>=MAX_PENDING:raise ValueError('Bounded experiment opportunity queue is full')
    return {'version':'research_experiment_proposal_v1','proposal_id':str(call_id),'opportunity_key':key,
        'research_plan':plan,
        'eligibility_fingerprint':fingerprint,'state':state,'blockers':sorted(set(blockers)),'deduplicated':False,
        'purpose':request.purpose,'hypothesis_card_id':str(note['id']),'hypothesis_card_hash':hashlib.sha256(note['text'].encode()).hexdigest(),
        'memory_call_id':str(request.memory_call_id),'memory_result_hash':retrieval['result_hash'],
        'engineering_hash':source,'policy_hash':policy.digest,'configuration':spec.model_dump(),'config_hash':spec.digest,
        'calculation_hash':calculation,'family_key':lineage,'mechanism_comparison':closest,
        'signal_definition':signal_definition(spec.model_dump()),
        'mechanism':card['mechanism'],'prediction':card['prediction'],'falsifier':card['falsifier'],
        'required_capture_inputs':['causal_prices','graduation_age','physical_quote_depth'],
        'causal_data_contract':{'version':'reviewed_minute_capture_v1','sampling_seconds':60,
            'availability':'original_observations_available_before_each_decision','free_text_is_not_data_authority':True},
        'parameter_protocol':'reviewed_coarse_windows_v1',
        'declared_input_bindings':bindings,'unresolved_question':request.unresolved_question,
        'incremental_prediction':request.incremental_prediction,'original_improvement_evidence':proofs,
        'comparison_call_id':str(request.comparison_call_id) if request.comparison_call_id else None,
        'signal_admission_review_complete':False,
        'counted_configuration_upper_bound':slots,'maximum_pending_opportunities':MAX_PENDING,
        'scope_selection':'current_approved_development_at_serial_admission','development_hint':hint,
        'actual_data_scope_frozen':False,'source_identity_frozen':True,'compute_admitted':False,
        'trials_reserved':0,'fresh_family_allowance':False,'empirical_claims_accepted':False,'qualification_eligible':False}
