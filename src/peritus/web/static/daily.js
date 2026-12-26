"use strict";
function collectionSummary(data) {
  const at = Date.parse(data.as_of), expiry = Date.parse(data.expires_at);
  const all = Array.isArray(data.days) ? data.days : [];
  const parts = Number.isFinite(at) ? new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date(at)) : [];
  const part = type => parts.find(item => item.type === type)?.value;
  const date = parts.length ? `${part('year')}-${part('month')}-${part('day')}` : '';
  const previous = date ? new Date(Date.parse(date+'T00:00:00Z')-86400000).toISOString().slice(0,10) : '';
  const today = all.find(day => day.date === date), yesterday = all.find(day => day.date === previous);
  const latest = [...all].sort((a,b) => b.date.localeCompare(a.date)).find(day => day.last_observation);
  const seen = latest?.last_observation, resource = latest?.resources || {};
  const fresh = (stamp,limit) => Number.isFinite(Date.parse(stamp)) && at-Date.parse(stamp) >= -5000 && at-Date.parse(stamp) <= limit*1000;
  const resourceFresh = fresh(resource.last_at,150);
  const metrics = resourceFresh ? resource.extrema || {} : {};
  const available = data.available === true && Number.isFinite(at) && expiry > at && !!seen && fresh(seen.observed_at,150);
  const services = seen?.services || [], capture = services.find(service => service.name === 'snapshot_collector');
  const lastSuccess = latest?.last_actual_success;
  const collecting = available && capture?.state === 'observing' && fresh(capture.updated_at,150) && fresh(lastSuccess,180);
  const checks = new Set(seen?.checks_failed || []);
  const background = new Set(['monitor_overdue_verifications','chain_receipts_exhausted','rpc_allowance','monitor_rpc']);
  const historical = new Set(['monitor_unrecovered_gaps']);
  const actions = [], groups = new Set();
  function add(group,priority,title,impact,next) {
    if (!groups.has(group)) {groups.add(group);actions.push({group,priority,title,impact,next});}
  }
  const known = {
    monitor_clock:['clock',0,'Collection timing needs attention','Clock checks could not establish reliable timing.','Restore clock synchronization and inspect the affected interval.'],
    monitor_disk:['disk',1,'Disk reserve is low','Collection has reached its protected free-space floor.','Stop optional work and review verified-cache retention.'],
    monitor_snapshot_collector:['capture',0,'Minute capture needs attention','The capture service is paused, stale or unavailable.','Inspect the collector and its latest recorded error.'],
    monitor_collector:['capture',0,'Collection service needs attention','Its scheduled heartbeat is missing or unhealthy.','Inspect the collector; preserve all existing evidence.'],
    monitor_memory:['memory',2,'Available memory is low','Resource pressure could interrupt collection.','Stop optional compute and inspect memory use.'],
    monitor_archive:['archive',2,'Archive checks need attention','Recent verified delivery has not been confirmed.','Inspect the archive task and its last result.'],
    monitor_overdue_archives:['archive',2,'Evidence is waiting for archive','Closed files have waited more than five minutes.','Restore archive delivery; retain unverified local files.'],
    monitor_backup:['backup',2,'Backup verification needs attention','A recent verified backup is missing or stale.','Inspect the scheduled backup and its verification result.'],
    monitor_unit_backup_service:['backup-unit',2,'backup.service failed','The scheduled database backup unit did not complete successfully.','Inspect backup.service journals and restore a verified backup.'],
    monitor_collection_integrity:['audit',3,'Scheduled integrity check needs attention','The last audit is missing, stale or failed.','Inspect the scheduled audit; do not infer usable history.'],
    monitor_snapshot_minutes:['recent',4,'Recent capture has missing minutes','Capture has gaps within the latest settled hour.','Review the missing interval and confirm capture continues.'],
    monitor_systemd:['checks',2,'Service checks are unavailable','Restart, limit and failure observations are missing.','Restore the local supervised service check.']
  };
  if (available) {
    for (const code of checks) {
      if (known[code]) add(...known[code]);
      else if (!background.has(code) && !historical.has(code)) add('checks',3,'A scheduled check needs attention','An active operational check has not passed.','Inspect its latest result in technical evidence.');
    }
    if (!collecting && !groups.has('capture')) add('capture',0,'Current minute capture is not confirmed','A fresh successful minute and observing service are required.','Inspect the collector and confirm a new successful minute.');
    if (!resourceFresh) add('resources',2,'Current resource readings are unavailable','Disk and memory safety cannot be inferred from earlier samples.','Restore the scheduled resource check.');
    const floor = seen?.headroom?.disk_reserve_bytes;
    if (Number.isFinite(metrics.disk_free?.current) && Number.isFinite(floor) && metrics.disk_free.current < floor)
      add('disk',1,'Disk reserve is low','Free space is below the protected floor.','Stop optional work and review verified-cache retention.');
    const capacity = data.capacity;
    if (capacity && fresh(capacity.recorded_at,86400) && Number.isFinite(capacity.headroom_above_floor_before_further_db_backups) && capacity.headroom_above_floor_before_further_db_backups < 2*1073741824)
      add('capacity',5,'Multiweek storage needs review','The measured eight-day cache projection leaves limited reserve for database and backups.','Review growth and retention before enabling optional work.');
    for (const incident of today?.incidents || []) {
      if (incident.resolved_at || background.has(incident.code) || historical.has(incident.code) || incident.code.startsWith('monitor_')) continue;
      if (incident.code === 'archive_failure') add('archive',2,'Archive delivery needs attention','The archive task reported an unresolved delivery or retention problem.','Inspect its last result; keep unverified files.');
      else if (incident.severity === 'critical') add('incident',3,incident.summary,'An unresolved critical incident needs review.',incident.action);
    }
  }
  actions.sort((a,b) => a.priority-b.priority);
  const recoveries = day => (day?.incidents || []).filter(incident => {
    const within = value => Date.parse(value) >= Date.parse(day.begins_at) && Date.parse(value) < Date.parse(day.ends_at);
    return within(incident.resolved_at) || (incident.events || []).some(event => event.message === 'Issue resolved.' && within(event.created_at));
  }).length;
  const notes = [];
  if (!today) notes.push('Today’s summary is awaiting its first scheduled check.');
  if (today?.missing_minutes || yesterday?.missing_minutes) notes.push('Historical missing minutes remain recorded in the day totals.');
  if (today) notes.push(`Today (Shanghai): ${today.recorded_unrecovered_gaps ?? 'unknown'} unresolved gap records overlap this day. Historical gap warnings remain separate from current capture.`);
  const verifier=services.find(service=>service.name==='chain_verifier');
  if (verifier && !verifier.stale && fresh(verifier.updated_at,90)) {
    const receipt=verifier.details;
    if (verifier.state==='paused') notes.push('Receipt fetching is quota-paused; counters are unavailable until a fresh verification pass. The UTC allowance reset is shown in technical evidence.');
    else if (receipt && Number.isInteger(receipt.fetch_queue)) notes.push(`Receipts: ${receipt.fetch_queue} pending fetch; ${receipt.retained_unverified} retained for review; ${receipt.exhausted_without_receipt} exhausted without a receipt. Exhausted attempts stay closed.`);
    else notes.push('Detailed receipt queues unavailable.');
  } else notes.push('Current receipt queue status unavailable.');
  if ([...checks].some(code=>historical.has(code))) notes.push('Historical gaps alone do not stop research. Check Research for admission status.');
  const needsReview = data.state === 'degraded' || actions.length > 0;
  return {available,collecting,today,yesterday,lastSuccess,seen,resource,metrics,recoveries,
    title:!available ? 'Collection status unavailable' : checks.has('monitor_clock') ? 'Collection timing needs attention'
      : collecting ? 'Collection is running' : 'Collection needs attention',
    label:!available ? 'UNAVAILABLE' : !collecting || checks.has('monitor_clock') ? 'CHECK NOW' : needsReview ? 'NEEDS REVIEW' : 'WORKING',
    tone:!available ? 'unavailable' : actions.some(action => action.priority <= 1) ? 'critical' : needsReview || !collecting ? 'warning' : 'healthy',
    actions:actions.slice(0,3),context:notes.join(' ')};
}
(() => {
  const root = document.querySelector('#collection-daily');
  if (!root) return;
  const state = document.querySelector('#collection-daily-state');
  const freshness = document.querySelector('#collection-daily-freshness');
  const days = document.querySelector('#collection-daily-days');
  const verdict = document.querySelector('#collection-daily-verdict');
  const actions = document.querySelector('#collection-daily-actions');
  const metrics = document.querySelector('#collection-daily-metrics');
  const comparison = document.querySelector('#collection-daily-comparison');
  const safeguards = document.querySelector('#collection-daily-checks');
  const context = document.querySelector('#collection-daily-context');
  let deadline = 0;
  const node = (tag, text, cls) => {
    const result = document.createElement(tag); result.textContent = text;
    if (cls) result.className = cls;
    return result;
  };
  const time = value => value ? new Date(value).toLocaleString('en-GB', {timeZone:'Asia/Shanghai',hour12:false}) + ' CST' : 'unavailable';
  const number = value => value === null || value === undefined ? 'unknown' : String(value);
  const gib = value => value === null || value === undefined ? 'unknown' : (value / 1073741824).toFixed(2) + ' GiB';
  const friendlyTime = value => Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('en-GB',
    {timeZone:'Asia/Shanghai',day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',hour12:false}) : 'unknown';
  function unavailable(reason) {
    deadline = 0; state.textContent = 'UNAVAILABLE'; state.className = 'badge warning';
    root.dataset.state = 'unavailable';state.dataset.tone = 'unavailable';verdict.textContent = 'Collection status unavailable';
    safeguards.replaceChildren(node('span','Archive, backup and audit checks unavailable.','safeguard'));
    actions.replaceChildren(node('p','Next action: restore the scheduled checks or retry the dashboard connection.','daily-next'));
    metrics.replaceChildren(node('p','Current metrics unavailable. Previous observations remain in technical evidence.','daily-context'));
    context.textContent='Day totals below are the last retained observations, not current health.';
    freshness.textContent = reason + ' Retained observations are historical.';
  }
  function primary(data) {
    const model = collectionSummary(data);
    verdict.textContent = model.title;root.dataset.state = model.tone;
    const backgroundOnly = model.available && model.collecting && model.tone==='warning' && !model.actions.length;
    state.textContent = backgroundOnly ? 'BACKGROUND WARNINGS' : model.label;state.className = model.tone === 'healthy' ? 'badge' : 'badge warning';
    state.dataset.tone = model.tone === 'critical' ? 'danger' : model.tone;
    actions.replaceChildren();metrics.replaceChildren();comparison.replaceChildren();
    for (const action of model.actions) {
      const row = node('article','','daily-action');
      row.dataset.priority = action.priority;
      const evidence = node('details');evidence.append(node('summary','Why this matters'),node('p',action.impact));
      row.append(node('strong',action.title),node('p',action.next),evidence);actions.append(row);
    }
    if (!model.actions.length) actions.append(node('p',model.available
      ? model.tone==='warning' ? 'Past gaps or overdue checks remain on record.' : 'No collection action needed.' : 'Next action: restore the scheduled checks.','daily-next'));
    const current = model.metrics, floor = model.seen?.headroom?.disk_reserve_bytes;
    const card = (label,value,detail) => {
      const item = node('article','','daily-metric');item.append(node('span',label),node('strong',value),node('small',detail));metrics.append(item);
    };
    const clock = Number.isFinite(Date.parse(model.lastSuccess)) ? new Date(model.lastSuccess).toLocaleTimeString('en-GB',
      {timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false}) : 'Unknown';
    card('Latest successful minute',clock,model.collecting ? 'Capture is observing' : 'Fresh capture not confirmed');
    card('Disk free',gib(current.disk_free?.current),`${gib(floor)} protected reserve`);
    card('RAM available',gib(current.memory_available?.current),`${gib(current.memory_total?.current)} total`);
    card('CPU busy',Number.isFinite(current.cpu_busy_percent?.current) ? current.cpu_busy_percent.current.toFixed(1)+'%' : 'Unknown','Latest observed interval');
    const totals = node('div','','daily-comparison');
    for (const [label,day] of [['Today · provisional',model.today],['Yesterday',model.yesterday]]) {
      const row=node('article','','day-summary'),heading=node('div','','day-summary-heading');
      heading.append(node('h3',label),node('span',day ? day.date.slice(5).replace('-','/')+' · Shanghai' : 'Shanghai day'));
      const count=node('p');count.append(node('strong',day ? `${day.successful_minutes} / ${day.expected_minutes}` : 'Awaiting check'),node('span',' minutes captured'));
      row.dataset.tone = day?.missing_minutes > 0 ? 'warning' : 'neutral';
      row.append(heading,count,node('small',day ? `${day.missing_minutes} missing · ${model.recoveries(day)} recovered incidents` : 'No daily total available'));totals.append(row);
    }
    comparison.append(totals);
    const archive = model.seen?.services?.find(service => service.name === 'archive');
    const backup = model.seen?.services?.find(service => service.name === 'backup');
    const audit = model.today?.audit;
    const auditAge = Date.parse(data.as_of)-Date.parse(audit?.status?.updated_at);
    const auditCurrent = auditAge >= -5000 && auditAge <= 300000;
    const auditRecorded = auditCurrent && ['ready','waiting'].includes(audit?.status?.state);
    const auditProblems = (audit?.integrity_failures || 0) + (audit?.unusable || 0);
    safeguards.replaceChildren();
    for (const [label,value,tone] of [
      ['Archives',archive?.state === 'healthy' && !archive.stale ? 'Current' : 'Check needed',archive?.state === 'healthy' && !archive.stale ? 'healthy' : 'warning'],
      ['Backup',backup?.state === 'archived' && !backup.stale ? 'Verified' : 'Check needed',backup?.state === 'archived' && !backup.stale ? 'healthy' : 'warning'],
      ['Native audit',!auditCurrent ? 'Unavailable' : auditRecorded && !auditProblems ? `${Math.max(0,model.today.successful_minutes-audit.observed_current_auditor_rounds)} awaiting checks` : 'Check needed',!auditCurrent ? 'unavailable' : auditRecorded && !auditProblems ? 'info' : 'warning'],
    ]) {
      const item=node('span','','safeguard');item.dataset.tone=tone;item.append(node('span',label),node('strong',value));safeguards.append(item);
    }
    context.textContent=model.context;
    freshness.textContent=`Checked ${friendlyTime(data.generated_at)} · Shanghai time`;
    return model;
  }
  const details = document.querySelector('#collection-daily-details');
  let latest = null;
  function renderDetails(data) {
    const expanded = new Set([...days.querySelectorAll('details[open]')].map(item => item.dataset.date));
    days.replaceChildren();
    if (data.capacity) {
      const c=data.capacity;
      days.append(node('p',`Storage capacity measured ${time(c.observed_at)}: ${gib(c.artifact_bytes_per_day_at_measured_hour)} artifacts per day; ${number(c.minimum_cache_days)} protected cache days. Projection leaves ${gib(c.headroom_above_floor_before_further_db_backups)} above the ${gib(c.protected_disk_floor_bytes)} disk floor before further database/backup growth. Future capacity is not guaranteed.`, 'prose'));
    }
    if (data.supervised_24h) {
      const period=data.supervised_24h;
      days.append(node('p', `Supervised 24-hour observation: ${period.state} · ${time(period.begins_at)} → ${time(period.ends_at)}. Missing collection minutes ${number(period.missing_minutes)}; resource minute samples ${number(period.resource_sample_minutes)}. ${period.note}`, 'prose'));
    }
    const ordered = [...data.days].sort((a,b) => b.date.localeCompare(a.date));
    if (ordered.length > 1 && !ordered[0].calendar_complete && ordered[1].calendar_complete) [ordered[0],ordered[1]] = [ordered[1],ordered[0]];
    for (const day of ordered) {
      const article = node('details', '', 'daily-evidence-day');article.dataset.date=day.date;article.open=expanded.has(day.date);
      article.append(node('summary', `${day.date} · ${day.calendar_complete ? 'complete calendar day' : 'provisional'}`),
        node('p', `${day.successful_minutes}/${day.expected_minutes} settled minute rounds · ${day.missing_minutes} missing minutes · last actual success ${time(day.last_actual_success)}. Counts settled through ${time(day.settled_until)}; generated ${time(day.generated_at)}.`));
      for (const gap of day.missing_intervals) article.append(node('p', `Missing ${gap.minutes} minutes: ${time(gap.begins_at)} → ${time(gap.ends_at)}`, 'muted'));
      if (day.missing_interval_count > day.missing_intervals.length) article.append(node('p', `${day.missing_interval_count} missing intervals; first 24 shown.`, 'muted'));
      const audit = day.audit;
      const auditAge = Date.parse(data.as_of) - Date.parse(audit.status?.updated_at);
      article.append(node('p', `Native audit: ${auditAge >= -5000 && auditAge <= 300000 ? audit.status.state : 'stale / unavailable'}, checked ${time(audit.status?.updated_at)} · ${audit.observed_current_auditor_rounds} rounds observed by the current auditor, ${day.successful_minutes-audit.observed_current_auditor_rounds} awaiting current audit; ${audit.passed} passed / ${audit.unusable} unusable / ${audit.integrity_failures} integrity failures. This is not research-day acceptance.`),
        node('p', `Archives: ${day.archives.verified}/${day.archives.artifacts} day artifacts verified; ${day.archives.current_overdue} currently overdue. Unverified receipts total ${day.verification.pending}, including ${day.verification.exhausted} exhausted attempts (overlapping counts). Unresolved gap records overlapping this Shanghai day: ${day.recorded_unrecovered_gaps}.`));
      const resource = day.resources;
      const metrics = resource.extrema || {};
      article.append(node('p', `Resource coverage: ${number(resource.observed_minutes)}/${number(resource.expected_minutes)} minute samples, ${number(resource.missing_sample_minutes)} unsampled. Last sample ${time(resource.last_at)}. Unsampled intervals and extrema are unknown.`),
        node('p', `Disk free ${gib(metrics.disk_free?.current)} / total ${gib(metrics.disk_total?.current)}; observed free low/high ${gib(metrics.disk_free?.low)} / ${gib(metrics.disk_free?.high)}. RAM available ${gib(metrics.memory_available?.current)}, low/high ${gib(metrics.memory_available?.low)} / ${gib(metrics.memory_available?.high)}.`),
        node('p', `CPU busy interval average ${number(metrics.cpu_busy_percent?.current)}%, observed high ${number(metrics.cpu_busy_percent?.high)}%; load ${number(metrics.load_1?.current)}, observed high ${number(metrics.load_1?.high)} on ${number(metrics.cpu_count?.current)} CPUs. Database ${gib(day.database_bytes)}. Observed disk use change ${gib(resource.disk_used_change_bytes)}; unobserved growth is unknown.`));
      for (const [unit, pressure] of Object.entries(resource.service_pressure || {})) article.append(node('p', `${unit}: observed results ${pressure.observed_results.join(', ')}; observed restart high ${number(pressure.high.NRestarts)}, memory peak high ${number(pressure.high.MemoryPeak)} bytes. First/last failure observed ${time(pressure.first_failure_observed_at)} / ${time(pressure.last_failure_observed_at)}.`, 'muted'));
      const seen = day.last_observation;
      if (seen) {
        article.append(node('p', `Observed mode: research ${seen.expected_mode.research}; execution ${seen.expected_mode.execution}, capital ${seen.expected_mode.capital}. Optional baseline: ${seen.expected_mode.optional_baseline}. Observation ${time(seen.observed_at)}; local monitor ${seen.monitor_state}.`));
        const daily = day.quota.daily;
        article.append(node('p', `RPC quota observed ${time(day.quota.as_of)} (UTC day ${day.quota.day}): ${daily.calls || 0}/${seen.quota_limits.rpc_daily_limit} daily, ${day.quota.monthly_calls}/${seen.quota_limits.rpc_monthly_limit} monthly. Background ${daily.background_calls || 0}/${seen.quota_limits.verification_daily_limit}; reconciliation ${daily.reconciliation_calls || 0}/${seen.quota_limits.reconciliation_daily_limit}.`));
        for (const service of seen.services) {
          if (service.name === 'collection_monitor') continue;
          article.append(node('p', `${service.name}: ${service.stale ? 'STALE / UNAVAILABLE · last state ' : ''}${service.state} · ${service.summary} · checked ${time(service.updated_at)}`, 'muted'));
          if (service.name === 'backup_restore' && service.details) article.append(node('p', `Actual isolated restore: observed ${time(service.details.observed_at)}, database ${service.details.destination_database || 'unknown'}, exit ${number(service.details.restore_exit_code)}; source SHA256 ${service.details.source_sha256 || 'unknown'}. Production restored over: ${String(service.details.production_database_written ?? 'unknown')}.`, 'muted'));
        }
        const systemd = seen.systemd;
        article.append(node('p', `Supervised service sample: ${time(systemd.observed_at)}. Missing unit observations are unknown.`, 'muted'));
        for (const unit of systemd.units) article.append(node('p', `${unit.Id}: ${unit.LoadState}/${unit.ActiveState}/${unit.SubState}, ${unit.UnitFileState || 'unit enablement unknown'}; result ${unit.Result || 'unknown'}, restarts ${unit.NRestarts || 'unknown'}, memory peak ${unit.MemoryPeak || 'unknown'} bytes / limit ${unit.MemoryMax || 'unknown'}; CPU time ${unit.CPUUsageNSec || 'unknown'} ns.`, 'muted'));
      } else article.append(node('p', 'No supervised resource/service observation was retained for this day.', 'muted'));
      article.append(node('h4', `Incidents observed: at least ${day.incident_count_at_least}`));
      for (const incident of day.incidents) {
        article.append(node('p', `${incident.severity}: ${incident.summary} · ${incident.resolved_at ? 'recovered ' + time(incident.resolved_at) : 'unresolved at generation'}. First ${time(incident.first_seen)}, last ${time(incident.last_seen)}; ${incident.attempts} checks/attempts. Duration ${incident.affected_duration_seconds === null ? 'unknown' : incident.affected_duration_seconds + ' seconds'}. Next action: ${incident.action}`));
        for (const event of incident.events) article.append(node('p', `${time(event.created_at)} · ${event.message}`, 'muted'));
      }
      if (day.incidents_truncated) article.append(node('p', 'Incident history is bounded: first 50 incidents and 20 events per incident shown.', 'muted'));
      days.append(article);
    }
  }
  details.addEventListener('toggle', () => { if (details.open && latest) renderDetails(latest); });
  function render(data) {
    latest = data;
    const model = primary(data);
    if (details.open) renderDetails(data);
    if (!model.available) { unavailable('Current monitor or daily checks are missing, stale or failed.'); return; }
    const remaining = Date.parse(data.expires_at) - Date.parse(data.as_of);
    if (!Number.isFinite(remaining) || remaining <= 0) { unavailable('Checks have expired.'); return; }
    deadline = performance.now() + remaining;
  }
  async function refresh() {
    try {
      const response = await fetch('/api/collection-summary', {cache:'no-store',signal:AbortSignal.timeout(7000)});
      if (response.status === 401) { location.assign('/login'); return; }
      if (!response.ok) throw new Error('unavailable');
      render(await response.json());
    } catch { unavailable('Summary refresh failed.'); }
    finally { window.setTimeout(refresh,15000); }
  }
  window.setInterval(() => { if (deadline && performance.now() >= deadline) unavailable('Persisted checks have expired.'); },1000);
  refresh();
})();
