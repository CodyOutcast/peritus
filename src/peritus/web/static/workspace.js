"use strict";
(() => {
  const $ = selector => document.querySelector(selector);
  const node = (tag, text, cls) => {
    const result = document.createElement(tag);
    if (text !== undefined && text !== null) result.textContent = String(text);
    if (cls) result.className = cls;
    return result;
  };
  const words = value => String(value ?? 'unavailable').replaceAll('_', ' ');
  const firstSentence = value => String(value || '').split(/(?<=[.!?])\s/)[0];
  const shown = value => value === null || value === undefined ? '—' : String(value);
  const time = value => Number.isFinite(Date.parse(value)) ? new Intl.DateTimeFormat('en-GB', {
    timeZone:'Asia/Shanghai',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,
  }).format(new Date(value)) + ' CST' : 'Time unavailable';
  const text = (selector, value) => { const target = $(selector); if (target) target.textContent = value; };
  const amount = value => value === null || value === undefined ? '—' : String(value).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
  const valueTone = value => value === null || value === undefined ? 'value-unavailable' : Number(value) > 0 ? 'value-positive' : Number(value) < 0 ? 'value-negative' : '';
  const stateTone = state => state === 'active' ? 'healthy' : ['qualified','release_proposed'].includes(state) ? 'info' : state === 'technical_failure' ? 'warning' : 'neutral';
  const statistic = (value, places) => {
    if (value === null || value === undefined) return '—';
    const numeric=Number(value);if (!Number.isFinite(numeric)) return shown(value);
    const rounded=numeric.toFixed(places);
    return Number(rounded) === numeric ? amount(rounded) : '≈ '+rounded;
  };
  function definitions(target, values) {
    target.replaceChildren();
    for (const [label, value] of values) target.append(node('dt', label), node('dd', shown(value)));
  }
  function table(headers, caption) {
    const result = node('table', undefined, 'study-table operator-table');
    result.append(node('caption', caption));
    const head = node('thead'), row = node('tr');
    for (const header of headers) { const cell = node('th', header); cell.scope = 'col'; row.append(cell); }
    head.append(row); const body = node('tbody'); result.append(head, body); return {result, body};
  }
  function detail(label, values, identity) {
    const result = node('details', undefined, 'row-details');
    if (identity) result.dataset.identity = identity;
    result.append(node('summary', label));
    const grid = node('dl', undefined, 'definition-grid'); definitions(grid, values); result.append(grid); return result;
  }
  function link(href, label) { const result = node('a', label, 'quiet-link'); result.href = href; return result; }
  const protection = account => account.stops.length ? 'Risk stop: ' + account.stops.map(words).join(', ')
    : !account.risk_available ? 'Wallet & risk evidence unavailable. No protection readiness is inferred.'
    : account.risk_reconciliation_required !== false ? 'Risk reconciliation required. Review the original wallet and protection observations.'
    : !account.accounting_complete ? 'Reconciliation or complete history required. Realized P&L is unavailable.'
    : 'Original accounting recorded. Marks and all financial gates are checked again before an action.';
  function researchNow(data) {
    const {research_control:control,research_progress:progress,research_diagnostics:work}=data;
    const watch=data.services?.find(s=>s.name==='research_progress_monitor');
    const service=data.services?.find(s=>s.name==='research_job');
    const worker=work?.worker;
    const watchedAt=Date.parse(watch?.updated_at);
    const age=Date.parse(data.as_of)-watchedAt;
    const cautions=(progress?.failed_checks || []).map(check=>check.summary);
    function view(title,detail,tone='info') {return {title,detail,tone,cautions};}
    if (control?.enabled===false) return view('Research paused','Collection runs independently.','neutral');
    if (!control?.enabled || !Array.isArray(control.blockers)) return view('Research status unavailable','Waiting for the next check.','unavailable');
    if (control.blockers.length) return view('Research blocked',control.blockers.map(words).join(' · '),'danger');
    if (progress?.state==='research_status_unavailable') return view('Data readiness unavailable','Waiting for fresh audited development data.','unavailable');
    if (!(age>=0 && age<=150000) || watch.stale || watch.state==='unavailable')
      return view('Progress unavailable','The research monitor is missing or stale.','unavailable');
    const reason=watch.details?.reason;
    if (watch.details?.recovery_failed) cautions.push('Scheduled input recovery needs attention.');
    if (watch.state==='stalled') {
      if (reason==='decision_allowance_exhausted')
        return view('Planning stopped','All eight decisions were used without a new experiment. Review the last task and remaining drafts.','danger');
      if (['duplicate_screen_exhaustion','unchanged_reused_calculation','existing_evidence_reused'].includes(reason))
        return view('Planning stopped','The proposed calculation already has evidence. No distinct experiment is queued.','danger');
      if (reason==='original_technical_attempts_exhausted')
        return view('Planning stopped','The proposed calculation has used its technical attempts. Review the original job failure.','danger');
      if (reason==='model_operation_terminal')
        return view('Planning stopped','The model operation ended without a usable response. Review the last planner task.','danger');
      if (reason==='scoped_context_exceeds_decision_bound')
        return view('Planning stopped','The evidence exceeded the decision input limit. Review the last planner task.','danger');
      return view('Research stalled',words(reason),'danger');
    }
    if (watch.state==='planning') return view('Planning an experiment','The planner is evaluating a research question.','healthy');
    const job=worker?.job_id;
    const match=job && data.research_discovery?.recent?.find(row=>row.job_id===job);
    const context=[match?.feature && words(match.feature),job && 'Job '+job.slice(0,8),
      job && worker.attempt>0 && 'Attempt '+worker.attempt+' of 2'].filter(Boolean).join(' · ');
    const freshWorker=progress?.worker_fresh && job && !service?.stale && service?.details?.job_id===job;
    if (freshWorker && worker.state==='waiting' && worker.reason==='native_capture_audit_active')
      return view('Waiting for the data audit',context);
    if (watch.state==='recovering') {
      const action=reason==='original_input_cache_unavailable' ? 'Waiting for verified inputs'
        : reason==='original_result_publication_headroom_unavailable' ? 'Waiting for space to publish' : 'Waiting for disk space';
      return view(action,context || words(reason),'warning');
    }
    if (watch.state==='waiting') {
      if (reason==='fresh_worker_heartbeat_unavailable') return view('Worker update overdue','Waiting for a fresh heartbeat.','warning');
      if (reason==='provider_retry_deadline') return view('Waiting for the provider','The planner will retry at the scheduled time.');
      if (reason==='research_admission_blocked') return view('Rechecking admission','Waiting for the next monitor check.');
      return view('Research waiting',words(reason),'warning');
    }
    if (watch.state==='working' && freshWorker && ['checking','running'].includes(service.state)) {
      const action=service.details.kind==='packet_verification' ? 'Verifying inputs'
        : service.details.stage==='job_input' || service.state==='checking' ? 'Preparing inputs'
        : service.details.kind==='factor_screen' ? 'Screening a strategy' : 'Backtest running';
      return view(action,context,'healthy');
    }
    if (watch.state==='queued') return reason==='proposal_waiting_for_admission'
      ? view('Proposal queued','Waiting for the serial worker.') : view('Waiting for the worker',freshWorker && context || 'An admitted job is in the queue.');
    if (watch.state==='working' || !progress?.worker_fresh)
      return view('Worker status unavailable','Waiting for a fresh worker check.','unavailable');
    if (watch.state==='idle') return view('Research idle','No eligible work at the last check.','neutral');
    return view('Progress unavailable','Waiting for the next monitor check.','unavailable');
  }
  function showProgress(data) {
    const title=$('#pipeline-state');
    if (!title) return;
    const state=researchNow(data);
    if (title.textContent!==state.title) title.textContent=state.title;
    title.dataset.tone=state.tone;
    text('#pipeline-summary',state.detail);
    const badge=$('#admission-state');
    const blockers=data.research_control?.blockers;
    badge.textContent=data.research_control?.enabled===false ? 'Paused' : blockers?.length ? 'Blocked'
      : state.tone==='unavailable' || !Array.isArray(blockers) ? 'Check status'
      : state.tone==='danger' || state.cautions.length ? 'Needs review' : 'Gates clear';
    badge.dataset.tone=badge.textContent==='Gates clear' ? 'healthy' : state.tone==='danger' ? 'danger'
      : state.cautions.length ? 'warning' : 'neutral';
    const list=$('#live-blockers');
    list.hidden=!state.cautions.length;
    list.replaceChildren(...state.cautions.map(value=>node('li',value)));
  }

  // Only the program's public date assignments determine the two samples.
  function sampleCalendar(data) {
    const section=$('#sample-calendar');
    if (!section) return;
    const p=data.research_program, audit=data.data_readiness, days=audit?.days;
    section.hidden=!p || audit?.stale || !days?.length;
    if (section.hidden) return;
    const grid=$('#sample-days'), info=$('#sample-day-info');
    const dev=new Set(p.development_dates), test=new Set(p.validation_dates_ready);
    const records=days.map(day=>{
      const use=dev.has(day.date) ? 'development' : test.has(day.date) ? 'test' : 'other';
      const label={development:'Development',test:'Protected test',other:'Outside sample'}[use];
      return {date:day.date,use,detail:day.date+' · '+label+' · '+(day.audited?.toLocaleString('en-GB') ?? '—')+' / 1,440 audited · Archive '+(day.archive_verified?'verified':'unconfirmed')};
    });
    const key=JSON.stringify(records);
    if (grid.dataset.key===key) return;
    grid.dataset.key=key;
    const selected=grid.querySelector('[aria-pressed="true"]')?.dataset.date;
    const focused=grid.contains(document.activeElement) && document.activeElement.dataset.date;
    const buttons=records.map(({date,use,detail})=>{
      const button=node('button',date.slice(-2));
      button.type='button';button.dataset.use=use;button.dataset.date=date;
      button.setAttribute('aria-label',detail);button.title=detail;
      button.addEventListener('click',()=>{
        for (const other of grid.children) other.setAttribute('aria-pressed',String(other===button));
        info.textContent=detail;
      });
      return button;
    });
    grid.replaceChildren(...buttons);
    const current=buttons.find(b=>b.dataset.date===selected)||buttons.at(-1);
    current.click();
    if (focused) (buttons.find(b=>b.dataset.date===focused)||current).focus({preventScroll:true});
  }

  function showResearchDiagnostics(work) {
    if (!work || !$('#research-supervision')) return;
    text('#research-watchdog',work.watchdog_line);
    text('#research-last-planner',work.planner_line);
    text('#research-current-worker',work.worker_line);
    text('#research-cache-reclaimed',work.cache_line);
    text('#pipeline-previous-program',work.previous_program_line);
    text('#research-failure-count',`(${work.failure_count})`);
    text('#research-held-count',`(${work.held.length})`);
    $('#research-failure-empty').hidden=work.failures.length>0;
    $('#research-failure-table').hidden=work.failures.length===0;
    $('#research-failure-limit').hidden=work.failure_count<=50;
    const failures=work.failures.map(job=>{
      const row=node('tr'),heading=node('th',`${words(job.feature)} · ${words(job.kind)}`);
      heading.scope='row';
      heading.append(node('br'),node('small',job.id));
      if (job.run_id) heading.append(node('br'),link('/research/'+encodeURIComponent(job.run_id),'Run evidence'));
      row.append(heading,...[job.created_display,job.finished_display,`${job.attempt} / 2`,job.reason_display].map(value=>node('td',value)));
      return row;
    });
    $('#research-failures').replaceChildren(...failures);
    const held=work.held.map(item=>{
      const row=node('article',null,'service'),description=node('div');
      description.append(node('h3',`${words(item.feature)} · ${words(item.state)}`),node('p',item.hold_display),
        node('small',[item.created_display,item.updated_display && 'updated '+item.updated_display,item.proposal_id].filter(Boolean).join(' · ')));
      if (item.run_id) description.append(node('br'),link('/research/'+encodeURIComponent(item.run_id),'Original development evidence'));
      row.append(description);
      return row;
    });
    $('#research-held').replaceChildren(...(held.length ? held :
      [node('p','No blocked or review-required opportunities in the current scope.','section-note')]));
  }
  let model = null, range = 'all', visiblePoints = [], selectedIndex = -1, available = true;
  let strategyKey = '', accountKey = '', planKey = '', strategyPage = 0;
  const pageSize = 8;
  function researchPlan(plan) {
    const target=$('#research-agenda-content');if(!target || !plan || plan.plan_hash===planKey)return;
    planKey=plan.plan_hash;target.replaceChildren(node('p',plan.capacity_kind==='existing_spend_and_compute_limits' ? 'Exploration continues within existing spending and compute limits. Each complete experiment may contain up to 10 counted configurations; comparisons count together. All prior attempts remain recorded.' : plan.remaining_configurations===0 ? 'No configuration slots remain in this round. Further tests await another eligible data window.' : `Choose a faithful unanswered question within ${shown(plan.remaining_configurations)} remaining configurations. Comparisons count together.`,'prose'));
    for(const question of plan.questions || []) target.append(node('p',`${question.question} · ${words(question.state)} · minimum ${question.minimum_counted_configurations} configurations · ${words(question.qualification_path)}`,'prose'));
    for(const lesson of plan.lessons || []) {
      const row=node('p',`${words(lesson.disposition)} · ${lesson.next_action} Sample detail: ${words(lesson.sample?.detail_state)}. `,'prose');
      const candidate=lesson.observed_diagnostics?.books?.candidate;
      if (candidate) {
        const d=candidate.maximum_drawdown_fraction,dd=d?.peak_units>0 ? (100*d.loss_units/d.peak_units).toFixed(2)+'%' : 'unknown';
        row.append(node('span',` Modeled candidate: ${shown(candidate.modeled_net_pnl_account)} ${candidate.account_currency || ''} net · SQN ${shown(candidate.sqn)} · drawdown ${dd} · ${shown(candidate.utc_trade_days)} active UTC trade days. `));
      }
      if(lesson.run_id)row.append(link('/research/'+encodeURIComponent(lesson.run_id),'Original result →'));
      target.append(row);
    }
  }
  function strategies(items) {
    const target = $('#strategy-table'); if (!target) return;
    const focused = target.contains(document.activeElement);
    if (focused) return; // Preserve an active evidence inspection during polling.
    const open = new Set([...target.querySelectorAll('details[open]')].map(item => item.dataset.identity));
    const query = $('#strategy-search').value.trim().toLowerCase(), filter = $('#strategy-filter').value;
    const filtered = items.filter(item => {
      const match = `${item.title} ${item.registry_title || ''} ${item.role || ''} ${item.family} ${item.config_hash} ${item.id}`.toLowerCase().includes(query);
      const state = filter === 'all' || filter === 'active' && item.status === 'active'
        || filter === 'release' && ['qualified','release_proposed'].includes(item.status)
        || filter === 'research' && ['research_only','legacy_research'].includes(item.status)
        || filter === 'attention' && ['untested','technical_failure'].includes(item.status);
      return match && state;
    });
    strategyPage = Math.min(strategyPage,Math.max(0,Math.ceil(filtered.length/pageSize)-1));
    const start = strategyPage*pageSize, visible = filtered.slice(start,start+pageSize);
    text('#strategy-count', `${model?.strategy_total==null ? '' : model.strategy_total+' registered · '}${items.length} loaded`);
    text('#strategy-filter-count', `${filtered.length} matching configurations · latest loaded records, active champion first`);
    text('#strategy-page', filtered.length ? `${start+1}–${start+visible.length} of ${filtered.length}` : 'No results');
    if ($('#strategy-previous')) $('#strategy-previous').disabled=strategyPage===0;
    if ($('#strategy-next')) $('#strategy-next').disabled=start+pageSize>=filtered.length;
    target.replaceChildren();
    if (!filtered.length) { target.append(node('p', items.length ? 'No matching configurations. Try another name or evidence state.' : 'No configurations registered. Research begins after source approval, accepted data and deliberate enablement.', 'empty-state compact-empty')); return; }
    const {result, body} = table(['Strategy / inspect','Evidence','Net P&L · SOL','SQN','Trades','Max DD'], 'Published development statistics · individual modeled books');
    for (const item of visible) {
      const row = node('tr'), name = node('td');
      const inspect = detail(item.title, [
        ['Research question',item.hypothesis_id],['Experiment',item.experiment_id],['Book',words(item.role || 'candidate')],
        ['Original registry label',item.registry_title],['Evidence',item.evidence_reason],
        ['Original job',item.job_id],['Job error',item.job_error],['Attempts',item.job_attempt],
        ['Family', words(item.family)], ['Configuration', item.config_hash], ['Variant', item.id],
        ['Published source', item.source_hash], ['Qualification', item.qualification_outcome],
        ['Exact published net P&L',item.net_pnl === null || item.net_pnl === undefined ? null : `${item.net_pnl} ${item.currency ?? ''}`],
        ['Exact published SQN',item.sqn],['Published trades',item.trades],['Published max drawdown · bps',item.drawdown_bps],
      ], item.id);
      inspect.open = open.has(item.id);
      const config = node('pre', JSON.stringify(item.config, null, 2), 'configuration');
      const frozen = node('details'); frozen.append(node('summary', 'Frozen parameters'), config); inspect.append(frozen);
      if (item.costs && Object.keys(item.costs).length) {
        const costs = node('details'); costs.append(node('summary', 'Original recorded costs'), node('pre', JSON.stringify(item.costs, null, 2))); inspect.append(costs);
      }
      if (item.edge_diagnostic) {
        const edge=item.edge_diagnostic, candidate=edge.roles?.candidate;
        const diagnostics=detail('Independent cost-aware edge diagnostic',[
          ['Portfolio study support',edge.screen_supports_portfolio_study ? 'Supported for matching study only' : 'Not supported'],
          ['Observed net return (dependent opportunity labels)',candidate?.observed_net_return==null ? null : `${(100*candidate.observed_net_return).toFixed(2)}%`],
          ['Complete net return',candidate?.complete_net_return==null ? null : `${(100*candidate.complete_net_return).toFixed(2)}%`],
          ['Observed outcomes',candidate?.counts?.observed || 0],['Unavailable exits',candidate?.counts?.exit_unavailable || 0],
          ['No-entry decisions',edge.abstained_decisions],['Observed UTC days',candidate?.observed_utc_days]],item.id+'-edge');
        inspect.append(diagnostics);
      }
      const actions = node('div', undefined, 'row-actions');
      if (item.run_id) actions.append(link('/research/'+encodeURIComponent(item.run_id), 'Inspect original run →'));
      if (item.qualification_id) actions.append(link('/published/qualification/'+encodeURIComponent(item.qualification_id)+'/report.json', 'Qualification →'));
      if (item.release_id) {
        actions.append(link('/published/release/'+encodeURIComponent(item.release_id)+'/report.json', 'Release manifest →'));
        actions.append(link('/performance#account-controls', 'Review release controls →'));
      }
      const description=[words(item.role || 'candidate'),item.config?.top_n ? `${item.config.top_n} picks` : null,item.config?.horizon_minutes ? `${item.config.horizon_minutes} min hold` : null,'Config '+String(item.config_hash || item.id).slice(0,8)].filter(Boolean).join(' · ');
      inspect.append(actions);name.append(inspect, node('small',description));row.append(name);
      const evidenceLabel = item.evidence_state==='published' && item.evidence_reason?.includes('insufficient evidence') ? 'Insufficient evidence'
        : item.status==='research_only' && item.evidence_state==='published' ? 'Exploratory'
        : item.evidence_state==='technical_failure' ? 'Technical failure' : item.evidence_state==='edge_diagnostic' ? 'Edge diagnostic' : words(item.status);
      const status=node('td'),badge=node('span',evidenceLabel,'badge');badge.dataset.tone=stateTone(item.status);status.append(badge);
      const missing=['factor_diagnostic','edge_diagnostic'].includes(item.evidence_state) ? 'Not applicable' : item.evidence_state==='untested' ? 'Not tested'
        : item.evidence_state==='technical_failure' ? 'Failed before publication' : 'Unavailable';
      row.append(status, node('td', item.net_pnl === null || item.net_pnl === undefined ? '—' : `${statistic(item.net_pnl,4)}${item.currency && item.currency!=='SOL' ? ' '+item.currency : ''}`, 'numeric '+valueTone(item.net_pnl)),
        node('td', item.sqn==null ? '—' : statistic(item.sqn,2),'numeric'),
        node('td', item.trades==null ? '—' : shown(item.trades),'numeric'), node('td', item.drawdown_bps==null ? '—' : `${(Number(item.drawdown_bps)/100).toFixed(2)}%`,'numeric'));
      for (const cell of [...row.children].slice(2)) if (cell.textContent==='—') cell.title=missing;
      [...row.children].forEach((cell,index)=>cell.dataset.label=['Strategy','Evidence','Net SOL','SQN','Trades','Max DD'][index]);
      body.append(row);
    }
    target.append(result);
  }
  function units(value, decimals) {
    if (typeof value !== 'string' || !/^-?\d+(\.\d+)?$/.test(value) || value.length > 80) return null;
    const negative = value.startsWith('-'), [whole, fraction=''] = value.replace(/^-/, '').split('.');
    if (fraction.length > decimals) return null;
    const result = BigInt(whole + fraction.padEnd(decimals, '0')); return negative ? -result : result;
  }
  function unscaled(value, decimals) {
    const negative = value < 0n; const digits = (negative ? -value : value).toString().padStart(decimals+1, '0');
    return amount((negative ? '-' : '') + digits.slice(0,-decimals) + '.' + digits.slice(-decimals));
  }
  function axisLabel(value, decimals) {
    const exact=unscaled(value,decimals), [whole,fraction='']=exact.split('.');
    return fraction.length>4 ? `≈${whole}.${fraction.slice(0,4)}` : exact;
  }
  const svgNode = (tag, attributes, content) => {
    const result = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attributes)) result.setAttribute(key, value);
    if (content !== undefined) result.textContent = content; return result;
  };
  function inspectPoint(index) {
    if (!visiblePoints.length) return;
    selectedIndex = Math.min(Math.max(index, 0), visiblePoints.length-1);
    const point = visiblePoints[selectedIndex], measure = $('#equity-measure').value;
    $('#equity-point').value = selectedIndex;
    text('#equity-point-value', `${time(point.at)} · ${measure === 'nav_sol' ? 'NAV' : 'Epoch max drawdown'} ${shown(point[measure])} ${measure === 'nav_sol' ? 'SOL' : '%'} · ${point.usable ? 'recorded' : 'incomplete observation'}`);
    const dot = $('#selected-equity-point');
    if (dot) {
      const plotted = document.querySelector(`[data-point-index="${selectedIndex}"]`);
      dot.setAttribute('visibility', plotted ? 'visible' : 'hidden');
      if (plotted) { dot.setAttribute('cx', plotted.getAttribute('cx')); dot.setAttribute('cy', plotted.getAttribute('cy')); }
    }
  }
  function chart(points) {
    const target = $('#account-chart'); if (!target) return;
    const toolbar=$('.chart-toolbar'),note=$('#account-chart-note');
    if(toolbar) toolbar.hidden=!points.length;
    if(note) note.hidden=!points.length;
    const measure = $('#equity-measure').value, decimals = measure === 'nav_sol' ? 9 : 2;
    const end = Date.parse(points.at(-1)?.at), lower = range === 'all' ? -Infinity : end-Number(range)*3600000;
    visiblePoints = points.filter(point => Date.parse(point.at) >= lower);
    const valid = visiblePoints.map((point, index) => ({...point,index,value:units(point[measure],decimals)}));
    const usable = valid.filter(point => point.usable && point.value !== null);
    target.replaceChildren();$('#chart-inspector').hidden = !visiblePoints.length;
    const exact = $('#equity-table'), {result, body} = table(['Observation · Shanghai','NAV · SOL','Epoch max DD','Evidence'], `${visiblePoints.length} retained observations in selected range; discrete recorded values`);
    for (const point of visiblePoints) { const row = node('tr'); for (const value of [time(point.at),shown(point.nav_sol),point.drawdown_pct === null ? '—' : point.drawdown_pct+'%',point.usable ? 'Recorded' : 'Incomplete']) row.append(node('td', value)); body.append(row); }
    exact.replaceChildren(result);
    if (usable.length < 2) {
      const empty = node('div', undefined, 'chart-empty');empty.append(node('h3', points.length ? 'More complete observations needed' : 'Your account curve will appear here'),
        node('p', points.length ? 'Choose a wider range or inspect the original observation table.' : 'At least two original, complete risk observations are needed. Trading is currently '+words(model.account.mode)+'.', 'muted'));
      target.append(empty);
    } else {
      const first = Date.parse(valid[0].at), last = Date.parse(valid.at(-1).at), duration = Math.max(1,last-first);
      let low=usable[0].value, high=low;
      for (const point of usable) { if (point.value < low) low=point.value; if (point.value > high) high=point.value; }
      const span=high-low;
      const svg = svgNode('svg', {viewBox:'0 0 960 264',role:'img','aria-label':`Recorded ${measure === 'nav_sol' ? 'SOL NAV' : 'epoch drawdown'}; exact observations in the table below`});
      svg.append(svgNode('title', {}, 'Recorded account observations'));
      for (let index=0;index<4;index++) {
        const y=24+index*64;
        svg.append(svgNode('line',{x1:0,y1:y,x2:850,y2:y,class:'chart-grid'}));
        svg.append(svgNode('text',{x:865,y:y+4,class:'chart-axis'}, axisLabel(high-(span*BigInt(index)/3n),decimals)));
      }
      let path='', segment='';
      for (const point of valid) {
        if (!point.usable || point.value === null) {path+=segment;segment='';continue;}
        const x=((Date.parse(point.at)-first)*850/duration).toFixed(2);
        const y=span ? (24+Number((high-point.value)*19200n/span)/100).toFixed(2) : '120';
        segment+=(segment ? ' L' : ' M')+x+','+y;
        svg.append(svgNode('circle',{cx:x,cy:y,r:2,class:'chart-point','data-point-index':point.index}));
      }
      path+=segment;svg.append(svgNode('path',{d:path,class:'chart-line'}));
      svg.append(svgNode('circle',{id:'selected-equity-point',r:5,class:'chart-selected',visibility:'hidden'}));
      svg.append(svgNode('text',{x:0,y:252,class:'chart-axis'},time(valid[0].at)));
      svg.append(svgNode('text',{x:850,y:252,'text-anchor':'end',class:'chart-axis'},time(valid.at(-1).at)));
      target.append(svg);
    }
    $('#equity-point').max = Math.max(0, visiblePoints.length-1);
    inspectPoint(selectedIndex < 0 ? visiblePoints.length-1 : selectedIndex);
  }
  function positions(account) {
    const target=$('#account-positions');if (!target) return;
    text('#position-count', `${shown(account.position_count)} held · ${shown(account.pending_count)} pending`);
    $('#position-count').dataset.tone=account.position_count===null ? 'unavailable' : 'neutral';
    target.replaceChildren();
    if (!account.positions.length) {target.append(node('p', account.position_count === null ? 'No original wallet position projection is available.' : 'No held positions in the recorded wallet projection.', 'empty'));return;}
    const {result,body}=table(['Mint / release','Raw token units','Retained basis · SOL'], `Recorded inventory · ${account.positions.length} of ${account.position_count} positions shown`);
    for (const position of account.positions) {
      const row=node('tr'),mint=node('td');mint.append(detail(position.mint,[['Release',position.release_id],['Basis',position.basis_known ? 'Known at observation' : 'Unknown; reconciliation required']]));
      row.append(mint,node('td',position.units),node('td',shown(position.basis_sol)));body.append(row);
    }
    target.append(result);
  }
  function trades(account) {
    const target=$('#account-trades');if (!target) return;
    if (target.contains(document.activeElement)) return;
    const open=new Set([...target.querySelectorAll('details[open]')].map(item=>item.dataset.identity));
    const filter=$('#trade-filter').value;
    $('#trade-filter').closest('label').hidden=!account.trades.length;
    const attention=['not_applied','reverted','chain_failed','unavailable'];
    const items=account.trades.filter(item=>filter==='all' || filter==='finalized' && item.accounting_status==='finalized'
      || filter==='pending' && (item.accounting_status==='pending_finality'
        || ['reserved','quoted','simulated','signed','unresolved','confirmed'].includes(item.phase) && item.accounting_status==='unavailable')
      || filter==='attention' && (attention.includes(item.accounting_status) || ['failed','cancelled','expired'].includes(item.phase)));
    target.replaceChildren();
    if (!items.length) {target.append(node('p',account.trades.length ? 'No activity matches this status.' : 'No execution intents recorded for this wallet.', 'empty'));return;}
    const {result,body}=table(['Intent / time','Side / mint','Wallet effects','Observed token Δ','Native wallet Δ · SOL','Network fee · SOL'], `${items.length} of ${account.trades.length} recent intents shown · amounts are observed effects, never expected fills`);
    for (const item of items) {
      const row=node('tr'),identity=node('td'),details=detail(time(item.recorded_at || item.created_at),[
        ['Intent',item.id],['Signature',item.signature],['Slot',item.slot],['Release',item.release_id],
        ['Requested amount · raw',item.requested_raw],['Recorded phase',words(item.phase)],['Effects recorded',time(item.recorded_at)],
      ],item.id);details.open=open.has(item.id);identity.append(details);
      const side=node('td');side.append(node('strong',words(item.side).toUpperCase()),node('small',item.mint));
      const state=node('td');state.append(node('span',words(item.accounting_status),'badge '+(item.accounting_status==='finalized' ? '' : 'warning')),node('small','Intent: '+words(item.phase)));
      const observed=!['reverted','not_applied','unavailable'].includes(item.accounting_status);
      row.append(identity,side,state,node('td',observed ? shown(item.token_delta_raw) : '—'),node('td',observed ? shown(item.native_delta_sol) : '—'),node('td',observed ? shown(item.fee_sol) : '—'));body.append(row);
    }
    target.append(result);
  }
  function accountView(account) {
    if (!$('#account-workspace')) return;
    text('#account-nav',amount(account.nav_sol));text('#account-pnl',amount(account.realized_sol));
    text('#account-native',amount(account.native_sol));text('#account-drawdown',account.drawdown_pct === null ? '—' : account.drawdown_pct+'%');
    $('#account-pnl').className=valueTone(account.realized_sol);
    $('#account-workspace').dataset.available=String(account.nav_sol!==null);
    text('#account-observation',account.risk_at ? `Valuation ${time(account.risk_at)} · wallet observation ${time(account.risk_observed_at)}` : 'No wallet valuation recorded');
    text('#account-protection',protection(account));
    $('#account-protection').classList.toggle('needs-review',account.stops.length>0 || !account.accounting_complete || account.risk_reconciliation_required !== false);
    $('#account-protection').dataset.tone=account.stops.length ? 'danger' : !account.risk_available ? 'unavailable' : 'neutral';
    definitions($('#account-accounting'),[
      ['Wallet',account.wallet],['Activated release',account.release_id],['Ledger observed',time(account.observed_at)],
      ['Authorized capital · SOL',account.capital_sol],['External deposits · SOL',account.deposits_sol],['External withdrawals · SOL',account.withdrawals_sol],
      ['Network fees · SOL (already in ledger P&L)',account.fees_sol],['Lifetime maximum drawdown · %',account.lifetime_drawdown_pct],
      ['History complete at observation',account.accounting_complete ? 'Yes' : 'Unavailable / reconciliation required'],
    ]);
    chart(account.equity);positions(account);trades(account);
  }
  function render(data) {
    if (!data.workspace) return;
    model=data.workspace;
    researchPlan(data.research_plan);
    const account=model.account;
    if (data.research_control) text('#mode-research',data.research_control.enabled ? 'enabled' : 'paused');
    text('#mode-capital',shown(account.capital_sol)+' SOL');
    const currentAccount=JSON.stringify(account),currentStrategies=JSON.stringify([model.strategy_total,model.strategies]);
    if (currentAccount!==accountKey) { accountKey=currentAccount;accountView(account); }
    if (currentStrategies!==strategyKey) {strategyKey=currentStrategies;strategies(model.strategies);}
    const summary=$('#overview-account');
    if (summary) {
      summary.replaceChildren(node('p',account.nav_sol === null ? 'Wallet data unavailable' : amount(account.nav_sol)+' SOL','summary-value'),node('p',`${shown(account.position_count)} positions · ${shown(account.pending_count)} pending effects`,'muted'));
      text('#overview-protection',protection(account));
      $('#overview-protection').dataset.tone=account.stops.length ? 'danger' : !account.risk_available ? 'unavailable' : account.risk_reconciliation_required !== false || !account.accounting_complete ? 'warning' : 'neutral';
    }
    const stage=data.lifecycle?.[0];
    if (data.as_of) {showProgress(data); sampleCalendar(data);}
    if (stage) {
      text('#pipeline-reason',stage.reason);
      for (const step of document.querySelectorAll('.pipeline-steps li')) {
        const state=stage.state;
        const active=/unavailable|blocked|paused/.test(state) ? null : state.startsWith('validation') ? 'validation' : state.startsWith('calibration') ? 'calibration' : state.startsWith('shadow') ? 'shadow'
          : state.startsWith('qualification') || state==='release_proposed' ? 'qualification' : 'development';
        step.classList.toggle('current-step',step.dataset.stage===active);
        if (step.dataset.stage===active) step.setAttribute('aria-current','step');else step.removeAttribute('aria-current');
      }
    }
    if (data.research_round) text('#pipeline-round',data.research_round.program_id ? `${data.research_round.used} counted configurations in this program · existing spend/compute limits` : `${data.research_round.used} / ${data.research_round.maximum_trials} configurations`);
    if (data.research_progress) {
      const progress=data.research_progress,jobs=progress.round_jobs;
      const p=progress.historical_program;
      showResearchDiagnostics(data.research_diagnostics);
      text('#pipeline-program-calendar',p?.calendar_display || '');
      text('#pipeline-test-dates',p?.eligible_days_protocol ? `Ready test dates (UTC) · ${p.validation_dates_display}.` : '');
      const unknown=/unavailable/.test(progress.state) || progress.worker_fresh!==true;
      text('#research-completed',unknown ? '—' : shown(jobs.completed));
      text('#research-running',unknown ? '—' : shown(jobs.running));
      text('#research-queue',unknown ? 'Activity unavailable' : `${shown(jobs.queued)} queued · ${shown(jobs.technical_failure)} failed`);
      text('#research-oos-days',!p ? '—' : `${shown(p.validation_days_ready)} / 7`);
      text('#research-qualified',data.published?.qualified ?? '—');
      text('#research-release-count',`${shown(data.published?.release_eligible)} release records`);
      text('#pipeline-next',unknown ? 'Next milestone unavailable until checks recover.' : p
        ? ['shadow_readiness','shadow_tracker'].includes(p.state) ? firstSentence(p.explanation)
        : p.validation_days_ready<7 ? `Earliest historical test · ${p.earliest_test_display}. Requires eligible data and a passing candidate.`
        : 'Seven test days ready. Candidate and admission gates determine when testing runs.'
        : progress.earliest_next_round ? `Earliest next round: ${time(progress.earliest_next_round)}. Conditional on audited data and admission gates.` : 'Readiness and the current allowance determine the next test.');
      const checks=$('#pipeline-checks');
      if (checks) checks.replaceChildren(...(progress.historical_warnings || []).map(check=>node('p',`Historical/background warning: ${check.summary} [${check.code}]. This warning alone does not stop research; selected dates still require their own quality checks.`)));
      const quality=$('#pipeline-day-quality');
      if (quality) {
        quality.replaceChildren();
        if (!progress.day_quality_available) quality.append(node('p','Current 28-day quality diagnostics unavailable.'));
        else if (!progress.excluded_day_quality.length) quality.append(node('p','No ineligible dates in the latest audited window.'));
        else {
          const scroll=node('div','','table-scroll'),table=node('table'),head=node('thead'),heading=node('tr'),body=node('tbody');
          for (const title of ['UTC date','Closed discovery gap (seconds)','Unknown/unsupported gaps','Failed checks']) heading.append(node('th',title));
          head.append(heading);
          for (const day of progress.excluded_day_quality) {
            const row=node('tr');
            for (const value of [day.date,Number(day.discovery_gap_seconds).toFixed(6),day.unknown_or_unsupported_gaps,day.reasons_display.join('; ')]) row.append(node('td',value));
            body.append(row);
          }
          table.append(head,body);scroll.append(table);quality.append(scroll);
        }
      }
      text('#pipeline-activity',`Last completed backtest: ${progress.last_completed_at ? time(progress.last_completed_at) : 'None recorded'}. Last edge screen: ${progress.last_edge_screen_at ? time(progress.last_edge_screen_at) : 'None recorded'}. Current ${progress.historical_program ? 'program' : 'round'}: ${jobs.completed} completed jobs · ${jobs.technical_failure} technical failures · ${jobs.running} running · ${jobs.queued} queued. Job counts differ from configuration slots when comparisons share one job.`);
      const eligibleOos = p?.eligible_days_protocol;
      const skipped = Object.entries(p?.excluded_validation_dates_display || {}).map(([day,reasons])=>`Skipped ${day}: ${reasons.join('; ')}.`).join(' ');
      text('#pipeline-oos',p ? (eligibleOos
        ? `${p.selection_explanation} Earliest complete test: ${p.earliest_test_display}. ${p.validation_timing_explanation} ${skipped} ${p.explanation}`
        : `Protected historical out-of-sample test: ${p.validation_days_ready} of 7 audited days ready · ${time(p.validation_begins_at)} to ${time(p.validation_ends_at)}. Earliest complete test: ${p.earliest_test_display || time(p.validation_ends_at)}, if all data and candidate gates pass. ${p.explanation || words(p.state)}`) + ' Optimization uses only the separate 14 development days. The live shadow stage lasts 3 future days and uses no real trades.' : '');
      text('#pipeline-excluded',Object.keys(progress.excluded_dates || {}).length ? 'Excluded UTC dates: '+Object.entries(progress.excluded_dates).map(([day,reasons])=>`${day} (${reasons.map(words).join(', ')})`).join('; ')+'.' : '');
    }
    if (data.research_search) text('#pipeline-search',`${data.research_search.quota.used} / 2 S3-pro submissions · Shanghai day`);
  }
  const dialog=$('#action-review');
  let finishReview=null;
  function review({title,description,fields,command}) {
    if (!dialog || !available || finishReview) return Promise.resolve(false);
    text('#action-review-title',title);text('#action-review-description',description);
    definitions($('#action-review-fields'),fields);text('#action-review-command',JSON.stringify(command,null,2));
    dialog.returnValue='cancel';
    return new Promise(resolve=>{finishReview=resolve;dialog.showModal();$('#action-review-cancel').focus();});
  }
  if (dialog) {
    dialog.addEventListener('close',()=>{if(finishReview){finishReview(dialog.returnValue==='confirm');finishReview=null;}});
    $('#action-review-confirm').addEventListener('click',()=>dialog.close('confirm'));
    $('#action-review-cancel').addEventListener('click',()=>dialog.close('cancel'));
    // Every close path defaults to cancellation, including Escape and the ×.
    dialog.addEventListener('cancel',()=>{dialog.returnValue='cancel';});
  }
  function availability(fresh) {
    available=fresh;const notice=$('#refresh-notice');if(notice) notice.hidden=fresh;
    document.body.classList.toggle('snapshot-unavailable',!fresh);
    if (!fresh && $('#admission-state')) {
      text('#admission-state','Unavailable');$('#admission-state').dataset.tone='unavailable';
      $('#live-blockers').hidden=true;
      if ($('#sample-calendar')) $('#sample-calendar').hidden=true;
      text('#pipeline-state','Research status unavailable');$('#pipeline-state').dataset.tone='unavailable';}
    if (!fresh) {
      text('#pipeline-summary','Current checks could not be refreshed.');text('#pipeline-next','Next milestone unavailable until current checks recover.');
      for (const id of ['research-completed','research-running','research-oos-days','research-qualified']) text('#'+id,'—');
      text('#research-queue','Activity unavailable');text('#research-release-count','Release status unavailable');
    }
    if (!fresh) {text('#pipeline-reason','Current research status could not be refreshed. The previous snapshot cannot confirm readiness or a restart date.');text('#pipeline-activity','Worker and test activity unavailable.');text('#pipeline-oos','Historical out-of-sample readiness unavailable.');text('#pipeline-excluded','');text('#pipeline-checks','Current monitor checks unavailable.');text('#pipeline-day-quality','Current 28-day quality diagnostics unavailable.');}
    if (!fresh && $('#research-agenda-content')) {text('#research-agenda-content','Research agenda unavailable. Refresh to retrieve current readiness and recorded lessons.');planKey='';}
    if (!fresh) for (const step of document.querySelectorAll('.pipeline-steps li')) {step.classList.remove('current-step');step.removeAttribute('aria-current');}
    if (!fresh && dialog?.open) dialog.close('cancel');
    window.dispatchEvent(new CustomEvent('peritus-availability',{detail:{available:fresh}}));
  }
  window.PeritusWorkspace={render,review,availability,time};
  const initial=$('[data-initial]');
  if (initial) {
    try {render({workspace:JSON.parse(initial.dataset.initial)});} catch {availability(false);}
    initial.removeAttribute('data-initial');
  }
  $('#strategy-search')?.addEventListener('input',()=>{strategyPage=0;strategies(model?.strategies || []);});
  $('#strategy-filter')?.addEventListener('change',()=>{strategyPage=0;strategies(model?.strategies || []);});
  for (const [id,delta] of [['strategy-previous',-1],['strategy-next',1]]) $('#'+id)?.addEventListener('click',()=>{strategyPage=Math.max(0,strategyPage+delta);strategies(model?.strategies || []);});
  $('#trade-filter')?.addEventListener('change',()=>trades(model.account));
  $('#equity-measure')?.addEventListener('change',()=>{selectedIndex=-1;chart(model.account.equity);});
  for (const button of document.querySelectorAll('[data-equity-range]')) button.addEventListener('click',()=>{
    range=button.dataset.equityRange;selectedIndex=-1;
    for (const item of document.querySelectorAll('[data-equity-range]')) item.setAttribute('aria-pressed',String(item===button));
    chart(model.account.equity);
  });
  $('#equity-point')?.addEventListener('input',event=>inspectPoint(Number(event.target.value)));
  // Hash links into a closed details panel must expose their destination.
  function revealHash() {const target=document.getElementById(location.hash.slice(1));if(target?.tagName==='DETAILS') target.open=true;}
  revealHash();window.addEventListener('hashchange',revealHash);
  for (const container of document.querySelectorAll('.table-scroll')) container.tabIndex=0;
  const research=$('#research-control-form');
  if (research) {
    let confirmed=false;
    research.addEventListener('submit',async event=>{
      if (confirmed) return;
      event.preventDefault();const button=event.submitter;
      if (!button || button.disabled || !available) return;
      const command=Object.fromEntries(new FormData(research));delete command.csrf;command.action=button.value;
      const approved=await review({title:button.value==='pause' ? 'Pause research?' : 'Enable reviewed research?',
        description:'Collection and protection of existing positions continue. This action authorizes no trading or capital.',
        fields:[['Action',words(button.value)],['Source',command.source_hash],['Revision',command.revision],['Request',command.request_id]],command});
      if (approved && !button.disabled && available) {confirmed=true;research.requestSubmit(button);}
    });
  }
})();
