-- Polls must not decompress large private reports or replay a sealed book.
-- Copy only fixed display fields when an original result is published. This
-- table is a read model, never an execution, qualification or activation input.
CREATE FUNCTION research_display_fields(value jsonb, keys text[]) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT coalesce(jsonb_object_agg(key,item),'{}') FROM jsonb_each(
   CASE WHEN jsonb_typeof(value)='object' THEN value ELSE '{}' END) AS pair(key,item)
 WHERE key=ANY(keys) AND jsonb_typeof(item) IN ('string','number','boolean','null')
   AND octet_length(item::text)<=256
$$;
CREATE FUNCTION research_display_reasons(value jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT coalesce(jsonb_agg(item),'[]') FROM (SELECT left(item#>>'{}',160) AS item
   FROM jsonb_array_elements(CASE WHEN jsonb_typeof(value)='array' THEN value ELSE '[]' END) item
   WHERE jsonb_typeof(item)='string' LIMIT 32) bounded
$$;
CREATE FUNCTION research_display_metrics(value jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=public,pg_catalog AS $$
 SELECT research_display_fields(value,ARRAY['account_currency','initial_cash_account',
   'ending_cash_account','ending_liquidation_nav_account','modeled_net_pnl_account',
   'initial_cash_usdc','ending_cash_usdc','ending_liquidation_nav_usdc','modeled_net_pnl_usdc','maximum_drawdown_bps','distinct_closed_mints'])
   ||jsonb_build_object('counts',research_display_fields(value->'counts',ARRAY['round_trips']),
     'maximum_drawdown_fraction',research_display_fields(value->'maximum_drawdown_fraction',ARRAY['loss_units','peak_units']),
     'trade_statistics',research_display_fields(value->'trade_statistics',ARRAY['n','mints','sqn','utc_trade_days','positive_trade_day_fraction']),
     'costs_account',research_display_fields(coalesce(value->'costs_account',value->'costs_usdc'),ARRAY['network_reference_units','conversion_units',
       'lp_fee_reference_units','protocol_fee_reference_units','creator_fee_reference_units','uncertain_friction_reference_units',
       'network_reference_micros','conversion_micros','lp_fee_reference_micros','protocol_fee_reference_micros','creator_fee_reference_micros','uncertain_friction_reference_micros']),
     'daily',coalesce((SELECT jsonb_agg(research_display_fields(item,ARRAY['utc_date','closing_nav_account','change_account','closing_nav_usdc','change_usdc']))
       FROM (SELECT item FROM jsonb_array_elements(CASE WHEN jsonb_typeof(value->'daily')='array' THEN value->'daily' ELSE '[]' END) item LIMIT 31) bounded),'[]'),
     'daily_points_total',CASE WHEN jsonb_typeof(value->'daily')='array' THEN jsonb_array_length(value->'daily') END,
     'retained_positions',CASE WHEN jsonb_typeof(value->'positions')='array' THEN jsonb_array_length(value->'positions') END)
$$;

CREATE TABLE research_publication_summary (
 kind text NOT NULL CHECK(kind IN ('development','evaluation','shadow','qualification','release')),
 id uuid NOT NULL,
 development_id uuid UNIQUE REFERENCES research_run(id),
 evaluation_id uuid UNIQUE REFERENCES evaluation_release(run_id),
 shadow_id uuid UNIQUE REFERENCES shadow_publication(book_id),
 qualification_id uuid UNIQUE REFERENCES strategy_qualification(book_id),
 release_id uuid UNIQUE REFERENCES strategy_release(id),
 recorded_at timestamptz NOT NULL,
 value jsonb NOT NULL CHECK(octet_length(value::text)<=32768),
 PRIMARY KEY(kind,id),
 CHECK(num_nonnulls(development_id,evaluation_id,shadow_id,qualification_id,release_id)=1),
 CHECK(id=coalesce(development_id,evaluation_id,shadow_id,qualification_id,release_id)),
 CHECK(CASE kind WHEN 'development' THEN development_id IS NOT NULL
   WHEN 'evaluation' THEN evaluation_id IS NOT NULL WHEN 'shadow' THEN shadow_id IS NOT NULL
   WHEN 'qualification' THEN qualification_id IS NOT NULL ELSE release_id IS NOT NULL END)
);
CREATE INDEX research_publication_summary_recent ON research_publication_summary(kind,recorded_at DESC,id);
CREATE TRIGGER research_publication_summary_permanent BEFORE UPDATE OR DELETE OR TRUNCATE
 ON research_publication_summary FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION research_publication_value(category text, identity uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=public,pg_catalog SET TimeZone='UTC' AS $$
DECLARE result jsonb; original jsonb; summary jsonb; metric jsonb;
 d research_run; e evaluation_release; s shadow_publication; q strategy_qualification; r strategy_release;
BEGIN
 IF category='development' THEN
   SELECT * INTO d FROM research_run WHERE id=identity AND state='completed';
   IF NOT FOUND THEN RETURN NULL; END IF;
   summary=d.summary;
   result=jsonb_build_object('recorded_at',coalesce(d.finished_at,d.created_at),'source_hash',d.source_hash,
     'config_hash',d.config_hash,'original_hash',d.identity_hash,'outcome',d.outcome,'run_kind',d.kind,
     'summary',jsonb_build_object('data',research_display_fields(summary->'data',ARRAY['rounds','span_hours']),
       'screen',research_display_fields(summary->'screen',ARRAY['complete_decisions']),
       'replay',research_display_metrics(summary->'replay'),
       'study',jsonb_build_object('case_count',CASE WHEN jsonb_typeof(summary->'study'->'cases')='object'
         THEN (SELECT count(*) FROM jsonb_object_keys(summary->'study'->'cases')) ELSE 0 END)));
 ELSIF category='evaluation' THEN
   SELECT * INTO e FROM evaluation_release WHERE run_id=identity;
   IF NOT FOUND OR NOT EXISTS(SELECT FROM research_disclosure WHERE id=e.run_id AND kind='released_evaluation') THEN RETURN NULL; END IF;
   summary=e.summary;
   result=jsonb_build_object('recorded_at',e.published_at,'source_hash',e.source_hash,'config_hash',e.config_hash,
     'original_hash',NULL,'batch_id',e.batch_id,'variant_id',e.variant_id,'stage',e.stage,'outcome',e.outcome,
     'coverage',research_display_fields(summary->'coverage',ARRAY['complete','missing_rounds','expected_period_rounds','period_rounds']),
     'numeric_gate',research_display_fields(summary->'numeric_gate',ARRAY['outcome','numeric_pass','sqn','observed_trades','observed_mints']),
     'insufficient_reasons',research_display_reasons(summary->'insufficient_reasons'),
     'metrics',research_display_metrics(summary->'cases'->'baseline'->'books'->'candidate'->'summary'));
 ELSIF category='shadow' THEN
   SELECT * INTO s FROM shadow_publication WHERE book_id=identity;
   IF NOT FOUND OR NOT EXISTS(SELECT FROM research_disclosure WHERE commitment_id=s.finalist_id AND kind='released_shadow') THEN RETURN NULL; END IF;
   original=s.report;summary=original->'summary';metric=summary->'state';
   result=jsonb_build_object('recorded_at',s.published_at,'source_hash',original->'source_hash','config_hash',original->'config_hash',
     'original_hash',s.report_hash,'finalist_id',s.finalist_id,'head_hash',s.head_hash,'sequence',s.sequence,'as_of',s.as_of,
     'begins_at',original->'begins_at','ends_at',original->'ends_at',
     'coverage',research_display_fields(original,ARRAY['coverage_complete','arming_valid','period_closed','expected_decisions','recorded_decisions','fixture_events','outside_period_financial_events']),
     'missing_decision_count',CASE WHEN jsonb_typeof(original->'missing_decisions')='array' THEN jsonb_array_length(original->'missing_decisions') END,
     'metrics',research_display_metrics(summary),
     'wallet',research_display_fields(metric,ARRAY['cash_lamports','reserved_lamports','available_lamports','nav_lamports','net_flows_lamports','entry_latched']),
     'costs_lamports',research_display_fields(metric->'costs_lamports',ARRAY['network','friction']),
     'positions',coalesce((SELECT jsonb_agg(research_display_fields(item,ARRAY['id','mint','pool','base_units','entry_cost_lamports','rent_lamports','exit_due_at','exit_reason','exit_attempts','mark_lamports','mark_state']))
       FROM (SELECT item FROM jsonb_array_elements(CASE WHEN jsonb_typeof(summary->'positions')='array' THEN summary->'positions' ELSE '[]' END) item LIMIT 5) bounded),'[]'),
     'numeric_gate',research_display_fields(original->'numeric_gate',ARRAY['outcome','numeric_pass','sqn','observed_trades','observed_mints']),
     'insufficient_reasons',research_display_reasons(original->'numeric_gate'->'insufficient_reasons'),
     'failed_reasons',research_display_reasons(original->'numeric_gate'->'failed_reasons'));
 ELSIF category='qualification' THEN
   SELECT * INTO q FROM strategy_qualification WHERE book_id=identity;
   IF NOT FOUND THEN RETURN NULL; END IF;
   result=jsonb_build_object('recorded_at',q.created_at,'source_hash',q.source_hash,'config_hash',q.config_hash,
     'original_hash',q.report_hash,'evidence_hash',q.evidence_hash,'shadow_report_hash',q.shadow_report_hash,
     'batch_id',q.batch_id,'variant_id',q.variant_id,'finalist_id',q.finalist_id,
     'outcome',q.report->'outcome','qualification_eligible',q.report->'qualification_eligible',
     'missing_reasons',research_display_reasons(q.report->'missing_reasons'),
     'failed_reasons',research_display_reasons(q.report->'failed_reasons'),
     'missing_reason_count',jsonb_array_length(q.report->'missing_reasons'),
     'failed_reason_count',jsonb_array_length(q.report->'failed_reasons'));
 ELSIF category='release' THEN
   SELECT * INTO r FROM strategy_release WHERE id=identity;
   IF NOT FOUND THEN RETURN NULL; END IF;
   result=jsonb_build_object('recorded_at',r.created_at,'source_hash',r.source_hash,'config_hash',r.config_hash,
     'original_hash',r.manifest_hash,'book_id',r.book_id,'variant_id',r.variant_id,'qualification_hash',r.qualification_hash,
     'release_eligible',r.manifest->'release_eligible','operator_activation_required',true);
 ELSE RAISE EXCEPTION 'Unknown published research category';
 END IF;
 RETURN result||jsonb_build_object('kind',category,'id',identity,'version','published_research_summary_v1','scope','published_evidence_summary',
   'trading_authorized',false,'financial_acceptance',false);
END $$;

CREATE FUNCTION guard_research_publication_summary() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE original jsonb;
BEGIN
 original=research_publication_value(NEW.kind,NEW.id);
 IF original IS NULL OR NEW.value IS DISTINCT FROM original
   OR NEW.recorded_at IS DISTINCT FROM (original->>'recorded_at')::timestamptz THEN
   RAISE EXCEPTION 'Display summary requires its exact original published evidence';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_publication_summary_guard BEFORE INSERT ON research_publication_summary
 FOR EACH ROW EXECUTE FUNCTION guard_research_publication_summary();

CREATE FUNCTION publish_research_summary() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=public,pg_catalog AS $$
DECLARE category text=TG_ARGV[0]; identity uuid; original jsonb;
BEGIN
 IF category='development' AND to_jsonb(NEW)->>'state'<>'completed' THEN RETURN NEW; END IF;
 identity=CASE category WHEN 'evaluation' THEN (to_jsonb(NEW)->>'run_id')::uuid
   WHEN 'shadow' THEN (to_jsonb(NEW)->>'book_id')::uuid WHEN 'qualification' THEN (to_jsonb(NEW)->>'book_id')::uuid ELSE (to_jsonb(NEW)->>'id')::uuid END;
 IF EXISTS(SELECT FROM research_publication_summary WHERE kind=category AND id=identity) THEN RETURN NEW; END IF;
 original=research_publication_value(category,identity);
 IF original IS NULL THEN RAISE EXCEPTION 'Publication disclosure must precede its display summary'; END IF;
 INSERT INTO research_publication_summary(kind,id,development_id,evaluation_id,shadow_id,qualification_id,release_id,recorded_at,value)
 VALUES(category,identity,CASE WHEN category='development' THEN identity END,CASE WHEN category='evaluation' THEN identity END,
   CASE WHEN category='shadow' THEN identity END,CASE WHEN category='qualification' THEN identity END,
   CASE WHEN category='release' THEN identity END,(original->>'recorded_at')::timestamptz,original);
 RETURN NEW;
END $$;
-- PostgreSQL orders triggers by name. In both release tables the existing
-- *_consumed trigger must first create the immutable disclosure in this tx.
CREATE TRIGGER zz_development_display AFTER INSERT OR UPDATE ON research_run FOR EACH ROW EXECUTE FUNCTION publish_research_summary('development');
CREATE TRIGGER zz_evaluation_display AFTER INSERT ON evaluation_release FOR EACH ROW EXECUTE FUNCTION publish_research_summary('evaluation');
CREATE TRIGGER zz_shadow_display AFTER INSERT ON shadow_publication FOR EACH ROW EXECUTE FUNCTION publish_research_summary('shadow');
CREATE TRIGGER zz_qualification_display AFTER INSERT ON strategy_qualification FOR EACH ROW EXECUTE FUNCTION publish_research_summary('qualification');
CREATE TRIGGER zz_release_display AFTER INSERT ON strategy_release FOR EACH ROW EXECUTE FUNCTION publish_research_summary('release');

-- Existing originals are immutable. Backfill their display copies, never their
-- original verdicts/packets or still-sealed periods. No source is re-executed.
INSERT INTO research_publication_summary(kind,id,development_id,evaluation_id,shadow_id,qualification_id,release_id,recorded_at,value)
 SELECT kind,id,CASE WHEN kind='development' THEN id END,CASE WHEN kind='evaluation' THEN id END,
   CASE WHEN kind='shadow' THEN id END,CASE WHEN kind='qualification' THEN id END,CASE WHEN kind='release' THEN id END,
   (value->>'recorded_at')::timestamptz,value FROM (
 SELECT kind,id,research_publication_value(kind,id) AS value FROM (
   SELECT 'development' AS kind,id FROM research_run WHERE state='completed'
   UNION ALL SELECT 'evaluation',run_id FROM evaluation_release
   UNION ALL SELECT 'shadow',book_id FROM shadow_publication
   UNION ALL SELECT 'qualification',book_id FROM strategy_qualification
   UNION ALL SELECT 'release',id FROM strategy_release) originals) projected WHERE value IS NOT NULL;

CREATE FUNCTION research_published_status() RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public,pg_catalog SET TimeZone='UTC' AS $$
 WITH batches AS (SELECT id FROM research_batch ORDER BY created_at DESC LIMIT 5),
 linked AS (
   SELECT 'evaluation'::text AS kind,e.run_id AS id FROM evaluation_release e JOIN batches b ON b.id=e.batch_id
   UNION ALL SELECT 'shadow',p.book_id FROM shadow_publication p JOIN finalist_commitment f ON f.id=p.finalist_id JOIN batches b ON b.id=f.batch_id
   UNION ALL SELECT 'qualification',q.book_id FROM strategy_qualification q JOIN batches b ON b.id=q.batch_id
   UNION ALL SELECT 'release',r.id FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id JOIN batches b ON b.id=q.batch_id)
 SELECT jsonb_build_object('records',coalesce((SELECT jsonb_object_agg(kind,items) FROM (
   SELECT category AS kind,coalesce((SELECT jsonb_agg(value ORDER BY recorded_at DESC,id) FROM (
     SELECT value,recorded_at,id FROM research_publication_summary WHERE kind=category ORDER BY recorded_at DESC,id LIMIT 10) recent),'[]') AS items
   FROM unnest(ARRAY['development','evaluation','shadow','qualification','release']) category) categories),'{}'),
   'batch_records',coalesce((SELECT jsonb_agg(p.value ORDER BY p.recorded_at DESC,p.id)
     FROM linked l JOIN research_publication_summary p ON p.kind=l.kind AND p.id=l.id),'[]'),
   'sessions',coalesce((SELECT jsonb_agg(item) FROM (SELECT jsonb_build_object('book_id',s.book_id,
     'finalist_id',s.finalist_id,'armed_at',s.armed_at) AS item FROM shadow_session s
     JOIN finalist_commitment f ON f.id=s.finalist_id ORDER BY f.committed_at DESC LIMIT 10) bounded),'[]'),
   'qualified', (SELECT count(*) FROM research_publication_summary WHERE kind='qualification' AND value->'qualification_eligible'='true'),
   'release_eligible',(SELECT count(*) FROM research_publication_summary WHERE kind='release' AND value->'release_eligible'='true'),
   'trading_authorized',false)
$$;
-- Larger original documents are available only on an explicit authenticated
-- download. They never enter polling JSON, and no evidence is recalculated.
CREATE FUNCTION research_published_document(category text, identity uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=public,pg_catalog AS $$
DECLARE result jsonb;
BEGIN
 IF category='shadow' THEN
   SELECT jsonb_build_object('body',p.report,'sha256',p.report_hash) INTO result FROM shadow_publication p
     WHERE p.book_id=identity AND EXISTS(SELECT FROM research_disclosure d WHERE d.kind='released_shadow' AND d.commitment_id=p.finalist_id);
 ELSIF category='qualification' THEN
   SELECT jsonb_build_object('body',q.report,'sha256',q.report_hash) INTO result FROM strategy_qualification q
     WHERE q.book_id=identity AND EXISTS(SELECT FROM research_disclosure d WHERE d.kind='released_shadow' AND d.commitment_id=q.finalist_id);
 ELSIF category='release' THEN
   SELECT jsonb_build_object('body',r.manifest,'sha256',r.manifest_hash) INTO result FROM strategy_release r
     JOIN strategy_qualification q ON q.book_id=r.book_id WHERE r.id=identity
       AND EXISTS(SELECT FROM research_disclosure d WHERE d.kind='released_shadow' AND d.commitment_id=q.finalist_id);
 END IF;
 RETURN result;
END $$;
REVOKE ALL ON research_publication_summary FROM PUBLIC;
REVOKE ALL ON FUNCTION research_display_fields(jsonb,text[]),research_display_reasons(jsonb),research_display_metrics(jsonb),
 research_publication_value(text,uuid),guard_research_publication_summary(),publish_research_summary(),research_published_status(),research_published_document(text,uuid) FROM PUBLIC;
