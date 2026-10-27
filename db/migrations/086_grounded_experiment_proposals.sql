-- Untested opportunities and full original card retrieval use the existing
-- permanent receipt ledger. No counted trial/job is created by a proposal.
ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet','search_web','fetch_web','retain_web_sources',
 'read_research_memory','read_memory_evidence','propose_hypothesis','prepare_deep_search','read_signal_similarity',
 'read_hypothesis_card','propose_experiment'));
