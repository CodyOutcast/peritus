import { createHash } from "node:crypto";
import { discoverySources, researchSourceIdentity } from "./discovery_policy.mjs";

const text = (value, max = 1200) => String(value || "").trim().slice(0, max);
const hash = value => createHash("sha256").update(String(value)).digest("hex").slice(0, 20);
const stop = new Set("a an the and or of to in on for from with by is are does do what why how which can could would should market markets strategy strategies research evidence price prices new existing known finding findings".split(" "));
export function questionTokens(value) {
  return [...new Set(text(value, 4000).toLowerCase()
    .replace(/\b(?:xauusd|eurusd|gbpusd|usdjpy|ustec|us500|us30|btcusd|[mh]\d+)\b/g, " ")
    .replace(/mean[- ]reversion/g, "equilibriumreturn").replace(/time[- ]of[- ]day/g, "session")
    .replace(/delayed|lagged|slow/g, "delay").replace(/liquidity|liquid/g, "liquid")
    .replace(/volatility|variance|variability/g, "volatility").match(/[a-z][a-z0-9]+/g) || [])]
    .filter(token => token.length > 2 && !stop.has(token)).map(token => token.replace(/(?:ing|ed|s)$/, "")).sort();
}
export function questionSimilarity(left, right) {
  const a = new Set(questionTokens(left)), b = new Set(questionTokens(right));
  if (!a.size || !b.size) return 0;
  const common = [...a].filter(token => b.has(token)).length;
  return common / Math.max(a.size, b.size);
}

export function enqueueResearchQuestion(backlog, input, { origin = "model_conjecture", kind = "frontier", semanticParentId = null, semanticParent = null, at = new Date().toISOString() } = {}) {
  backlog.topics ||= [];
  const question = text(typeof input === "string" ? input : input.question, 600);
  const gap = text(input.unresolved_gap || question, 900);
  if (question.length < 12 || gap.length < 12) return { admitted: false, reason: "question_or_gap_missing" };
  const key = hash(questionTokens(question).join(" "));
  const parentId = text(input.parent_question_id || semanticParentId, 120);
  const parent = backlog.topics.find(topic => topic.topic_id === parentId)
    || backlog.topics.find(topic => topic.question_key === key || questionSimilarity(topic.question || topic.query, question) >= 0.78)
    || semanticParent;
  if (parent) {
    const previousGap = parent.unresolved_gap || parent.question || parent.query;
    if (!text(input.known_findings) || questionSimilarity(previousGap, gap) >= 0.78 || previousGap === gap) {
      parent.repetition_count = Number(parent.repetition_count || 0) + 1;
      return { admitted: false, reason: "question_already_explored_without_new_gap", parent_question_id: parent.topic_id };
    }
  }
  const topicId = `question_${hash(`${key}|${parent ? questionTokens(gap).join(" ") : ""}`)}`;
  if (backlog.topics.some(topic => topic.topic_id === topicId)) return { admitted: false, reason: "duplicate_question" };
  const row = { topic_id: topicId, question_key: key, question, unresolved_gap: gap,
    known_findings: text(input.known_findings), parent_question_id: parent?.topic_id || null,
    kind, origin, status: "queued", priority: 50, created_at: at,
    query: `${question} Unresolved question: ${gap} empirical market behavior independent sources competing explanations`.slice(0, 900),
    symbol: null, timeframe: null, depth_preference: "deep_search", source_ids: [],
    consumed_by_strategy_ids: [], suggested_source_ids: Array.isArray(input.source_ids) ? input.source_ids.slice(0, 6) : [],
    empirical_evidence: false };
  backlog.topics.push(row);
  return { admitted: true, topic: row };
}

export function seedFrontierQuestion(backlog) {
  if (backlog.topics.some(topic => topic.kind === "frontier")) return;
  enqueueResearchQuestion(backlog, {
    question: "Which empirically observed changes in market participation produce delayed price adjustment, and which competing explanations can completed price bars distinguish?",
    known_findings: "No causal claim is established by this question.",
    unresolved_gap: "Find independently reported market-behavior observations, counterexamples and unresolved explanations that support new falsifiable price/time hypotheses."
  }, { origin: "initial_open_question" });
}

export function selectAgendaQuestion(backlog, kind, nowMs = Date.now()) {
  // Recover a selected research lookup after a crashed worker without treating
  // infrastructure interruption as negative market evidence.
  for (const row of backlog.topics) {
    if (row.status === "selected" && Date.parse(row.selected_at || "") < nowMs - 2 * 60 * 60 * 1000) row.status = "queued";
  }
  return backlog.topics.filter(topic => (kind === "frontier" ? topic.kind === "frontier" : topic.kind !== "frontier")
    && ["queued", "stale"].includes(topic.status)
    && !(Date.parse(topic.cooldown_until || "") > nowMs))
    .sort((a, b) => kind === "frontier"
      ? String(a.last_searched_at || "").localeCompare(String(b.last_searched_at || "")) || String(a.created_at).localeCompare(String(b.created_at))
      : Number(b.priority || 0) - Number(a.priority || 0) || String(a.created_at).localeCompare(String(b.created_at)))[0] || null;
}

export function agendaContext(backlog, topic = {}) {
  return { question: text(topic.question || topic.query, 900),
    established_findings: text(topic.known_findings), unresolved_gap: text(topic.unresolved_gap || topic.question || topic.query),
    provider_reported_findings: text(topic.reported_findings),
    related_questions: backlog.topics.filter(row => row.topic_id === topic.parent_question_id
      || questionSimilarity(row.question || row.query, topic.question || topic.query) >= 0.5)
      .slice(-6).map(row => ({ question_id: row.topic_id, question: text(row.question || row.query, 350),
        known_findings: text(row.known_findings, 600), provider_reported_findings: text(row.reported_findings, 600),
        unresolved_gap: text(row.unresolved_gap, 350) })),
    previously_consumed_sources: (topic.source_identities || []).slice(-8) };
}

export function frontierResearchPrompt(topic) {
  return [
    "Investigate the unresolved market-behavior question below before assigning a trading family, asset or timeframe.",
    JSON.stringify(topic.agenda_context || { question: topic.question || topic.query, unresolved_gap: topic.unresolved_gap }),
    "Find source-backed observations, competing causal explanations, contradictory evidence and applicability limits. Separate reported facts from proposed conjectures. Explain what each source adds beyond established findings; repeat a source only when it addresses a new gap.",
    "Prefer independent sources and diverse provenance, not popular strategy recipes or backtest winners. Report absent evidence honestly; an original hypothesis does not require an existing paper endorsing it.",
    "Identify what remains untested. For each cited source with an unresolved issue, include a concise line 'Follow-up question: ...?' in its source summary. Hypotheses must ultimately be observable with broker completed-bar price/time data; external sources are research inspiration, not runtime dependencies."
  ].join("\n");
}

export function recordResearchEvidence(backlog, topic, sources, at = new Date().toISOString()) {
  backlog.source_usage ||= {};
  const row = backlog.topics.find(item => item.topic_id === (topic.backlog_topic_id || topic.topic_id));
  const uniqueSources = discoverySources(sources);
  let newSources = 0, newSummaries = 0;
  for (const source of uniqueSources) {
    const identity = researchSourceIdentity(source);
    const previous = backlog.source_usage[identity];
    const summaryHash = hash(source.summary);
    if (!previous) newSources += 1;
    if (!previous || previous.summary_hash !== summaryHash) newSummaries += 1;
    backlog.source_usage[identity] = { last_used_at: at, uses: Number(previous?.uses || 0) + 1,
      summary_hash: summaryHash, last_question_id: row?.topic_id || topic.topic_id,
      source_id: source.source_id, title: source.title, url: source.url };
  }
  if (row) {
    row.source_ids = [...new Set([...(row.source_ids || []), ...uniqueSources.map(source => source.source_id)])].slice(-16);
    row.source_identities = [...new Set([...(row.source_identities || []), ...uniqueSources.map(source => source.identity)])].slice(-16);
    row.observation_notes = uniqueSources.map(source => ({ ...source, retrieved_at: at }));
    // A summary is a provider report, not validated Tiro evidence or causal proof.
    row.reported_findings = uniqueSources.map(source => source.summary).filter(Boolean).join("\n").slice(0, 2400);
    row.last_evidence_delta = { new_sources: newSources, changed_summaries: newSummaries,
      semantic_novelty_established: false };
  }
  backlog.source_usage = Object.fromEntries(Object.entries(backlog.source_usage)
    .sort((a, b) => b[1].last_used_at.localeCompare(a[1].last_used_at)).slice(0, 600));
  return { new_sources: newSources, changed_summaries: newSummaries };
}

export function selectInspirationSources(backlog, sources, limit = 4) {
  return discoverySources(sources).sort((a, b) =>
    String(backlog.source_usage?.[a.identity]?.last_used_at || "").localeCompare(String(backlog.source_usage?.[b.identity]?.last_used_at || "")))
    .slice(0, limit);
}

export function cachedInspirationSources(backlog, { maxAgeHours = 720, nowMs = Date.now(), limit = 4 } = {}) {
  const usage = Object.values(backlog.source_usage || {});
  const candidates = [];
  // Only reuse source observations, never strategy outcomes or known_findings.
  for (const topic of backlog.topics || []) {
    for (const note of topic.observation_notes || []) {
      const source = usage.find(row => row.source_id === note.source_id) || {};
      const at = Date.parse(note.retrieved_at || topic.last_searched_at || "");
      if (!Number.isFinite(at) || at > nowMs || nowMs - at > maxAgeHours * 3600000) continue;
      if (!text(note.summary) || !/^https?:\/\//i.test(note.url || source.url || "")) continue;
      candidates.push({ ...source, ...note, url: note.url || source.url, title: note.title || source.title });
    }
  }
  // discoverySources bounds each call to four; normalize separately so rotation
  // can consider every cached observation before applying the final limit.
  const unique = new Map();
  for (const candidate of candidates) {
    const source = discoverySources([candidate])[0];
    if (source && !unique.has(source.identity)) unique.set(source.identity, source);
  }
  return [...unique.values()].sort((a, b) =>
    String(backlog.source_usage?.[a.identity]?.last_used_at || "").localeCompare(String(backlog.source_usage?.[b.identity]?.last_used_at || ""))
      || a.identity.localeCompare(b.identity)).slice(0, limit);
}
