-- Compact revision invalidates work only for real first-program evidence.
CREATE FUNCTION research_graph_revision() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 WITH ideas AS (SELECT id FROM public.alpha_idea WHERE mechanism_key='liquidity age conditioned momentum'),
 facts AS (
   SELECT 'variant' kind,v.id::text id,v.created_at::text stamp FROM public.strategy_variant v JOIN ideas i ON i.id=v.idea_id
   UNION ALL SELECT 'batch',b.id::text,b.created_at::text FROM public.research_batch b JOIN ideas i ON i.id=b.idea_id
   UNION ALL SELECT 'run',r.id::text,r.finished_at::text FROM public.research_run r JOIN public.strategy_variant v ON v.id=r.variant_id
     JOIN ideas i ON i.id=v.idea_id WHERE r.state='completed'
   UNION ALL SELECT 'validation',c.id::text,c.committed_at::text FROM public.validation_commitment c JOIN public.research_batch b ON b.id=c.batch_id JOIN ideas i ON i.id=b.idea_id
   UNION ALL SELECT 'finalist',c.id::text,c.committed_at::text FROM public.finalist_commitment c JOIN public.research_batch b ON b.id=c.batch_id JOIN ideas i ON i.id=b.idea_id)
 SELECT encode(sha256(convert_to(coalesce(string_agg(kind||':'||id||':'||stamp,E'\n' ORDER BY kind,id),''),'UTF8')),'hex') FROM facts
$$;
REVOKE ALL ON FUNCTION research_graph_revision() FROM PUBLIC;
