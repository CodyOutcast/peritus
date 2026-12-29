"""Compact trusted projections for isolated research and fresh source review."""
import ast
import hashlib
import json

from peritus.research import registry,graph_spec,run
from peritus.research.files import canonical,checksum
from peritus.research.planning_tables import columnar_rows,nested_columns
from peritus.research.policy import load_policy
from peritus.operations.integrity import auditor_hash


def capabilities(config):
    from peritus.research.search_contract import load
    contract=load(config)
    return {'local_development_tools':True,'external_search':{
        'provider':'unifuncs','model':'s3-pro','dispatch_allowed':contract.dispatch_allowed,
        'max_depth':contract.max_depth if contract.count_limited else None,
        'billing_policy':'operator_request_quota' if contract.count_limited else 'verified_usd_ceiling',
        'reason':None if contract.dispatch_allowed else 'unifuncs_reviewed_charge_contract_missing'},
        'hypothesis_rule':'Use retained evidence or explicitly labelled model conjectures when external search is unavailable. '
            'Defer claims requiring unavailable external facts; never invent citations or retry an unchanged blocked search.'}


def bounded_context(value,maximum=47000):
    """Bound optional background before the unchanged 48KB tool envelope.

    Keep the full plan, invention observations, all costs and operational jobs.
    Note/source prose is permanently retrievable through its typed identity.
    This projection supplies neither a retrieval receipt nor admission.
    """
    from peritus.research.tools import json_value
    def fits(v):return len(canonical(json_value(v)))<=maximum
    if fits(value):return value
    result={**value,'projection_narrowed':True,
        'background_retrieval':'Optional prose omitted; retrieve original typed IDs with read_research_memory/read_notes/read_source.'}
    result['notes']=[{k:v for k,v in row.items() if k!='text'}|{'text_omitted':True}
        for row in value.get('notes',[])]
    if fits(result):return result
    memory=value.get('shared_memory',{})
    fields={
        'ideas':('idea_id','title','dedup_hash'),
        'notes':('note_id','kind','original_tool_result_hash'),
        'development_evidence':('run_id','idea_id','config_hash','source_hash','dataset_hash','report_sha256','outcome'),
        'technical_failures':('run_id','idea_id','config_hash','source_hash','dataset_hash','state','error_type'),
        'sources':('source_id','url','title','sha256')}
    result['shared_memory']={**{k:v for k,v in memory.items() if k not in fields},
        **{name:[{k:v for k,v in row.items() if k in keys} for row in memory.get(name,[])]
            for name,keys in fields.items()},'background_prose_omitted':True}
    if fits(result):return result
    # Operational failures and opportunities remain complete. Older optional
    # comparison indexes are retrievable via their original permanent records.
    backlog=value['backlog']
    result['backlog']={**backlog,'variants':backlog.get('variants',[])[:3],
        'batches':backlog.get('batches',[])[:1],'published_runs':backlog.get('published_runs',[])[:3],
        'projection_narrowed':True}
    if fits(result):return result
    # Older comparison indexes are optional background, not current science or
    # retrieval authority. Retain typed pointers before refusing a growing plan;
    # operational jobs, questions, costs and all creative inputs stay complete.
    fields={'variants':('variant_id','config_hash'), 'batches':('batch_id',),
        'published_runs':('run_id','outcome','source_hash','dataset_hash')}
    result['backlog']={**result['backlog'],**{
        name:[{k:v for k,v in row.items() if k in keys} for row in result['backlog'][name]]
        for name,keys in fields.items()},'background_details_omitted':True}
    if fits(result):return result
    fields={'development_evidence':('run_id','report_sha256'),
        'technical_failures':('run_id','state','error_type')}
    result['shared_memory']={**result['shared_memory'],**{
        name:[{k:v for k,v in row.items() if k in keys} for row in result['shared_memory'].get(name,[])]
        for name,keys in fields.items()}}
    if fits(result):return result
    # The invention brief and agenda intentionally describe the same original
    # sample. Store that full profile once in an oversized receipt; the graph
    # expands this exact reference before using either projection.
    plan=result.get('research_plan')
    brief=result.get('idea_generation',{}).get('brief',{})
    if isinstance(plan,dict) and 'sample_profile' in brief and canonical(plan.get('sample_profile'))==canonical(brief['sample_profile']):
        result['research_plan']={**plan,'sample_profile':{
            'projection_ref':'idea_generation.brief.sample_profile','mode':'full_agenda'}}
    if fits(result):return result
    # Compress before the receipt is sealed. The graph expands these exact
    # paths before admission. The final wire check includes the reply wrapper.
    plan=result.get('research_plan')
    if isinstance(plan,dict):
        result['research_plan']={**plan,**{name:nested_columns(plan[name],sparse=True)
            for name in ('questions','lessons') if name in plan}}
    feasibility=brief.get('experiment_feasibility')
    if feasibility and 'questions' in feasibility:
        result['idea_generation']={**result['idea_generation'],'brief':{**brief,
            'experiment_feasibility':{**feasibility,'questions':columnar_rows(feasibility['questions'])}}}
    if not fits(result):
        result['backlog']={**result['backlog'],**{key:nested_columns(result['backlog'][key],sparse=True)
            for key in ('recent_development_jobs','opportunities','unproposed_hypothesis_cards') if key in result['backlog']}}
    return result


def screen_inventory(rows,limit=1500):
    """Same-scope availability only. Keep full identity in the ledger, never rank returns.

    Group the controls that vary across screens. If the wire budget fills,
    disclose omitted counts for every feature and bind the complete inventory.
    A missing row is never authority to reserve or repeat a calculation.
    """
    from peritus.research.spec import OpportunityPolicy
    from peritus.research.ideation import diverse
    default=OpportunityPolicy().model_dump()
    index={}
    for row in rows:
        index.setdefault(row['calculation_hash'],row)
    ordered=diverse(list(index.values()),len(index),lambda row:row['feature'])
    result={'count':len(index),'sha256':hashlib.sha256(canonical(list(index.values()))).hexdigest(),
        'columns':['lookback_minutes','horizon_minutes','top_n','state','nondefault_controls_if_any'],
        'by_feature':{},'omitted':{}}
    for row in ordered:
        key=row['feature']
        result['omitted'][key]=result['omitted'].get(key,0)+1
    for row in ordered:
        key=row['feature']
        slot=[row[k] for k in result['columns'][:4]]
        controls={}
        if row['components']:controls['components']=row['components']
        if row['opportunity_policy']!=default:controls['opportunity_policy']=row['opportunity_policy']
        if row['warmup_minutes']!=max(30,row['lookback_minutes']+5):
            controls['warmup_minutes']=row['warmup_minutes']
        if controls:slot.append(controls)
        group=result['by_feature'].setdefault(key,[])
        group.append(slot)
        result['omitted'][key]-=1
        if not result['omitted'][key]:del result['omitted'][key]
        if len(canonical(result))>limit:
            group.pop()
            if not group:del result['by_feature'][key]
            result['omitted'][key]=result['omitted'].get(key,0)+1
            break
    return result


async def screen_rows(conn,window,health,policy_hash):
    from peritus.research import learning
    from peritus.research.calendar import development_batches
    from peritus.research.job_fence import RETRYABLE
    matching=await development_batches(conn,window,health,policy_hash)
    # The actual registered calculation includes its warm-up, costs, blend
    # and opportunity rule. No speculative rebuild from a replay template.
    return await (await conn.execute(f"""SELECT research_calculation_hash_v1(v.config) AS calculation_hash,
            v.config->>'feature' AS feature,v.config->'components' AS components,
            v.config->'lookback_minutes' AS lookback_minutes,v.config->'horizon_minutes' AS horizon_minutes,
            v.config->'top_n' AS top_n,v.config->'warmup_minutes' AS warmup_minutes,
            v.config->'opportunity_policy' AS opportunity_policy,
            CASE WHEN j.state<>'completed' THEN j.state
                 WHEN {learning.MEASURED_SCREEN} THEN 'measured' ELSE 'insufficient' END AS state
        FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id
        LEFT JOIN research_learning_digest d ON d.run_id=j.run_id
        WHERE j.period='development' AND j.batch_id=ANY(%s)
          AND v.config->>'cost_model'='independent_native_round_trips_v1'
          AND (j.state IN ('completed','queued','running') OR
            (j.state='technical_failure' AND (j.attempt>=2 OR j.error_code<>ALL(%s))))
        ORDER BY j.created_at DESC,j.id""",(matching,list(RETRYABLE)))).fetchall()


async def research_context(conn,settings):
    project=settings.config_file.parent.parent
    health=(await (await conn.execute('SELECT research_graph_health() AS value')).fetchone())['value']
    source_hash=graph_spec.identity(project);health['expected_auditor_hash']=auditor_hash(project)
    idea=registry.load_idea(settings.config_file.parent);identity=await registry.register_idea(conn,idea)
    variants=await (await conn.execute('''SELECT v.id AS variant_id,v.config_hash,
        v.config->>'kind' AS kind,v.config->>'feature' AS feature,v.config->>'lookback_minutes' AS lookback_minutes,
        v.config->>'horizon_minutes' AS horizon_minutes,v.config->>'top_n' AS top_n,v.config->'components' AS components
        FROM strategy_variant v WHERE v.idea_id=%s AND NOT v.legacy ORDER BY v.created_at DESC,v.id LIMIT 10''',(identity,))).fetchall()
    batches=await (await conn.execute('''SELECT b.id AS batch_id,b.starts_at,b.development_end,b.calendar_version,
        (SELECT count(*) FROM strategy_trial t WHERE t.batch_id=b.id) AS trials,
        validation.id AS validation_id,validation.begins_at AS validation_begins_at,validation.ends_at AS validation_ends_at,
        finalist.id AS finalist_id,finalist.begins_at AS shadow_begins_at,finalist.ends_at AS shadow_ends_at
        FROM research_batch b LEFT JOIN validation_commitment validation ON validation.batch_id=b.id
        LEFT JOIN finalist_commitment finalist ON finalist.batch_id=b.id WHERE b.idea_id=%s
        ORDER BY b.created_at DESC,b.id DESC LIMIT 2''',(identity,))).fetchall()
    evidence=await (await conn.execute('''SELECT r.id AS run_id,r.variant_id,r.batch_id,r.kind,r.outcome,r.source_hash,r.dataset_hash
        FROM research_run r JOIN strategy_variant v ON v.id=r.variant_id WHERE v.idea_id=%s AND r.state='completed'
        AND NOT v.legacy AND r.kind IN ('portfolio_replay','replay_study')
        AND v.config->>'cost_model'='native_sol_rank_budget_v2' AND v.config->>'account_currency'='SOL'
        ORDER BY r.finished_at DESC,r.id LIMIT 10''',(identity,))).fetchall()
    jobs=await (await conn.execute('''SELECT j.id AS job_id,j.state,j.attempt,j.error_code,j.run_id,
        j.begins_at,j.ends_at,v.config->>'feature' AS feature,v.config->>'lookback_minutes' AS lookback_minutes,
        v.config->>'horizon_minutes' AS horizon_minutes,v.config->>'top_n' AS top_n,
        v.config->'components' AS components,research_calculation_hash_v1(v.config) AS calculation_hash
        FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id
        WHERE v.idea_id=%s AND j.period='development' ORDER BY j.created_at DESC,j.id LIMIT 10''',(identity,))).fetchall()
    notes=await (await conn.execute('''SELECT id AS note_id,kind,left(text,800) AS text FROM research_note
        WHERE idea_id=%s AND kind<>'source_review' ORDER BY created_at DESC,id LIMIT 4''',(identity,))).fetchall()
    reviewed=[]
    rows=await (await conn.execute('''SELECT id,text FROM research_note WHERE idea_id=%s AND kind='source_review'
        ORDER BY created_at DESC,id LIMIT 20''',(identity,))).fetchall()
    for row in rows:
        try:value=json.loads(row['text'])
        except (ValueError,TypeError):continue
        if (isinstance(value,dict) and value.get('version')=='graph_source_review_v1'
            and isinstance(value.get('source_hash'),str) and len(value['source_hash'])==64
            and value.get('scope')=='untrusted_model_review'):
            reviewed.append({'source_hash':value['source_hash'],'note_id':row['id']})
    from peritus.research.tools import json_value
    from peritus.research.memory import retrieve
    shared=await retrieve(conn,'price demand liquidity market',5)
    # Optional background is not a retrieval receipt. Keep original typed note
    # identities/result hashes; fetch full immutable text through memory tools.
    shared={**shared,'notes':[{k:v for k,v in row.items() if k!='text'} for row in shared.get('notes',[])],
        'note_bodies_omitted':True,'note_retrieval':'read_research_memory then read_notes/read_hypothesis_card'}
    from peritus.research.ideation import agenda
    generation=await agenda(conn,identity)
    primitive_review=json.loads((settings.config_file.parent/'research/feature_review.json').read_text())
    from peritus.research import learning
    round_allowance=(await (await conn.execute('SELECT research_round_status() AS value')).fetchone())['value']
    from peritus.research.admission import pending,progress,development_window
    hypothesis_cards=await (await conn.execute('''SELECT n.id AS note_id,n.created_at,c.result_hash AS original_tool_result_hash
        FROM research_note n JOIN research_tool_call c ON c.id=n.tool_call_id
        WHERE n.kind='hypothesis_card' AND research_hypothesis_pending(n.id)
        ORDER BY n.created_at DESC,n.id LIMIT 8''')).fetchall()
    opportunities=[]
    for row in (await pending(conn,source_hash))[:8]:
        value=row['result']['data']
        opportunities.append({name:value[name] for name in ('proposal_id','purpose','state','hypothesis_card_id','config_hash')}|
            {name:value['configuration'][name] for name in ('feature','lookback_minutes','horizon_minutes')})
    next_data=None
    window=None
    if not graph_spec.ready(health,source_hash):
        latest=await (await conn.execute('SELECT starts_at,development_end FROM research_round ORDER BY starts_at DESC LIMIT 1')).fetchone()
        try:window=development_window(health,latest)
        except (ValueError,KeyError,TypeError):window=None
        if window and window['advances_round']:
            clear=(await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',
                (window['begins_at'],window['ends_at']))).fetchone())['clear']
            if clear:
                data=health['data'];exception=data.get('history_exception')
                next_data=json_value(window|{'accepted_dates':data.get('accepted_dates',[]) if exception else data['development_dates'],
                    'development_dates':data['development_dates'],'history_exception':exception,
                    'auditor_hash':data['auditor_hash']})
    # A genuinely new eligible window can plan its next bounded round. Keep the
    # existing ledger visible; projection grants no reservation or reset.
    planning_allowance=round_allowance
    if next_data is not None and round_allowance.get('round_id') is not None and not round_allowance.get('program_id'):
        maximum=min(10,load_policy(settings.config_file.parent).maximum_trials)
        planning_allowance={'round_id':None,'maximum_trials':maximum,'used':0,'remaining':maximum,
            'scope':'eligible_next_development_unreserved','prior_round_id':round_allowance['round_id'],
            'begins_at':next_data['begins_at'],'ends_at':next_data['ends_at'],
            'reservation_required':True,'trading_authorized':False}
    coverage=await learning.counted_coverage(conn,health.get('data',{}).get('program_id'))
    research_plan=learning.agenda(health,planning_allowance,await learning.recent(conn),primitive_review['primitives'],coverage)
    generation['brief']['sample_profile']=research_plan['sample_profile']
    generation['brief']['experiment_feasibility']={
        'plan_hash':research_plan['plan_hash'],'round_id':research_plan['round_id'],
        'remaining_configurations':research_plan['remaining_configurations'],
        'capacity_kind':research_plan.get('capacity_kind','counted_round'),
        'questions':[{key:row[key] for key in ('feature','question','state','minimum_counted_configurations')}
            for row in research_plan['questions']],
        'scope':'Reviewed availability and cost; questions ordered by counted mechanism coverage, not performance or admission authority.'}
    if window:
        rows=await screen_rows(conn,window,health,load_policy(settings.config_file.parent).digest)
        if rows:
            generation['brief']['experiment_feasibility']['unavailable_screen_slots']=screen_inventory(rows)
    generation['brief']['constraints'].append('Planning capacity (requires trusted admission): '+str(planning_allowance.get('remaining'))+
        '; mandatory comparison books must fit together. Unsupported or unaffordable drafts may be retained but not computed.')
    if planning_allowance.get('program_id'):
        generation['brief']['constraints'].append('Continuous exploration uses existing spend, compute and bounded queue controls. The ten-configuration planning limit is per complete experiment, not a global stopping counter. All previous attempts remain counted. Optimize only on the sealed fourteen development days; never read, tune against or replace the seven protected validation days. One unchanged winner may consume that test and proceed to three future live quote-shadow days.')
    # Terminal tasks' own untested cards stay in memory, not the paid-work
    # frontier. External cards and substantive evidence still advance it.
    backlog=json_value({'source_hash':source_hash,'policy_hash':load_policy(settings.config_file.parent).digest,
        'idea_id':identity,'variants':variants,'batches':batches,'published_runs':evidence,'recent_development_jobs':jobs,'opportunities':opportunities,
        'admissible_next_development':next_data,'unproposed_hypothesis_cards':hypothesis_cards})
    value={'source_hash':source_hash,'planning_contract_hash':graph_spec.planning_identity(project),'idea_id':identity,'program':{
            'role':'initial_baseline_reference_and_legacy_registry_anchor',
            'anchor_idea_id':str(identity),'reviewed_primitives':primitive_review['primitives'],
            'hypothesis_family_is_not_fixed_by_this_anchor':True},'health':health,
        'backlog':backlog,'backlog_hash':hashlib.sha256(canonical(backlog)).hexdigest(),
        'revision':(await (await conn.execute('SELECT research_graph_revision() AS revision')).fetchone())['revision'],
        'notes':notes,'source_reviews':reviewed,'shared_memory':json_value(shared),
        'idea_generation':json_value(generation),
        'research_plan':research_plan,
        'search_quota':(await (await conn.execute('SELECT research_search_quota() AS value')).fetchone())['value'],
        'round_allowance':round_allowance,'planning_round_allowance':planning_allowance,
        'queue_order':await progress(conn),'capabilities':capabilities(settings.config_file.parent),
        'scope':'scoped_untrusted_research_context'}
    if planning_allowance.get('program_id') and planning_allowance.get('remaining'):
        from peritus.research.ideation import retained_review
        review=await retained_review(conn,identity,source_hash,value['revision'],value['planning_contract_hash'])
        if review:
            value['retained_review']=review
            generation=value['idea_generation']
            generation['unformalized_drafts']=[]
            generation['brief']['source_observations']=[]
            generation['brief']['recent_questions']=[]
    return bounded_context(value)


async def review_packet(conn,settings,run_id):
    from peritus.research.tools import report,book_view,ToolError,json_value
    from peritus.operations.evaluation_cache import verify_copy
    from peritus.research.jobs import directory
    row,value,report_hash=await report(conn,settings,run_id)
    source=await (await conn.execute("SELECT * FROM research_artifact WHERE run_id=%s AND name='source.tar.gz'",(run_id,))).fetchone()
    if not source or source['sha256']!=row['source_hash']:raise ToolError('Review needs its original source artifact')
    original=verify_copy(settings.data_dir,source['relative_path'],source,('research/runs',))
    scratch=directory(settings,'evaluation/source-review')
    async with run.pinned_kernel(settings.config_file.parent.parent,original,row['source_hash'],scratch) as frozen:
        declarations={}
        functions=[('src/peritus/engine/screen.py',('residuals','form_decision')),
            ('src/peritus/engine/allocation.py',('allocate',))]
        if row['config'].get('feature')=='depth_deficit_avoidance':
            functions[0]=('src/peritus/engine/screen.py',('form_decision',))
            functions.append(('src/peritus/engine/depth.py',('form',)))
        for relative,names in functions:
            text=(frozen/relative).read_text();tree=ast.parse(text);lines=text.splitlines(keepends=True);parts=[]
            for name in names:
                function=next((n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name),None)
                if function is None:raise ToolError('Reviewed declaration missing')
                parts.append(''.join(lines[function.lineno-1:function.end_lineno]))
            declarations[relative]={'file_sha256':checksum(frozen/relative),'declarations':parts}
        if len(canonical(declarations))>16000:raise ToolError('Review source exceeds approved packet allowance')
    summary=value['summary']
    if row['kind']=='replay_study':
        cases=summary['cases'];metrics=cases['baseline']['books']['candidate']['summary']
        def stress_view(case):
            original=case['books']['candidate'];value=book_view(original['summary'])
            stats=value.get('trade_statistics',{})
            return {key:value.get(key) for key in ('counts','modeled_net_pnl_account','maximum_drawdown_bps','costs_account')}|{
                'trade_statistics':{key:stats.get(key) for key in ('n','mints','sqn','utc_trade_days','positive_trade_day_fraction')},
                'treatment_exercised':original['treatment_exercised']}
        evidence={'candidate':book_view(metrics),'numeric_gate':summary.get('numeric_gate'),
            'stress_candidates':{name:stress_view(case) for name,case in cases.items()},
            'insufficient_reasons':summary.get('insufficient_reasons',[])}
        if row['config'].get('feature')=='depth_deficit_avoidance':
            evidence['depth_comparison']={'matched_deficit':book_view(cases['baseline']['books']['matched_depth_deficit']['summary']),
                'budget_matched_contrast':summary['baseline_comparisons']['matched_depth_deficit'],
                'gross_matched_diagnostic':summary['full_cohort_factor_diagnostic']['summary'].get('depth_matching'),
                'scope':summary['protocol']['depth_matching']['inference_scope']}
    else:evidence={'candidate':book_view(summary),'numeric_gate':summary.get('numeric_gate')}
    packet=json_value({'run_id':run_id,'variant_id':row['variant_id'],'config_hash':row['config_hash'],'source_hash':row['source_hash'],
        'report_sha256':report_hash,'dataset_hash':row['dataset_hash'],'configuration':row['config'],
        'source':declarations,'deterministic_evidence':evidence,'outcome':row['outcome'],
        'scope':'untrusted_fresh_source_review','financial_acceptance':False})
    if len(canonical(packet))>30000:raise ToolError('Review packet exceeds scoped context allowance')
    return packet
