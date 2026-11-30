-- Rolling dashboard counts use original clocks and records. The displayed
-- activity is capped independently of the totals and includes no job payloads.
CREATE FUNCTION dashboard_daily_activity(ends_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog SET TimeZone='UTC' AS $$
 WITH bounds AS (SELECT $1-interval '24 hours' AS begins_at,$1 AS ends_at),
 completed AS (
   SELECT r.id,r.variant_id,r.kind,r.outcome,r.finished_at
   FROM public.research_run r,bounds
   WHERE r.state='completed' AND r.finished_at>=bounds.begins_at AND r.finished_at<bounds.ends_at
 ), backtests AS (
   SELECT * FROM completed WHERE kind IN ('portfolio_replay','replay_study','fixed_revalidation')
 ), tested AS (
   SELECT variant_id FROM backtests WHERE variant_id IS NOT NULL
   UNION
   SELECT ref.variant_id FROM public.research_run_reference ref JOIN backtests b ON b.id=ref.run_id
 ), failed_jobs AS (
   SELECT j.id,j.variant_id,j.finished_at
   FROM public.research_run_job j,bounds
   WHERE j.state='technical_failure' AND j.finished_at>=bounds.begins_at AND j.finished_at<bounds.ends_at
 ), research_activity AS (
   SELECT r.id AS sort_id,r.finished_at AS at,r.id AS run_id,
     CASE r.kind WHEN 'factor_screen' THEN 'Factor screen completed'
       WHEN 'fixed_revalidation' THEN 'Revalidation completed' ELSE 'Backtest completed' END AS label,
     concat_ws(' · ',coalesce(left(d.value#>>'{hypothesis,title}',160),left(initcap(replace(v.config->>'feature','_',' ')),80)),
       CASE r.outcome WHEN 'insufficient_evidence' THEN 'Insufficient evidence'
       WHEN 'exploratory_only' THEN 'Exploratory result' END) AS detail
   FROM completed r LEFT JOIN public.strategy_variant v ON v.id=r.variant_id
   LEFT JOIN public.research_learning_digest d ON d.run_id=r.id
   UNION ALL
   SELECT j.id,j.finished_at,NULL,'Research job failed',left(initcap(replace(v.config->>'feature','_',' ')),80)
   FROM failed_jobs j JOIN public.strategy_variant v ON v.id=j.variant_id
   UNION ALL
   SELECT i.id,i.created_at,NULL,'Idea registered',i.title
   FROM public.alpha_idea i,bounds WHERE i.created_at>=bounds.begins_at AND i.created_at<bounds.ends_at
   UNION ALL
   SELECT e.run_id,e.published_at,NULL,'Protected evaluation published',left(initcap(replace(v.config->>'feature','_',' ')),80)
   FROM public.evaluation_release e JOIN public.strategy_variant v ON v.id=e.variant_id CROSS JOIN bounds
   WHERE e.published_at>=bounds.begins_at AND e.published_at<bounds.ends_at
 ), operations AS (
   SELECT s.updated_at AS at,NULL::uuid AS run_id,
     CASE s.name WHEN 'archive' THEN 'Archive check completed' WHEN 'backup' THEN 'Backup verified'
       WHEN 'backup_restore' THEN 'Backup restore verified' END AS label
   FROM public.service_status s,bounds
   WHERE s.updated_at>=bounds.begins_at AND s.updated_at<bounds.ends_at
     AND (s.name,s.state) IN (('archive','healthy'),('backup','archived'),('backup_restore','verified'))
 ), highlights AS (
   SELECT * FROM (SELECT 'research' AS section,at,run_id,label,detail
     FROM research_activity ORDER BY at DESC,label,sort_id LIMIT 5) recent
   UNION ALL SELECT 'operations',at,run_id,label,NULL FROM operations
 ), activity AS (
   SELECT section,jsonb_agg(jsonb_build_object('at',at,'time_label',to_char(at AT TIME ZONE 'Asia/Shanghai','DD Mon HH24:MI'),
     'run_id',run_id,'label',label,'detail',detail) ORDER BY at DESC,label,run_id) AS entries
   FROM highlights GROUP BY section
 )
 SELECT jsonb_build_object('begins_at',bounds.begins_at,'ends_at',bounds.ends_at,
   'period_label',to_char(bounds.begins_at AT TIME ZONE 'Asia/Shanghai','DD Mon HH24:MI')||' – '
     ||to_char(bounds.ends_at AT TIME ZONE 'Asia/Shanghai','DD Mon HH24:MI')||' · Shanghai time',
   'counts',jsonb_build_object('configurations_tested',(SELECT count(*) FROM tested),
     'backtests_completed',(SELECT count(*) FROM backtests),
     'trial_slots_reserved',(SELECT count(*) FROM public.strategy_trial t WHERE t.reserved_at>=bounds.begins_at AND t.reserved_at<bounds.ends_at),
     'research_jobs_failed',(SELECT count(*) FROM failed_jobs)),
   'research',coalesce((SELECT entries FROM activity WHERE section='research'),'[]'::jsonb),
   'operations',coalesce((SELECT entries FROM activity WHERE section='operations'),'[]'::jsonb))
 FROM bounds
$$;
REVOKE ALL ON FUNCTION dashboard_daily_activity(timestamptz) FROM PUBLIC;

-- Carry the read-only projection in the existing authenticated status response.
-- Preserve the original publication fields and the function's existing ACL.
CREATE OR REPLACE FUNCTION research_published_status() RETURNS jsonb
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
   'trading_authorized',false,
   'daily_activity',public.dashboard_daily_activity(statement_timestamp()))
$$;
