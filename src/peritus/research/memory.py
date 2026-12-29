"""Bounded shared evidence retrieval and untrusted hypothesis cards.

Existing permanent notes/sources/reports own memory; no second registry, budget
or experiment is created by proposing an explanation. All empirical references
are original published development evidence, never private future periods.
"""
import hashlib
import json
import uuid

from psycopg.types.json import Jsonb

from peritus.research.files import canonical
from peritus.research import registry

NAMESPACE=uuid.UUID('92d9fa34-8d55-4759-9795-394c723c0077')
SCOPE='untrusted_hypothesis_card'


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


async def frozen_draft(conn,task,context):
    # Only the deterministic current-task draft/memory operation reaches this
    # lookup. No parsing of free text or model-provided retrieval instructions.
    manifest=uuid.uuid5(task,'draft/manifest')
    slots=[uuid.uuid5(task,'draft/'+str(i)) for i in range(3)]
    rows=await (await conn.execute("""SELECT id,tool_call_id,text FROM research_note
        WHERE kind='finding' AND tool_call_id=ANY(%s)""",([manifest,*slots],))).fetchall()
    notes={row['tool_call_id']:row for row in rows}
    if manifest not in notes:
        review=context.get('retained_review')
        if not review:return None
        from peritus.research.ideation import original_draft
        _,body,draft,_=await original_draft(conn,review['note_id'],context['idea_id'])
        if digest(body)!=review['body_hash']:raise ValueError('Retained draft identity changed')
        return draft.model_dump()
    batch=json.loads(notes[manifest]['text'])
    index=batch['selected_index']
    if type(index) is not int or not 0<=index<len(slots):return None
    chosen=notes.get(slots[index])
    if not chosen or str(chosen['id'])!=batch['draft_note_ids'][index]:return None
    return json.loads(chosen['text'])['draft']


async def retrieve(conn,query,limit,*,note_id=None,draft_baseline=None,draft_task=None):
    # A planner can recover the exact original named by a scoped lesson even
    # after newer unrelated results have filled the bounded recent menu.
    try:target_run=uuid.UUID(query.strip())
    except ValueError:target_run=None
    query=registry.normalized(query)
    if not query:raise ValueError('Research memory requires a named question')
    # Text remains literal data. Bound both query terms and each result set;
    # no vector index, model-generated SQL or private financial join is needed.
    patterns=['%'+term+'%' for term in query.split()[:8]]
    from peritus.research.ideation import diverse,source_group
    candidates=min(40,limit*4)
    ideas=await (await conn.execute('''SELECT id AS idea_id,title,feature_family,universe,mechanism_key,
      left(mechanism,600) AS mechanism,left(falsifier,400) AS falsifier,created_at
      FROM alpha_idea WHERE title ILIKE ANY(%s) OR mechanism ILIKE ANY(%s)
        OR feature_family ILIKE ANY(%s) OR falsifier ILIKE ANY(%s)
        OR EXISTS(SELECT FROM strategy_variant v JOIN research_run r ON r.variant_id=v.id
          WHERE v.idea_id=alpha_idea.id AND r.id=%s AND r.state='completed'
            AND r.kind IN ('factor_screen','portfolio_replay','replay_study'))
      ORDER BY created_at DESC,id LIMIT %s''',(patterns,patterns,patterns,patterns,target_run,candidates))).fetchall()
    ideas=diverse(ideas,limit,lambda row:row['feature_family'])
    ids=[r['idea_id'] for r in ideas]
    notes=await (await conn.execute('''SELECT n.id AS note_id,n.idea_id,n.variant_id,n.run_id,n.kind,
      left(n.text,1000) AS text,length(n.text)>1000 AS truncated,n.created_at,n.tool_call_id,
      c.result_hash AS original_tool_result_hash FROM research_note n JOIN research_tool_call c ON c.id=n.tool_call_id
      WHERE ((%s::uuid IS NULL AND (n.idea_id=ANY(%s) OR n.text ILIKE ANY(%s)))
        OR (n.id=%s AND n.kind='hypothesis_card')) AND (n.run_id IS NULL OR EXISTS(
        SELECT FROM research_run r WHERE r.id=n.run_id AND r.state='completed'
          AND r.kind IN ('factor_screen','portfolio_replay','replay_study')))
      ORDER BY row_number() OVER (PARTITION BY n.idea_id,n.kind ORDER BY n.created_at DESC,n.id),n.created_at DESC,n.id LIMIT %s''',
      (note_id,ids,patterns,note_id,candidates))).fetchall()
    notes=diverse(notes,limit,lambda row:(row['idea_id'],row['kind']))
    # Only original public development reports. A result reference is not a
    # claim of net success, repeatability or qualification; retain its outcome.
    runs=await (await conn.execute('''SELECT r.id AS run_id,r.variant_id,v.idea_id,r.batch_id,r.kind,r.state,r.outcome,
      r.config_hash,r.source_hash,r.dataset_hash,r.finished_at,a.sha256 AS report_sha256
      FROM research_run r JOIN strategy_variant v ON v.id=r.variant_id
      JOIN alpha_idea i ON i.id=v.idea_id JOIN research_artifact a ON a.run_id=r.id AND a.name='report.json'
      WHERE r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
        AND (%s::uuid IS NULL OR r.id=%s)
        AND (v.idea_id=ANY(%s) OR i.mechanism ILIKE ANY(%s) OR i.title ILIKE ANY(%s))
      ORDER BY row_number() OVER (PARTITION BY v.idea_id ORDER BY r.finished_at DESC,r.id),r.finished_at DESC,r.id LIMIT %s''',(target_run,target_run,ids,patterns,patterns,candidates))).fetchall()
    runs=diverse(runs,limit,lambda row:row['idea_id'])
    draft=None
    focused={}
    if draft_task:
        task=await (await conn.execute("SELECT manifest->'context' AS context FROM research_graph_task WHERE id=%s",
            (str(draft_task),))).fetchone()
        context=task['context'] if task else {}
        draft=await frozen_draft(conn,draft_task,context)
    measurement=(draft or {}).get('measurement')
    if measurement:
        components=sorted(measurement) if isinstance(measurement,list) else []
        feature='rank_blend' if components else measurement
        # A large program can outgrow the invention menu. Re-query the exact
        # sealed scope for the frozen question before paying for grounding.
        brief=context.get('idea_generation',{}).get('brief',{})
        slots=brief.get('experiment_feasibility',{}).get('unavailable_screen_slots',{})
        health=context.get('health',{})
        if slots.get('omitted',{}).get(feature) and health.get('data',{}).get('program_id'):
            from peritus.research.admission import development_window
            from peritus.research.context import screen_rows,screen_inventory
            rows=await screen_rows(conn,development_window(health,None),health,context['backlog']['policy_hash'])
            focused['focused_screens']=screen_inventory([row for row in rows
                if row['feature']==feature and row['horizon_minutes']==draft['horizon_minutes']
                and (not components or sorted(c['feature'] for c in row['components'])==components)],limit=1000)
        # Only the post-invention broker read uses this path. Keep exact
        # report identities and let the author decide which originals to cite.
        related=await (await conn.execute("""SELECT r.id AS run_id,r.variant_id,v.idea_id,r.batch_id,
            r.kind,r.state,r.outcome,r.config_hash,r.source_hash,r.dataset_hash,r.finished_at,
            a.sha256 AS report_sha256,%s::jsonb AS matching_measurement
            FROM research_run r JOIN strategy_variant v ON v.id=r.variant_id
            JOIN research_artifact a ON a.run_id=r.id AND a.name='report.json'
            JOIN research_learning_digest d ON d.run_id=r.id
            WHERE r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
              AND r.config->>'feature'=%s AND r.config->>'signal_currency'='SOL'
              AND (%s<>'rank_blend' OR
                (SELECT jsonb_agg(c->'feature' ORDER BY c->>'feature')
                 FROM jsonb_array_elements(r.config->'components') c)=%s::jsonb)
            ORDER BY d.recorded_at DESC,d.run_id LIMIT 3""",
            (Jsonb(measurement),feature,feature,Jsonb(components)))).fetchall()
        pinned={row['run_id'] for row in related}
        runs=(related+[row for row in runs if row['run_id'] not in pinned])[:limit]
    failures=await (await conn.execute('''SELECT r.id AS run_id,v.idea_id,r.variant_id,r.batch_id,r.kind,r.state,
      r.config_hash,r.source_hash,r.dataset_hash,left(r.error_type,100) AS error_type,r.finished_at
      FROM research_run r JOIN strategy_variant v ON v.id=r.variant_id JOIN alpha_idea i ON i.id=v.idea_id
      WHERE r.state='technical_failure' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
        AND (v.idea_id=ANY(%s) OR i.mechanism ILIKE ANY(%s) OR i.title ILIKE ANY(%s))
      ORDER BY row_number() OVER (PARTITION BY v.idea_id ORDER BY r.finished_at DESC,r.id),r.finished_at DESC,r.id LIMIT %s''',(ids,patterns,patterns,candidates))).fetchall()
    failures=diverse(failures,limit,lambda row:row['idea_id'])
    # A frozen draft or an exact card correction needs its original citations
    # even when the lookup shares no search terms with the source text.
    source_ids=[uuid.UUID(value) for value in (draft or {}).get('source_ids',[])]
    if target_run is not None and note_id is not None and notes:
        card=await (await conn.execute("""SELECT text::jsonb#>'{hypothesis,source_ids}' AS ids
            FROM research_note WHERE id=%s AND kind='hypothesis_card' AND original_hypothesis_card(id)""",
            (note_id,))).fetchone()
        if card:
            source_ids=[uuid.UUID(value) for value in (card['ids'] or [])]
    sources=await (await conn.execute('''SELECT id AS source_id,url,title,left(claim,400) AS claim,
      sha256,retrieved_at,left(excerpt,600) AS excerpt,octet_length(content)>600 AS truncated
      FROM research_source_reference WHERE CASE WHEN cardinality(%s::uuid[])>0 THEN id=ANY(%s)
        ELSE title ILIKE ANY(%s) OR claim ILIKE ANY(%s) OR excerpt ILIKE ANY(%s) END
      ORDER BY retrieved_at DESC,id LIMIT %s''',(source_ids,source_ids,patterns,patterns,patterns,candidates))).fetchall()
    sources=sources[:limit] if source_ids else diverse(sources,limit,source_group)
    if not ideas and draft_baseline is not None:
        baseline=await (await conn.execute('''SELECT id AS idea_id,title,feature_family,universe,mechanism_key,
            left(mechanism,600) AS mechanism,left(falsifier,400) AS falsifier,created_at
            FROM alpha_idea WHERE id=%s''',(draft_baseline,))).fetchone()
        if baseline:
            ideas=[{**baseline,'retrieval_role':'registry_baseline_when_no_query_match'}]
    return {**focused,'query':query,'ideas':ideas,'notes':notes,'development_evidence':runs,'technical_failures':failures,'sources':sources,
        'scope':'shared_untrusted_research_memory','notes_and_sources_are_claims':True,
        'technical_failure_is_not_a_predictiveness_verdict':True,'private_periods_disclosed':False,'experiment_admission':False,
        'retrieval_policy':'bounded round-robin across owners/note kinds/source domains; spare capacity filled',
        'retrieval_diversity_is_not_semantic_novelty':True}


async def receipt(conn,identity,graph_task_id):
    memory=await (await conn.execute("SELECT * FROM research_tool_call WHERE id=%s AND action='read_research_memory'",(identity,))).fetchone()
    if memory is None or digest(memory['result'])!=memory['result_hash']:raise ValueError('Original memory retrieval required')
    # Manual trusted calls cannot borrow a live graph's receipt or vice versa.
    if memory['graph_task_id']!=(str(graph_task_id) if graph_task_id else None):
        raise ValueError('Memory receipt belongs to another task')
    return memory


async def evidence(conn,settings,request,graph_task_id):
    from peritus.research.tools import published_projection
    from peritus.research.tool_contracts import ReadRun
    original=await receipt(conn,request.memory_call_id,graph_task_id)
    seen=next((r for r in original['result']['data']['development_evidence'] if r['run_id']==str(request.run_id)),None)
    if seen is None:raise ValueError('Original retrieved published development evidence required')
    result=await published_projection(conn,settings,ReadRun(action='read_run',run_id=request.run_id))
    if any(result[key]!=seen[key] for key in ('report_sha256','source_hash','config_hash','dataset_hash')):
        raise ValueError('Retrieved original development evidence changed')
    return result|{'memory_call_id':str(request.memory_call_id),'memory_result_hash':original['result_hash'],
        'scope':'original_shared_development_evidence','qualification_eligible':False}


async def signal_similarity(conn,settings,request,graph_task_id):
    from peritus.research.similarity import compare_published
    original=await receipt(conn,request.memory_call_id,graph_task_id)
    seen={row['run_id']:row for row in original['result']['data']['development_evidence']}
    if any(str(identity) not in seen for identity in (request.left_run_id,request.right_run_id)):
        raise ValueError('Signal comparison requires original retrieved development evidence')
    result=await compare_published(conn,settings,request.left_run_id,request.right_run_id)
    for row in result['originals']:
        if any(row[key]!=seen[row['run_id']][key] for key in ('report_sha256','source_hash','config_hash','dataset_hash')):
            raise ValueError('Retrieved original signal evidence changed')
    return result|{'memory_call_id':str(request.memory_call_id),'memory_result_hash':original['result_hash'],
        'qualification_eligible':False}


async def card_receipt(conn,memory_id,note_id,graph_task_id):
    from peritus.research.model_protocol import json_object
    original=await receipt(conn,memory_id,graph_task_id)
    seen=next((row for row in original['result']['data']['notes']
        if row['note_id']==str(note_id) and row['kind']=='hypothesis_card'),None)
    if seen is None:raise ValueError('Original hypothesis card must be retrieved before proposing an experiment')
    row=await (await conn.execute('''SELECT n.*,c.result_hash FROM research_note n
        JOIN research_tool_call c ON c.id=n.tool_call_id WHERE n.id=%s AND n.kind='hypothesis_card' ''',(note_id,))).fetchone()
    if row is None or row['result_hash']!=seen['original_tool_result_hash']:
        raise ValueError('Retrieved original hypothesis receipt changed')
    valid=await (await conn.execute('SELECT original_hypothesis_card(%s) AS valid',(note_id,))).fetchone()
    if not valid['valid']:raise ValueError('Original grounded hypothesis card integrity failed')
    return row,json_object(row['text']),original


async def read_card(conn,request,graph_task_id):
    row,body,original=await card_receipt(conn,request.memory_call_id,request.note_id,graph_task_id)
    from peritus.research.discovery import input_review
    return {'note_id':row['id'],'card_hash':hashlib.sha256(row['text'].encode()).hexdigest(),
        'original_tool_call_id':row['tool_call_id'],'created_at':row['created_at'],'card':body,
        'memory_call_id':str(request.memory_call_id),'memory_result_hash':original['result_hash'],
        'scope':'original_untrusted_hypothesis_card','experiment_admission':False,'qualification_eligible':False,
        'input_review':input_review(body['hypothesis'])}


async def propose(conn,settings,call_id,request,idea_scope,graph_task_id):
    from peritus.research.tools import report,json_value
    memory=await receipt(conn,request.memory_call_id,graph_task_id)
    card=request.card.model_dump(mode='json');seen=memory['result']['data']
    if not set(card['closest_ideas']).issubset(str(i['idea_id']) for i in seen['ideas']):
        raise ValueError('Hypothesis must compare original retrieved related ideas')
    if not set(card['development_run_ids']).issubset(str(r['run_id']) for r in seen['development_evidence']):
        raise ValueError('Development evidence must be retrieved before proposing a test')
    if not set(card['source_ids']).issubset(str(s['source_id']) for s in seen['sources']):
        raise ValueError('Cited sources must be retrieved before proposing a test')
    owner=idea_scope or request.card.closest_ideas[0]
    evidence={'sources':[],'development':[],'operator_idea':None}
    if request.card.invention:
        from peritus.research.ideation import original_selection
        evidence['invention']=await original_selection(conn,request.card,graph_task_id,idea_scope)
    for identity in request.card.source_ids:
        source=await (await conn.execute('SELECT id,url,title,sha256,content,retrieved_at FROM research_source_reference WHERE id=%s',(identity,))).fetchone()
        if source is None or hashlib.sha256(bytes(source['content'])).hexdigest()!=source['sha256']:
            raise ValueError('Original cited source missing or changed')
        old=next(s for s in seen['sources'] if s['source_id']==str(identity))
        if source['sha256']!=old['sha256'] or source['url']!=old['url']:
            raise ValueError('Retrieved original cited source changed')
        evidence['sources'].append({key:value for key,value in source.items() if key!='content'})
    for identity in request.card.development_run_ids:
        original,value,report_hash=await report(conn,settings,identity)
        old=next(r for r in seen['development_evidence'] if r['run_id']==str(identity))
        if (report_hash!=old['report_sha256'] or any(original[key]!=old[key] for key in ('source_hash','config_hash','dataset_hash'))):
            raise ValueError('Retrieved original development evidence changed')
        # Original numbers remain in the report. The card's interpretation and
        # explanation are explicitly untrusted, even for a profitable fixture.
        evidence['development'].append({'run_id':identity,'kind':original['kind'],'outcome':original['outcome'],
            'source_hash':original['source_hash'],'config_hash':original['config_hash'],
            'dataset_hash':original['dataset_hash'],'report_sha256':report_hash})
    if request.card.operator_idea_id:
        approved=registry.load_idea(settings.config_file.parent)
        identity=uuid.uuid5(registry.NAMESPACE,approved.digest)
        if identity!=request.card.operator_idea_id:raise ValueError('Original operator-declared source idea required')
        evidence['operator_idea']={'idea_id':str(identity),'declared_source_hash':digest(approved.model_dump()),
            'scope':'model_interpretation_of_operator_declared_mechanism'}
    body=json_value({'version':'original_hypothesis_card_v1','hypothesis':card,'evidence':evidence,
        'owner_idea_id':str(owner),'memory_call_id':str(request.memory_call_id),'memory_result_hash':memory['result_hash'],
        'scope':SCOPE,'empirical_claims_accepted':False,'experiment_admission':False,
        'trading_authorized':False,'qualification_eligible':False})
    encoded=canonical(body).decode()
    if len(encoded)>12000:raise ValueError('Hypothesis original note exceeds bound')
    await conn.execute('SELECT pg_advisory_xact_lock(71933547,hashtext(%s))',
        (digest(json_value([str(owner),card,evidence])),))
    # Exact repeated cards with the same original evidence reuse their original
    # note, even if another retrieval/call clock is newer. Paraphrase/lineage and
    # signal checks govern later experiment admission, not this note identity.
    prior=await (await conn.execute('''SELECT id,text,tool_call_id FROM research_note WHERE idea_id=%s
      AND CASE WHEN kind='hypothesis_card' THEN text::jsonb->'hypothesis'=%s::jsonb
        AND text::jsonb->'evidence'=%s::jsonb ELSE false END ORDER BY created_at,id LIMIT 1''',
        (owner,canonical(card).decode(),canonical(json_value(evidence)).decode()))).fetchone()
    if prior:
        return {'note_id':prior['id'],'card_hash':hashlib.sha256(prior['text'].encode()).hexdigest(),
            'original_tool_call_id':prior['tool_call_id'],'deduplicated':True,'scope':SCOPE,'experiment_admission':False}
    identity=uuid.uuid5(NAMESPACE,str(call_id))
    await conn.execute('''INSERT INTO research_note(id,tool_call_id,idea_id,kind,text)
      VALUES(%s,%s,%s,'hypothesis_card',%s)''',(identity,call_id,owner,encoded))
    return {'note_id':identity,'card_hash':hashlib.sha256(encoded.encode()).hexdigest(),
        'original_tool_call_id':call_id,'deduplicated':False,'scope':SCOPE,'experiment_admission':False}
