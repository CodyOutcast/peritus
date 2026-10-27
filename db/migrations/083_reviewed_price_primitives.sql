-- Add reviewed causal price-path alternatives; no new family allowance or
-- rewriting of original configuration/trial/signal evidence.
CREATE FUNCTION research_reviewed_signal_lineage(feature text) RETURNS text
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN feature IN ('momentum','residual_momentum','price_reversal','steady_return_fraction')
   THEN 'reviewed_price_momentum_v1' ELSE NULL END
$$;
CREATE OR REPLACE FUNCTION guard_research_round_trial() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE r public.research_round; b public.research_batch; v public.strategy_variant; ceiling integer; existing uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT * INTO STRICT r FROM public.research_round WHERE id=NEW.round_id FOR SHARE;
 SELECT * INTO STRICT b FROM public.research_batch WHERE id=NEW.batch_id;
 SELECT * INTO STRICT v FROM public.strategy_variant WHERE id=NEW.variant_id;
 -- Reviewed price-path primitives conservatively share the original lineage. Story/
 -- family labels do not grant authority to invent a different allowance.
 -- A new primitive/lineage requires reviewed source and an additive rule.
 IF (b.starts_at<>r.starts_at OR b.development_end<>r.development_end OR b.policy_hash<>r.policy_hash
   OR v.idea_id<>b.idea_id OR public.research_reviewed_signal_lineage(v.config->>'feature') IS NULL
   OR NEW.calculation_hash IS DISTINCT FROM public.research_calculation_hash_v1(v.config)
   OR NEW.family_key IS DISTINCT FROM public.research_reviewed_signal_lineage(v.config->>'feature')
   OR NEW.family_allowance<>least(10,(b.policy->>'maximum_trials')::int,coalesce((v.config->>'maximum_trials')::int,10))
   OR NOT public.research_round_scope_clear(r.starts_at,r.development_end)
   OR NOT EXISTS(SELECT FROM public.strategy_trial WHERE batch_id=b.id AND variant_id=v.id)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Shared reservation requires its original batch, reviewed calculation and stricter family allowance';END IF;
 SELECT variant_id INTO existing FROM public.research_round_trial WHERE round_id=r.id AND calculation_hash=NEW.calculation_hash;
 IF existing IS NOT NULL THEN RAISE EXCEPTION 'Reuse original calculation variant %; cosmetic names or family labels cannot create another trial',existing;END IF;
 IF (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id)>=r.maximum_trials THEN
   RAISE EXCEPTION 'Shared research round allowance exhausted';END IF;
 SELECT least(NEW.family_allowance,coalesce(min(family_allowance),NEW.family_allowance)) INTO ceiling
   FROM public.research_round_trial WHERE round_id=r.id AND family_key=NEW.family_key;
 IF (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id AND family_key=NEW.family_key)>=ceiling THEN
   RAISE EXCEPTION 'Original family allowance exhausted; renaming cannot widen it';END IF;
 NEW.reserved_at=clock_timestamp();RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION research_reviewed_signal_lineage(text) FROM PUBLIC;
