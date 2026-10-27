-- Grounded, explicitly untrusted cards in the existing permanent note memory.
-- A proposal owns no trusted family identity, trial allowance or test admission.
ALTER TABLE research_note DROP CONSTRAINT research_note_kind_check;
ALTER TABLE research_note ADD CONSTRAINT research_note_kind_check
 CHECK(kind IN ('hypothesis','finding','falsifier','limitation','source_review','hypothesis_card'));
ALTER TABLE research_note DROP CONSTRAINT research_note_text_check;
ALTER TABLE research_note ADD CONSTRAINT research_note_text_check
 CHECK(length(text) BETWEEN 10 AND CASE WHEN kind='hypothesis_card' THEN 12000 ELSE 4000 END);
ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet','search_web','fetch_web','retain_web_sources',
 'read_research_memory','read_memory_evidence','propose_hypothesis'));

CREATE FUNCTION original_hypothesis_card(identity uuid) RETURNS boolean LANGUAGE plpgsql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE n public.research_note; c public.research_tool_call; m public.research_tool_call; b jsonb; x jsonb;
BEGIN
 SELECT * INTO n FROM public.research_note WHERE id=identity AND kind='hypothesis_card';
 IF NOT FOUND THEN RETURN false;END IF;
 b=n.text::jsonb;
 SELECT * INTO c FROM public.research_tool_call WHERE id=n.tool_call_id AND action='propose_hypothesis';
 IF NOT FOUND THEN RETURN false;END IF;
 SELECT * INTO m FROM public.research_tool_call WHERE id=(b->>'memory_call_id')::uuid AND action='read_research_memory';
 IF NOT FOUND THEN RETURN false;END IF;
 IF (b->>'version' IS DISTINCT FROM 'original_hypothesis_card_v1'
   OR b->>'scope' IS DISTINCT FROM 'untrusted_hypothesis_card'
   OR b->'empirical_claims_accepted' IS DISTINCT FROM 'false'::jsonb
   OR b->'experiment_admission' IS DISTINCT FROM 'false'::jsonb
   OR b->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR b->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR b->>'owner_idea_id' IS DISTINCT FROM n.idea_id::text
   OR n.variant_id IS NOT NULL OR n.run_id IS NOT NULL
   OR c.request->'card' IS DISTINCT FROM b->'hypothesis'
   OR c.request->>'memory_call_id' IS DISTINCT FROM m.id::text
   OR c.result->'data'->>'note_id' IS DISTINCT FROM n.id::text
   OR c.result->'data'->>'card_hash' IS DISTINCT FROM encode(sha256(convert_to(n.text,'UTF8')),'hex')
   OR c.result->'data'->>'original_tool_call_id' IS DISTINCT FROM c.id::text
   OR c.result->'data'->'experiment_admission' IS DISTINCT FROM 'false'::jsonb
   OR c.result->'data'->>'scope' IS DISTINCT FROM 'untrusted_hypothesis_card'
   OR b->>'memory_result_hash' IS DISTINCT FROM m.result_hash OR m.created_at>c.created_at
   OR m.graph_task_id IS DISTINCT FROM c.graph_task_id
   OR (c.graph_task_id IS NOT NULL AND NOT EXISTS(SELECT FROM public.research_graph_task t
     WHERE t.id=c.graph_task_id AND t.idea_id=n.idea_id))
   OR jsonb_typeof(b->'hypothesis'->'closest_ideas') IS DISTINCT FROM 'array'
   OR jsonb_array_length(b->'hypothesis'->'closest_ideas') NOT BETWEEN 1 AND 4
   OR jsonb_typeof(b->'evidence'->'sources') IS DISTINCT FROM 'array'
   OR jsonb_typeof(b->'evidence'->'development') IS DISTINCT FROM 'array'
   OR jsonb_array_length(b->'evidence'->'sources')<>jsonb_array_length(b->'hypothesis'->'source_ids')
   OR jsonb_array_length(b->'evidence'->'development')<>jsonb_array_length(b->'hypothesis'->'development_run_ids')
   OR (b->'hypothesis'->>'origin'='external_claim' AND jsonb_array_length(b->'evidence'->'sources')=0)
   OR (b->'hypothesis'->>'origin'='development_result' AND jsonb_array_length(b->'evidence'->'development')=0)) IS NOT FALSE THEN
   RETURN false;END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements_text(b->'hypothesis'->'closest_ideas') idea WHERE
   NOT EXISTS(SELECT FROM public.alpha_idea i WHERE i.id=idea::uuid)
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(m.result->'data'->'ideas') seen WHERE seen->>'idea_id'=idea)) THEN RETURN false;END IF;
 FOR x IN SELECT * FROM jsonb_array_elements(b->'evidence'->'sources') LOOP
   IF NOT (b->'hypothesis'->'source_ids' ? (x->>'id')) OR NOT EXISTS(
     SELECT FROM public.research_source_reference s WHERE s.id=(x->>'id')::uuid AND s.sha256=x->>'sha256'
       AND s.url=x->>'url' AND s.title=x->>'title' AND s.retrieved_at=(x->>'retrieved_at')::timestamptz
       AND encode(sha256(s.content),'hex')=s.sha256) OR NOT EXISTS(
         SELECT FROM jsonb_array_elements(m.result->'data'->'sources') seen WHERE seen->>'source_id'=x->>'id'
           AND seen->>'sha256'=x->>'sha256' AND seen->>'url'=x->>'url') THEN RETURN false;END IF;
 END LOOP;
 FOR x IN SELECT * FROM jsonb_array_elements(b->'evidence'->'development') LOOP
   IF NOT (b->'hypothesis'->'development_run_ids' ? (x->>'run_id')) OR NOT EXISTS(
     SELECT FROM public.research_run r JOIN public.research_artifact a ON a.run_id=r.id AND a.name='report.json'
     WHERE r.id=(x->>'run_id')::uuid AND r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
       AND r.kind=x->>'kind' AND r.outcome IS NOT DISTINCT FROM x->>'outcome'
       AND r.source_hash=x->>'source_hash' AND r.config_hash=x->>'config_hash' AND r.dataset_hash=x->>'dataset_hash'
       AND a.sha256=x->>'report_sha256') OR NOT EXISTS(
         SELECT FROM jsonb_array_elements(m.result->'data'->'development_evidence') seen WHERE seen->>'run_id'=x->>'run_id'
           AND seen->>'report_sha256'=x->>'report_sha256' AND seen->>'source_hash'=x->>'source_hash'
           AND seen->>'config_hash'=x->>'config_hash' AND seen->>'dataset_hash'=x->>'dataset_hash') THEN RETURN false;END IF;
 END LOOP;
 RETURN true;
END $$;

CREATE OR REPLACE FUNCTION guard_research_tool_effect() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE receipt public.research_tool_call;
BEGIN
 SELECT * INTO STRICT receipt FROM public.research_tool_call WHERE id=NEW.tool_call_id;
 IF TG_TABLE_NAME='research_note' THEN
   IF NEW.kind='hypothesis_card' THEN
     IF NOT public.original_hypothesis_card(NEW.id) THEN RAISE EXCEPTION 'Hypothesis card requires original memory, evidence and exact tool receipt'; END IF;
   ELSIF receipt.action<>'record_note' OR receipt.request->>'idea_id' IS DISTINCT FROM NEW.idea_id::text
     OR receipt.request->>'variant_id' IS DISTINCT FROM NEW.variant_id::text
     OR receipt.request->>'run_id' IS DISTINCT FROM NEW.run_id::text
     OR receipt.request->>'kind' IS DISTINCT FROM NEW.kind OR receipt.request->>'text' IS DISTINCT FROM NEW.text
     OR receipt.result->'data'->>'note_id' IS DISTINCT FROM NEW.id::text THEN
     RAISE EXCEPTION 'Research note must match its exact tool receipt';
   END IF;
 ELSE
   IF receipt.action<>'propose_advancement' OR receipt.request->>'run_id' IS DISTINCT FROM NEW.run_id::text
     OR receipt.request->>'stage' IS DISTINCT FROM NEW.stage OR receipt.request->>'rationale' IS DISTINCT FROM NEW.rationale
     OR receipt.result->'data'->>'proposal_id' IS DISTINCT FROM NEW.id::text
     OR receipt.result->'data'->>'report_sha256' IS DISTINCT FROM NEW.report_sha256 THEN
     RAISE EXCEPTION 'Advancement proposal must match its exact tool receipt';
   END IF;
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION original_hypothesis_card(uuid) FROM PUBLIC;
