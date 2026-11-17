# UniFuncs Research Service

Responsibilities:

- Reuse cached sources through `research.local_lookup`.
- Run UniFuncs Web Search through `research.web_search`.
- Run deeper UniFuncs modes by setting `research_depth` to `deep_search` or `deep_research` on `research.web_search`.
- Cache responses with request IDs.
- Store source-linked research notes.

Depth routing:

- `web_search` calls `GET /api/web-search/search` and stores `source_category = web_search`.
- `deep_search` creates an asynchronous task with `POST /deepsearch/v1/create_task`, polls `GET /deepsearch/v1/query_task`, defaults to model `s3-pro`, sends `max_depth = 5`, and stores `source_category = deep_search`.
- `deep_research` calls `POST /deepresearch/v1/chat/completions`, defaults to model `u3-pro`, sends `max_depth = 5`, and stores `source_category = deep_research`.
- Override the async Deep Search model and paths with `UNIFUNCS_DEEP_SEARCH_ASYNC_MODEL`, `UNIFUNCS_DEEP_SEARCH_CREATE_PATH`, and `UNIFUNCS_DEEP_SEARCH_QUERY_PATH`. `UNIFUNCS_DEEP_SEARCH_TRANSPORT=legacy_chat` remains available for a deliberate rollback. Deep requests are capped at `UNIFUNCS_MAX_DEPTH`, with an upper bound of 5.
- Automatic Deep Research is off by default because the legacy synchronous route has been unreliable. Set `TIRO_AUTONOMOUS_DEEP_RESEARCH_ENABLED=true` only after that provider route passes an operational validation; explicit/manual calls remain available.
- Cache reuse is depth-aware. A deep request may reuse prior cached sources only when the cached row has the same `source_category`.
- A deep response succeeds when it contains at least one individually usable source. The recommended source-count target is still reported, and weak candidates are not persisted.

Approved source categories:

- Algo-trading forums, including MQL5 and Myfxbook.
- Academic repositories, including SSRN and arXiv.
- Social media articles and discussions, including Substack, Medium, and X/Twitter.
- Personal trading blogs and independent research websites.
- Quant-company alpha, factor, market-structure, and execution reports.

Usage rules:

- Tiro may originate strategy ideas itself.
- Use Tiro memory and testing observations as inspiration and validation context.
- Use UniFuncs research to expand, challenge, or refine ideas.
- Store UniFuncs request IDs, source URLs, source category, and concise notes.
- External sources inspire hypotheses; they are not required origins for ideas.
- MT5 reports prove or reject hypotheses.
