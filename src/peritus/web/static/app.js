"use strict";
const connection = document.querySelector("#connection");
const updated = document.querySelector("#updated");
function showTime(value) {
  updated.dateTime = value;
  updated.textContent = new Date(value).toLocaleString("en-GB", {timeZone:"Asia/Shanghai",hour12:false}) + " CST";
}
showTime(updated.dateTime);
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function renderDailySummary(summary) {
  const panel = document.querySelector('#daily-summary');
  if (!panel) return;
  panel.querySelector('#daily-summary-content').hidden = !summary;
  panel.querySelector('#daily-summary-unavailable').hidden = Boolean(summary);
  panel.querySelector('#daily-summary-period').textContent = summary?.period_label ?? '';
  if (!summary) return;
  // The feed is capped at five. Never present a truncated count as the total.
  if (panel.querySelector('#screen-count')) {
    const screens=summary.research.filter(event=>event.label==='Factor screen completed').length;
    const limited=summary.research.length>=5;
    panel.querySelector('#screen-count').textContent=(limited ? '≥ ' : '')+screens;
    panel.querySelector('#screen-count-note').textContent=limited ? 'In the latest 5 events' : 'Completed screens';
  }
  for (const count of panel.querySelectorAll('[data-summary-count]')) {
    count.textContent = summary.counts[count.dataset.summaryCount].toLocaleString('en-GB');
  }
  for (const key of ['research', 'operations']) {
    const list = panel.querySelector(`#daily-summary-${key}`);
    const entries = summary[key];
    list.hidden = !entries.length;
    panel.querySelector(`#daily-summary-${key}-empty`).hidden = Boolean(entries.length);
    // Preserve focus on report links while polling unchanged activity.
    const receipt = JSON.stringify(entries);
    if (list.dataset.entries === receipt) continue;
    list.dataset.entries = receipt;
    list.replaceChildren(...entries.map(event => {
      const row = element('li');
      const body = element('div');
      const title = event.run_id ? element('a', event.label, 'quiet-link') : element('span', event.label);
      if (event.run_id) title.href = `/research/${encodeURIComponent(event.run_id)}`;
      body.append(title);
      if (event.detail) body.append(element('small', event.detail));
      const time = element('time', event.time_label);
      time.dateTime = event.at;
      row.append(body, time);
      return row;
    }));
  }
}
const dailyReview = document.querySelector('#daily-review');
const routineIssueCodes = new Set(dailyReview?.dataset.routineCodes.split(' '));
const reviewClock = new Intl.DateTimeFormat('en-GB', {
  timeZone:'Asia/Shanghai', dateStyle:'medium', timeStyle:'short', hourCycle:'h23',
});
function reviewTime(value) {
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? reviewClock.format(timestamp) : 'Unknown';
}
let dailyHandoff = '';
function renderDailyReview(data) {
  if (!dailyReview) return;
  // Warning forms of these checks have their own retry/reset or scheduling path.
  // Keep critical escalations and open incidents that call for manual review.
  const issues = data?.issues?.filter(issue => !issue.resolved_at &&
    (issue.severity === 'critical' || !routineIssueCodes.has(issue.code)));
  const hasIssues = Boolean(issues?.length);
  const status = dailyReview.querySelector('#daily-review-status');
  const text = dailyReview.querySelector('#daily-review-text');
  const feedback = dailyReview.querySelector('#daily-review-feedback');
  dailyReview.querySelector('#daily-review-copy').hidden = !hasIssues;
  dailyReview.querySelector('#daily-review-details').hidden = !hasIssues;
  dailyReview.querySelector('#daily-review-toggle').textContent = `View ${issues?.length ?? 0} open ${issues?.length === 1 ? 'issue' : 'issues'}`;
  status.hidden = hasIssues;
  if (!hasIssues) {
    status.textContent = issues ? 'No open issues need operator review.' : 'Issue status unavailable.';
    dailyHandoff = '';
    feedback.hidden = true;
    text.hidden = true;
    text.value = '';
    return;
  }
  dailyHandoff = [
    'Investigate these open Peritus issues and make scoped repairs supported by current evidence. Preserve existing capture and recorded attempts.',
    `Dashboard snapshot · ${reviewTime(data.as_of)} Shanghai time`,
    ...issues.map((issue, index) => [
      `${index + 1}. ${issue.summary} [${issue.severity}, ${issue.code}]`,
      `   Recorded next step · ${issue.action}`,
      `   First seen · ${reviewTime(issue.first_seen)} | Last observed · ${reviewTime(issue.last_seen)} | Recorded checks/attempts · ${issue.attempts}`,
    ].join('\n')),
  ].join('\n\n');
  const list = dailyReview.querySelector('#daily-review-list');
  const receipt = JSON.stringify(issues.map(({code,severity,summary,action}) => [code,severity,summary,action]));
  if (list.dataset.entries === receipt) return;
  list.dataset.entries = receipt;
  feedback.hidden = true;
  text.hidden = true;
  text.value = '';
  list.replaceChildren(...issues.map(issue => {
    const row = element('li');
    const body = element('div');
    body.append(element('strong', issue.summary), element('small', issue.action));
    const severity = element('span', issue.severity, 'badge');
    severity.dataset.tone = issue.severity === 'critical' ? 'danger' : 'warning';
    row.append(body, severity);
    return row;
  }));
}
dailyReview?.querySelector('#daily-review-copy').addEventListener('click', async () => {
  if (!dailyHandoff) return;
  const text = dailyReview.querySelector('#daily-review-text');
  const feedback = dailyReview.querySelector('#daily-review-feedback');
  try {
    await navigator.clipboard.writeText(dailyHandoff);
    if (!dailyHandoff) return;
    text.hidden = true;
    feedback.textContent = 'Copied. Paste into Codex.';
  } catch {
    if (!dailyHandoff) return;
    text.value = dailyHandoff;
    text.hidden = false;
    text.focus();
    text.select();
    feedback.textContent = 'Copy the selected text and paste it into Codex.';
  }
  feedback.hidden = false;
});
let cleanupDeadline = 0;
function renderCleanup(services) {
  const target = document.querySelector('#cleanup-status');
  if (!target) return;
  target.replaceChildren();
  const limits = {market:7200,backups:129600,research:129600,scratch:129600,temporary:129600};
  const labels = {market:'Market cache',backups:'Local backups',research:'Research bulk files',scratch:'Test scratch and caches',temporary:'Interrupted downloads'};
  const gib = value => Number.isFinite(value) ? (value/1073741824).toFixed(2)+' GiB' : 'unknown';
  for (const [scope,maximum] of Object.entries(limits)) {
    const service = services?.find(row => row.name === 'cleanup_'+scope), details = service?.details;
    const age = (Date.now()-Date.parse(details?.last_success_at))/1000;
    const available = Number.isFinite(age) && age >= -5 && age <= maximum;
    const row = element('article',undefined,'service'), body = element('div');
    const checked = available ? new Date(details.last_success_at).toLocaleString('en-GB',{timeZone:'Asia/Shanghai',hour12:false})+' CST' : 'unavailable';
    const counts = service?.state === 'healthy' ? details : details?.last_successful_removal;
    body.append(element('h3',labels[scope]),element('p',`Last successful check: ${checked}. Last completed removal: ${counts?.files_removed ?? 'unknown'} files, ${gib(counts?.bytes_reclaimed)}.`));
    if (details) {
      body.append(element('small',`Disk free ${gib(details.disk_free_bytes)}; protected reserve ${gib(details.disk_floor_bytes)}. Skipped/protected: ${Object.entries(details.skipped || {}).map(([key,value])=>key.replaceAll('_',' ')+': '+value).join('; ') || 'none recorded'}.`));
      if (details.error_type) body.append(element('p',`Cleanup failed (${details.error_type}); inspect the scheduled job.`));
    }
    row.append(body,element('span',!available ? 'UNAVAILABLE' : service.state.toUpperCase(),!available || !['healthy','waiting'].includes(service.state) ? 'badge warning' : 'badge'));
    target.append(row);
  }
  cleanupDeadline = performance.now()+150000;
}
window.setInterval?.(() => {
  if (cleanupDeadline && performance.now() >= cleanupDeadline) {
    cleanupDeadline = 0;
    const target = document.querySelector('#cleanup-status');
    if (target) target.replaceChildren(element('p','Cleanup checks unavailable. Restore the dashboard connection.'));
  }
},1000);
function renderEvidence(data) {
  const stages = document.querySelector('#evidence-stages');
  if (stages && data.lifecycle) {
    stages.replaceChildren();
    for (const item of data.lifecycle) {
      const description = element('div');
      description.append(element('h3', item.state.replaceAll('_', ' ')), element('p', item.reason.replaceAll('_', ' ')),
        element('small', `${item.batch_id ?? 'No registered batch'} · Research ${item.research_paused ? 'paused' : 'enabled'}`));
      const row = element('article', undefined, 'service'); row.append(description); stages.append(row);
    }
  }
  const records = data.published?.records;
  const count = document.querySelector('#qualification-count');
  if (count && records) count.textContent = `${data.published.qualified} QUALIFIED ASSESSMENTS · ${data.published.release_eligible} RELEASE RECORDS`;
  for (const kind of ['qualification', 'release']) {
    const target = document.querySelector(`#${kind}-records`);
    if (!target || !records) continue;
    target.replaceChildren();
    for (const item of records[kind]) {
      const description = element('div');
      description.append(element('h3', kind === 'release' ? `Release proposal ${item.id}` : item.outcome.replaceAll('_', ' ')),
        element('p', kind === 'release' ? 'Separate activation and capital authorization required.'
          : `${[...item.missing_reasons, ...item.failed_reasons].join(', ').replaceAll('_', ' ') || 'Original assessment recorded'}. ${item.missing_reason_count} missing / ${item.failed_reason_count} failed reasons; up to 32 of each shown.`));
      const link = element('a', kind === 'release' ? 'Exact original release manifest ↗' : 'Original qualification report ↗');
      link.href = `/published/${kind}/${item.id}/report.json`;
      description.append(link, element('small', `Book ${item.book_id ?? item.id} · source ${item.source_hash} · configuration ${item.config_hash} · document ${item.original_hash}`));
      const row = element('article', undefined, 'service'); row.append(description); target.append(row);
    }
    if (!records[kind].length) target.append(element('p', kind === 'release'
      ? 'No eligible release manifest is published. Qualification and an immutable release are required before activation can be considered.'
      : 'No original qualification assessment is published.', 'empty'));
  }
  if (!data.pnl) return;
  const history = data.pnl.historical, book = data.pnl.shadow;
  for (const [id, item] of [['historical-pnl', history], ['shadow-pnl', book]]) {
    const target = document.querySelector(`#${id}`);
    if (target) target.textContent = item ? `${item.metrics.modeled_net_pnl_account ?? '—'} ${item.metrics.account_currency ?? 'unavailable currency'}` : '—';
  }
  const historical = document.querySelector('#historical-evidence');
  if (historical) {
    historical.replaceChildren();
    if (history) {
      const metrics = history.metrics;
      historical.append(element('p', `Stored ${history.as_of} · ${history.outcome.replaceAll('_', ' ')} · source ${history.source_hash}`, 'muted prose'));
      const link = element('a', 'Original development report ↗'); link.href = `/research/${history.id}`; historical.append(link);
      historical.append(element('p', `Maximum drawdown ${metrics.maximum_drawdown_bps ?? 'unavailable'} bps · ${metrics.retained_positions ?? 'unavailable'} retained positions. Recorded costs in ${metrics.account_currency ?? 'unavailable currency'}: ${JSON.stringify(metrics.costs_account ?? {})}`, 'muted prose'));
      if (history.curve) {
        const curve = history.curve, figure = element('figure', undefined, 'equity-curve');
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('viewBox', '-5 -5 610 110'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Recorded daily closing liquidation NAV');
        const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline'); line.setAttribute('points', curve.points); svg.append(line);
        figure.append(svg, element('figcaption', `${curve.first_date} → ${curve.last_date} · daily closing NAV range ${curve.minimum} → ${curve.maximum} ${metrics.account_currency ?? 'unavailable currency'}`)); historical.append(figure);
      }
      const daily = metrics.daily ?? [];
      if (daily.length) {
        const scroll = element('div', undefined, 'table-scroll'), table = element('table', undefined, 'study-table');
        table.append(element('caption', `Recorded daily closing liquidation NAV · ${metrics.account_currency ?? 'unavailable currency'} · first ${daily.length} of ${metrics.daily_points_total} points`));
        const header = element('tr'); for (const title of ['UTC date', 'Closing NAV', 'Daily change']) header.append(element('th', title));
        const head = element('thead'); head.append(header); const body = element('tbody');
        for (const point of daily) {
          const row = element('tr'); for (const field of ['utc_date', 'closing_nav_account', 'change_account']) row.append(element('td', point[field] ?? 'unavailable')); body.append(row);
        }
        table.append(head, body); scroll.append(table); historical.append(scroll);
      } else historical.append(element('p', 'No daily equity series was stored in this original report.', 'empty'));
    } else historical.append(element('p', 'No completed development replay is available in the recent published evidence. Missing results are unavailable, rather than zero profit.', 'empty'));
  }
  const shadow = document.querySelector('#shadow-evidence');
  if (shadow) {
    shadow.replaceChildren();
    if (book) {
      const coverage = book.coverage, wallet = book.wallet_sol;
      shadow.append(element('p', `Book ${book.id} · original accounting as of ${book.as_of} · UTC window ${book.begins_at} → ${book.ends_at}`, 'muted prose'),
        element('p', `${coverage.recorded_decisions ?? 'unavailable'} / ${coverage.expected_decisions ?? 'unavailable'} decisions · ${book.missing_decision_count ?? 'unavailable'} missing · ${coverage.coverage_complete ? 'complete' : 'incomplete'} coverage · fixture events ${coverage.fixture_events ?? 'unavailable'}`, 'muted prose'),
        element('p', `Conservative NAV ${wallet.nav ?? 'unavailable'} SOL · cash ${wallet.cash ?? 'unavailable'} · reserved ${wallet.reserved ?? 'unavailable'} · net flows ${wallet.net_flows ?? 'unavailable'} · maximum drawdown ${book.metrics.maximum_drawdown_bps ?? 'unavailable'} bps`, 'muted prose'),
        element('p', `Recorded costs in lamports: network ${book.costs_lamports.network ?? 'unavailable'}, friction ${book.costs_lamports.friction ?? 'unavailable'}. No daily equity series was stored. ${book.metrics.retained_positions ?? 'unavailable'} retained positions; at most five shown.`, 'muted prose'));
      for (const position of book.positions) shadow.append(element('p', `${position.mint ?? 'unavailable mint'} · raw units ${position.base_units ?? 'unavailable'} · mark ${position.mark_state ?? 'unavailable'} / ${position.mark_lamports ?? 'unavailable'} lamports · exit ${position.exit_reason ?? 'unavailable'} · attempts ${position.exit_attempts ?? 'unavailable'}`, 'muted prose'));
      shadow.append(element('p', `Gate: ${book.numeric_gate.outcome ?? 'unavailable'}. ${[...book.insufficient_reasons, ...book.failed_reasons].join(', ').replaceAll('_', ' ')}`, 'muted prose'));
      const link = element('a', 'Original shadow report ↗'); link.href = `/published/shadow/${book.id}/report.json`; shadow.append(link,
        element('p', `Report ${book.original_hash} · source ${book.source_hash} · head ${book.head_hash}. Later protection exits cannot rewrite this original period result.`, 'muted prose'));
    } else shadow.append(element('p', 'No shadow book has an original published report. Active sealed periods expose no financial results.', 'empty'));
  }
}
function renderDiscovery(data) {
  const summary = document.querySelector('#discovery-summary');
  const queue = document.querySelector('#discovery-opportunities');
  if (!summary || !queue) return;
  const discovery = data.research_discovery;
  queue.replaceChildren();
  if (!discovery) {
    summary.textContent = 'Research queue status unavailable.';
    document.querySelector('#discovery-state').textContent = 'UNAVAILABLE';
    document.querySelector('#discovery-blockers').textContent = 'Waiting for a current authenticated status update.';
    return;
  }
  document.querySelector('#discovery-state').textContent = !discovery.guards_intact ? 'REVIEW REQUIRED'
    : !discovery.enabled ? 'PAUSED' : discovery.readiness_blockers.length ? 'WAITING' : 'ENABLED';
  summary.textContent = `${discovery.exploration_pending} new-hypothesis and ${discovery.improvement_pending} improvement opportunities pending; ${discovery.blocked} need evidence or data review. Next preference: ${discovery.preferred_purpose}. Original jobs waiting or running: ${discovery.original_jobs}.`;
  const reasons = [...discovery.readiness_blockers, ...(discovery.worker_waiting_reason ? [discovery.worker_waiting_reason] : [])];
  document.querySelector('#discovery-blockers').textContent = reasons.length ? reasons.join(', ').replaceAll('_', ' ')
    : discovery.enabled ? 'Current source, audited data and collection gates pass. Original unfinished work keeps priority.' : 'Research remains paused until deliberate operator enablement.';
  for (const item of discovery.recent) {
    const description = element('div');
    description.append(element('h3', `${item.feature.replaceAll('_', ' ')} · ${item.purpose}`),
      element('p', item.state.replaceAll('_', ' ') + (item.reason ? ` · ${item.reason.replaceAll('_', ' ')}` : '')),
      element('small', `${item.created_display} · opportunity ${item.proposal_id}${item.job_id ? ' · Original job ' + item.job_id : ''}`));
    if (item.run_id) {
      const link = element('a', 'Original development evidence ↗'); link.href = '/research/' + encodeURIComponent(item.run_id);description.append(link);
    }
    const row = element('article', undefined, 'service');row.append(description);queue.append(row);
  }
  if (!discovery.recent.length) queue.append(element('p', 'No grounded opportunities recorded for this source. Collection-only operation continues independently.', 'empty'));
}
function renderExecution(value) {
  const view = document.querySelector('#execution-view');
  if (!view) return;
  view.replaceChildren();
  const state = document.querySelector('#execution-view-state');
  state.textContent = value ? 'STORED OBSERVATIONS' : 'UNAVAILABLE';
  if (!value) { view.append(element('p', 'Execution evidence is unavailable.', 'muted prose')); return; }
  const authority = value.authority;
  view.append(element('p', `Mode ${authority.mode.replaceAll('_',' ')} · authorized ${authority.capital_lamports} lamports · control revision ${authority.revision}.`, 'prose'),
    element('p', `Wallet ${authority.wallet || 'not configured'} · release ${authority.release_id || 'none activated'}.`, 'muted prose'),
    element('p', `Owner-approved ceiling ${authority.approved_maximum_capital_lamports ?? 'unavailable'} lamports · ${value.nonterminal_intents} nonterminal intents. Snapshot ${value.as_of}.`, 'muted prose'));
  const form = document.querySelector('#execution-control-form');
  if (form) view.append(element('p', authority.engineering_hash === form.elements.engineering_hash.value
    ? 'Owner-approved source matches this application.' : 'This application source needs separate root review before activation.', 'muted prose'));
  view.append(element('p', value.monitor
    ? `Local monitoring ${value.monitor.state}, observed ${value.monitor.updated_at}; funded notification delivery ${value.monitor.funded_delivery_witnessed === true ? 'witnessed at that check' : 'unavailable or incomplete'}. Independent outage/recovery acceptance remains separate.`
    : 'Monitoring evidence unavailable; local collection health alone cannot authorize funded entries.', 'muted prose'));
  const wallet = value.wallet;
  if (wallet?.projection_present) {
    view.append(element('p', `Wallet observed ${wallet.observed_at || 'unavailable'} · history ${wallet.history_complete ? 'complete at observation' : 'incomplete'} · reconciliation ${wallet.reconciliation_required ? 'required' : 'not required at observation'}. Pending ${wallet.pending_count}; held positions ${wallet.position_count}.`, 'prose'),
      element('p', `Native wallet balance ${wallet.native_wallet_lamports ?? 'unknown'} lamports; recorded realized P&L ${wallet.realized_pnl_lamports ?? 'unknown'}; network fees ${wallet.network_fees_lamports ?? 'unknown'}. Held value and executable marks remain separate.`, 'muted prose'));
    for (const position of wallet.positions) view.append(element('p', `${position.mint} · ${position.units} raw units · retained basis ${position.basis_known ? position.basis_lamports : 'unknown'} lamports · release ${position.release_id || 'unknown'}`, 'muted prose'));
    if (wallet.position_count > wallet.positions.length) view.append(element('p', 'At most ten held positions shown; the original book retains the full inventory.', 'muted prose'));
  } else view.append(element('p', 'Original wallet projection unavailable; balance and history are unknown.', 'muted prose'));
  const risk = value.risk;
  if (risk?.projection_present) {
    const loss = risk.drawdown_fraction;
    view.append(element('p', `Risk observed ${risk.observed_at || 'unavailable'} · recorded NAV ${risk.nav_lamports ?? 'unknown'} lamports · original drawdown loss ${loss?.loss_units ?? 'unknown'} / peak ${loss?.peak_units ?? 'unknown'}. Stops: ${(risk.latched_reasons || []).join(', ').replaceAll('_',' ') || 'none recorded'}.`, 'prose'),
      element('p', `Lifetime drawdown loss ${risk.lifetime_maximum_drawdown_fraction?.loss_units ?? 'unknown'} / peak ${risk.lifetime_maximum_drawdown_fraction?.peak_units ?? 'unknown'}; clearance sequence ${risk.clearance_sequence ?? 'unknown'}. Stale or unavailable marks are reassessed before admission.`, 'muted prose'));
  } else view.append(element('p', 'Original risk projection unavailable; no stop or drawdown clearance is inferred.', 'muted prose'));
  if (value.daily) view.append(element('p', `Recorded daily eligibility ${value.daily.recorded_eligible ? 'eligible at assessment' : 'ineligible'} for the interval ending ${value.daily.ends_at}. Actual activation rederives current original eligibility.`, 'muted prose'));
  else view.append(element('p', 'No original daily revalidation assessment is recorded for the activated release.', 'muted prose'));
}
function showCapture(data) {
  const ring=document.querySelector('#capture-fill');
  if (!ring) return;
  const report=data?.services?.find(s=>s.name==='collection_monitor');
  const count=report?.details?.health?.snapshot_minutes;
  const known=report && !report.stale && ['healthy','degraded'].includes(report.state)
    && Number.isInteger(count) && count>=0 && count<=60;
  ring.setAttribute('stroke-dasharray',(known ? count : 0)+' 60');
  ring.dataset.tone=known && count<60 ? 'warning' : 'healthy';
  document.querySelector('#capture-minutes').textContent=known ? count : '—';
}
async function refresh() {
  try {
    const counts = document.querySelector('#service-health')?.open;
    const response = await fetch(counts ? "/api/status" : "/api/status?counts=false", {cache:"no-store",signal:AbortSignal.timeout(7000)});
    if (response.status === 401) { location.assign("/login"); return; }
    if (!response.ok) throw new Error("unavailable");
    const data = await response.json();
    showCapture(data);
    renderDailySummary(data.published?.daily_activity);
    renderDailyReview(data);
    renderCleanup(data.services);
    window.PeritusWorkspace?.render(data);
    renderEvidence(data);
    renderDiscovery(data);
    renderExecution(data.execution);
    window.PeritusExecution?.status(data.execution);
    const executionLabel = document.querySelector('#execution-mode-label');
    if (executionLabel) executionLabel.textContent = 'Execution ' + data.control.execution_mode.replaceAll('_',' ');
    if (executionLabel) executionLabel.dataset.tone = data.control.execution_mode === 'disabled' ? 'neutral' : 'info';
    const capitalLabel = document.querySelector('#execution-capital-label');
    if (capitalLabel) capitalLabel.textContent = `Authorized capital: ${data.control.authorized_capital} lamports. Current release, wallet and risk gates remain required.`;
    for (const node of document.querySelectorAll("[data-count]"))
      node.textContent = data.counts?.[node.dataset.count] ?? (counts ? 'Unavailable' : '—');
    for (const node of document.querySelectorAll("[data-spend]")) node.textContent = Number(data.spend[node.dataset.spend]).toFixed(4);
    const controls = data.research_control;
    const roundStatus = document.querySelector('#research-round-status');
    if (roundStatus && data.research_round) {
      const round = data.research_round;
      const families = (round.families || []).map(family => `Reviewed family: ${family.used} of ${family.maximum_trials} reserved.`).join(' ');
      roundStatus.textContent = round.program_id ? `Budgeted exploration: ${round.used} counted configurations in this program; ${round.lifetime_counted_configurations} across permanent history. Existing spend, compute and queue limits apply. Every comparison and failure remains recorded.` : `Shared research round: ${round.used} of ${round.maximum_trials} counted configurations reserved across families. Screens, failures and mandatory references count. ${families} ${round.round_id ? 'A new round requires genuinely new audited development dates; exhaustion never resets this allowance.' : 'No round declared yet.'}`;
    }
    const searchStatus = document.querySelector('#research-search-status');
    if (searchStatus && data.research_search) {
      const search = data.research_search;
      const searchPolicy = search.billing_policy === 'operator_request_quota'
        ? `Maximum depth ${search.max_depth}. Operator authorized the request quota without a billing ceiling. Reported token costs are recorded in CNY; USD costs remain unknown.`
        : search.charge_contract_reviewed ? 'Reviewed charge contract available.' : 'Search is unavailable under the current deployment or billing policy.';
      searchStatus.textContent = `S3-pro research search: ${search.quota.used} of 2 provider requests used for ${search.quota.day} (Asia/Shanghai), including retries and uncertain submissions. Resets ${search.quota.resets_at}. ${searchPolicy} Saved reports can be reused without another request.`;
    }
    const researchState = document.querySelector("#research-control-state");
    if (researchState && controls) {
      researchState.textContent = controls.enabled ? "ENABLED" : "PAUSED";
      document.querySelector("#research-control-blockers").textContent = controls.blockers.length
        ? controls.blockers.join(", ").replaceAll("_", " ")
        : "Engineering source, collection protection and fourteen audited dates pass the research enablement checks.";
      document.querySelector("#research-control-revision").textContent = controls.revision;
      document.querySelector("#research-source-state").textContent = controls.approved_source_hash === controls.runtime_source_hash
        ? "Source approved" : "Exact runtime source needs owner approval";
      // Keep the form's original revision/request identity. Polling cannot turn
      // an old operator decision into approval of a newly installed source.
      const form = document.querySelector("#research-control-form");
      const changed = form.elements.revision.value !== String(controls.revision)
        || form.elements.source_hash.value !== controls.runtime_source_hash;
      document.querySelector("#enable-research").disabled = changed || !controls.can_enable;
      document.querySelector("#pause-research").disabled = changed || !controls.can_pause;
    }
    const readiness = data.data_readiness;
    const readinessState = document.querySelector("#data-readiness-state");
    if (readinessState && readiness) {
      readinessState.textContent = readiness.stale ? "STALE" : readiness.state.toUpperCase();
      document.querySelector("#accepted-dates").textContent = "Accepted full UTC dates: " + (readiness.accepted_dates.join(", ") || "None verified yet") + ".";
      document.querySelector("#development-dates").textContent = `14-day development data gate: ${readiness.development_data_ready ? "ready" : "waiting"}. Research requires passing engineering and operational gates plus deliberate operator enablement.`;
      const historyException = document.querySelector("#history-exception");
      if (historyException) historyException.textContent = data.research_program
        ? 'Historical development and OOS use the same data quality standard: all 1,440 minute snapshots per UTC day must pass native checks and have verified archives; closed global discovery outages may total up to 14 minutes 24 seconds per day. Original gaps remain recorded. Older frozen tests keep their rules and results; financial and future live shadow gates still apply.'
        : readiness.history_exception
        ? `Exploratory history exception: ${readiness.history_exception.first_date} through ${readiness.history_exception.last_date} UTC. Discovery gaps remain unresolved; complete-history acceptance and strategy qualification are unchanged. ${readiness.history_exception.version === 'audited_good_days_v3' ? `14 audited days selected. Excluded UTC dates: ${Object.keys(readiness.history_exception.excluded_dates).join(', ')}. Real time gaps remain; this scope is exploratory only.` : readiness.history_exception.version === 'near_complete_discovery_v2' ? 'Rolling recent windows require complete audited snapshots and at least 99% discovery connection coverage per day.' : 'Future dates require normal coverage.'}`
        : "";
      document.querySelector("#audit-identity").textContent = "Audit " + (readiness.auditor_hash || "unavailable");
      const coverage = document.querySelector("#coverage-days");
      coverage.replaceChildren();
      for (const day of readiness.days) coverage.append(element("p", `${day.date} · ${day.rounds}/1440 rounds · ${day.audited} audited · ${day.missing_minutes} missing · archive ${day.archive_verified ? "verified" : "pending"} · ${(day.development_blockers || day.blockers).join(", ").replaceAll("_", " ") || "accepted"}`, "muted prose"));
      if (!readiness.days.length) coverage.append(element("p", "No coverage audit has reported yet.", "empty"));
      const monitor = data.services.find(service => service.name === "collection_monitor");
      const queue = monitor?.details?.health?.verification_backlog;
      const breakdown = document.querySelector("#verification-backlog");
      if (breakdown) {
        const current = queue && !monitor.stale && ["healthy", "degraded"].includes(monitor.state);
        const age = queue?.fetchable ? ` (oldest ${Math.floor(queue.oldest_fetchable_seconds / 60)} min)` : "";
        breakdown.textContent = current
          ? `Overdue verifications · ${queue.fetchable} awaiting fetch${age} · ${queue.retained} linked for review · ${queue.exhausted} exhausted without a linked receipt · ${queue.missing_signature} missing a signature.`
          : "Verification breakdown is unavailable or stale.";
      }
      const headroom = monitor?.details?.headroom;
      document.querySelector("#collection-headroom").textContent = headroom && !monitor.stale
        ? `RPC calls remaining: ${headroom.rpc_daily_remaining} today / ${headroom.rpc_monthly_remaining} this month. Disk: ${(headroom.disk_free_bytes / 1073741824).toFixed(1)} GiB free, ${(headroom.disk_reserve_bytes / 1073741824).toFixed(1)} GiB protected. UTC clock: ${headroom.clock_synchronized ? "synchronized" : "unavailable"}. Last recorded archived backup: ${headroom.backup_updated_at || "unavailable"}.`
        : "Resource, quota and backup headroom are unavailable or stale.";
    }
    const services = document.querySelector("#services");
    if (services) {
      services.replaceChildren();
      for (const service of data.services) {
        const row = element("article", undefined, "service");
        const description = element("div");
        description.append(element("h3", service.name), element("p", service.summary));
        if (service.name === 'collector' && service.details?.error_category) {
          const d=service.details;
          description.append(element('p',`Connection: ${d.error_category.replaceAll('_',' ')}${d.http_status ? ` · HTTP ${d.http_status}` : ''}. Origin unconfirmed. Next permitted retry: ${d.next_retry_at ? new Date(d.next_retry_at).toLocaleString() : 'automatically'}. Independent capture and bounded reconciliation continue; missing minute states remain missing.`));
        }
        row.append(description, element("span", service.stale ? "STALE" : service.state.toUpperCase(), service.stale ? "badge warning" : "badge"));
        services.append(row);
      }
    }
    const issues = document.querySelector("#issues");
    if (issues) {
      issues.replaceChildren();
      for (const issue of data.issues) {
        const row = element("article", undefined, "issue");
        const description = element("div");
        description.append(element("h3", issue.summary), element("p", issue.action), element("small", `${issue.attempts} recovery/check attempts`));
        row.append(element("span", issue.severity.toUpperCase(), "tag"), description);
        issues.append(row);
      }
      if (!data.issues.length) issues.append(element("p", "No open issues reported.", "empty"));
    }
    const runs = document.querySelector("#research-runs");
    if (runs) {
      runs.replaceChildren();
      for (const run of data.research_runs) {
        const row = element("article", undefined, "service");
        const description = element("div");
        const title = element("h3");
        const link = element("a", run.search_family.replaceAll("_", " ") + " ↗");
        link.href = "/research/" + run.id; title.append(link);
        const resultText = !run.summary_available ? 'Summary unavailable' : run.kind === "replay_study"
          ? `${run.summary.study?.case_count ?? 0} comparison/stress cases`
          : run.kind === "portfolio_replay"
          ? `${run.summary.replay?.counts?.round_trips ?? 0} modeled round trips`
          : `${run.summary.screen?.complete_decisions ?? 0} complete horizon decisions`;
        description.append(title, element("p", `${resultText} · ${run.summary.data?.rounds ?? 0} audited sampling rounds`), element("small", run.dates_display + " · " + run.id));
        row.append(description, element("span", (run.outcome ?? run.state).replaceAll("_", " ").toUpperCase(), run.outcome === "insufficient_evidence" || run.state === "technical_failure" ? "badge warning" : "badge"));
        runs.append(row);
      }
      if (!data.research_runs.length) runs.append(element("p", "No recorded research runs yet.", "empty"));
    }
    const ideas = document.querySelector("#strategy-ideas");
    const calendar = document.querySelector("#research-calendar");
    if (calendar) {
      calendar.replaceChildren();
      for (const batch of data.strategy_library.batches) {
        const validation = batch.validation_begins_at ? `validation ${batch.validation_begins_at.slice(0,10)} → ${batch.validation_end.slice(0,10)}` : "validation awaits prospective freeze";
        const shadow = batch.holdout_end ? `shadow ends ${batch.holdout_end.slice(0,10)}` : "shadow awaits completed calibration";
        calendar.append(element("p", `UTC development ${batch.starts_at.slice(0,10)} → ${batch.development_end.slice(0,10)} · ${validation} · ${shadow}. ${batch.program_id ? "Program " + batch.program_id + " · batch" : batch.calendar_version === "fixed_v1" ? "Historical fixed plan" : "Prospective calendar"} ${batch.id}${batch.validation_frozen_at ? " · validation frozen " + batch.validation_frozen_at : ""}`, "muted prose"));
      }
      if (!data.strategy_library.batches.length) calendar.append(element("p", "The first research registration creates its development plan.", "empty"));
    }
    if (ideas) {
      ideas.replaceChildren();
      for (const idea of data.strategy_library.ideas) {
        const row = element("article", undefined, "service");
        const description = element("div");
        description.append(element("h3", idea.title), element("p", idea.mechanism), element("small", `${idea.feature_family} · ${idea.id}`));
        row.append(description, element("span", "PERMANENT", "badge")); ideas.append(row);
      }
      if (!data.strategy_library.ideas.length) ideas.append(element("p", "No ideas registered yet.", "empty"));
    }
    const activity = document.querySelector("#recent-activity");
    if (activity) {
      activity.replaceChildren();
      for (const event of data.activity) {
        const row = element("article", undefined, "service");
        const description = element("div");
        description.append(element("h3", event.service), element("p", event.message));
        row.append(description, element("span", event.importance.toUpperCase(), "badge")); activity.append(row);
      }
    }
    showTime(data.as_of);
    window.PeritusWorkspace?.availability(true);
    connection.textContent = "CONNECTED";
    connection.className = "badge";
  } catch {
    showCapture(null);
    renderDailySummary(null);
    renderDailyReview(null);
    renderCleanup([]);
    window.PeritusWorkspace?.availability(false);
    const executionState = document.querySelector('#execution-view-state');
    if (executionState) executionState.textContent = 'STALE / UNAVAILABLE';
    renderDiscovery({});
    connection.textContent = "UNAVAILABLE · RETRYING";
    connection.className = "badge unavailable";
    for (const button of document.querySelectorAll("#research-control-form button")) button.disabled = true;
  } finally {
    window.setTimeout(refresh, 5000);
  }
}
refresh();
