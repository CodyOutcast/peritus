-- Both tools remain exposed development research. No qualifying outcome,
-- sealed evaluator, financial authority or runtime grant is introduced.
ALTER TABLE research_run DROP CONSTRAINT research_run_kind_check;
ALTER TABLE research_run ADD CONSTRAINT research_run_kind_check
    CHECK(kind IN ('factor_screen','portfolio_replay'));
