"use strict";
(() => {
  const form = document.querySelector('#execution-control-form');
  if (!form || form.dataset.enabled !== 'true') return;
  const message = document.querySelector('#execution-control-message');
  const result = document.querySelector('#execution-control-result');
  const original = document.querySelector('#execution-command');
  const submit = document.querySelector('#submit-execution-command');
  let pending = null, completed = false, selection = null, busy = false;
  const value = name => form.elements[name].value;
  function base(action) {
    return {version:'owner_execution_command_v1',id:value('request_id'),engineering_hash:value('engineering_hash'),
      wallet:value('wallet'),action};
  }
  async function send(command, review) {
    busy = true; submit.disabled = true;
    original.value = JSON.stringify(command,null,2);
    try {
      const response = await fetch('/execution-control',{method:'POST',cache:'no-store',signal:AbortSignal.timeout(35000),
        headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body:new URLSearchParams({csrf:value('csrf'),command:JSON.stringify(command)})});
      if (response.status === 401 || response.redirected) { location.assign('/login'); return; }
      if (!response.ok) throw new Error('Execution action refused or receipt unavailable.');
      const body = await response.json();
      if (body.request_id !== command.id || body.action !== command.action || body.engineering_hash !== command.engineering_hash
        || body.signing_authorized !== false || body.submission_authorized !== false) throw new Error('Receipt identity unavailable.');
      result.textContent = JSON.stringify(body,null,2);
      if (review) {
        selection = command.action === 'handover_status' ? body.receipt : null;
        message.textContent = selection ? 'Weekly selection recorded below. Review its decision, exact heads and switching allowance before adoption.'
          : 'Original wallet and risk evidence recorded below. Inspect freshness and persistent stops before acting.';
      } else {
        completed = true; message.textContent = 'Original owner receipt recorded. Reload to review the resulting state before another action.';
      }
    } catch {
      result.textContent = 'No current successful receipt is available.';
      message.textContent = review ? 'Review is unavailable. Refresh original evidence and retry deliberately.'
        : 'Command refused or result uncertain. The original request is retained above. Retry sends that same command and identity; reload only after reviewing its outcome.';
    } finally {
      busy = false; submit.disabled = completed;
      if (pending && !completed) submit.textContent = 'Retry original request';
    }
  }
  for (const button of form.querySelectorAll('[data-execution-review]')) button.addEventListener('click',() => {
    if (busy || pending || completed) return;
    send(base(button.dataset.executionReview),true);
  });
  form.addEventListener('submit',event => {
    event.preventDefault();
    if (busy || completed) return;
    if (!pending) {
      const action = value('action');
      const command = {...base(action),expected_revision:Number(value('revision'))};
      if (action === 'restrict') command.mode = value('mode');
      else if (action === 'activate') {
        command.release_id = value('release_id'); command.capital_lamports = value('capital_lamports');
      } else if (action === 'adopt_release') {
        if (!selection?.selection || !selection.selection_hash) { message.textContent = 'Review a current full-library weekly selection first.'; return; }
        command.expected_revision = selection.selection.revision;
        command.release_id = value('release_id');command.reason = value('reason');
        command.wallet_head_hash = selection.selection.wallet_head_hash;
        command.risk_head_hash = selection.selection.risk_head_hash;
        command.selection_hash = selection.selection_hash;
      } else { message.textContent = 'Unsupported execution action.'; return; }
      pending = command;
    }
    send(pending,false);
  });
})();
