"use strict";
(() => {
  const form = document.querySelector('#execution-control-form');
  if (!form || form.dataset.enabled !== 'true') return;
  const message = document.querySelector('#execution-control-message');
  const result = document.querySelector('#execution-control-result');
  const original = document.querySelector('#execution-command');
  const submit = document.querySelector('#submit-execution-command');
  const fields = document.querySelector('#execution-fields');
  const receiptDetails = document.querySelector('#execution-receipt-details');
  const storageKey = 'peritus.execution.pending';
  let pending = null, completed = false, selection = null, busy = false, fresh = true, changed = form.dataset.sourceApproved === 'false';
  const value = name => form.elements[name].value;
  function base(action) {
    return {version:'owner_execution_command_v1',id:value('request_id'),engineering_hash:value('engineering_hash'),wallet:value('wallet'),action};
  }
  function storage(action, command) {
    try {
      if (action === 'set') sessionStorage.setItem(storageKey,JSON.stringify(command));
      else if (action === 'clear') sessionStorage.removeItem(storageKey);
      else return JSON.parse(sessionStorage.getItem(storageKey) || 'null');
    } catch { return null; }
  }
  function sync() {
    const action=value('action');
    for (const item of form.querySelectorAll('[data-actions]')) item.hidden=!item.dataset.actions.split(' ').includes(action);
    if (fields) fields.disabled=!fresh || changed || busy || completed;
    submit.disabled=!fresh || busy || completed || changed;
    // Pending commands may only retry their exact original bytes; fields never edit them.
    if (pending && fields) {
      for (const control of fields.querySelectorAll('input,select,[data-execution-review]')) control.disabled=true;
    }
    submit.textContent=pending && !completed ? 'Retry original request' : action==='restrict' ? 'Review restriction' : action==='activate' ? 'Review activation' : 'Review weekly adoption';
    const help=document.querySelector('#execution-action-help');
    if (help) help.textContent=action==='activate' ? 'Requires an accepted release and the exact approved capital envelope. Activation never starts services or clears a risk stop.'
      : action==='adopt_release' ? 'Review the current full-library weekly selection first. Switching requires fresh matching heads and a flat account.'
      : 'Restriction preserves latched stops and accounting. Held positions and pending effects retain their original owner checks.';
  }
  function status(execution) {
    const authority=execution?.authority;
    changed=!authority || authority.wallet!==value('wallet') || authority.engineering_hash!==value('engineering_hash')
      || String(authority.revision)!==value('revision');
    if (changed && !completed) message.textContent=pending
      ? 'Authority changed. Keep the original request below and review its outcome before reloading. A replacement approval is not a retry.'
      : 'Authority or revision changed. Reload and review the new source and state before acting.';
    sync();
  }
  if (typeof window !== 'undefined') {
    window.PeritusExecution={status};
    window.addEventListener('peritus-availability',event=>{fresh=event.detail.available;sync();});
  }
  async function send(command, review) {
    busy=true;sync();original.value=JSON.stringify(command,null,2);
    try {
      const response=await fetch('/execution-control',{method:'POST',cache:'no-store',signal:AbortSignal.timeout(35000),
        headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({csrf:value('csrf'),command:JSON.stringify(command)})});
      if (response.status===401 || response.redirected) {location.assign('/login');return;}
      if (!response.ok) throw new Error('Receipt unavailable');
      const body=await response.json();
      if (body.request_id!==command.id || body.action!==command.action || body.engineering_hash!==command.engineering_hash
        || body.signing_authorized!==false || body.submission_authorized!==false) throw new Error('Receipt identity unavailable');
      result.textContent=JSON.stringify(body,null,2);
      if (review) {
        selection=command.action==='handover_status' ? body.receipt : null;
        message.textContent=selection ? 'Weekly selection recorded below. Review its decision and exact heads before adoption.' : 'Original wallet and risk evidence recorded below. Review observation times, reconciliation and persistent stops.';
      } else {
        completed=true;storage('clear');message.textContent='Original owner receipt recorded. Reload to review the resulting state before another action.';
      }
    } catch {
      result.textContent='No current successful receipt is available.';
      message.textContent=review ? 'Review unavailable. Retry the evidence review deliberately.' : 'Result uncertain or refused. Retry sends the same retained command and request identity. Review its outcome before any new approval.';
    } finally {busy=false;if(receiptDetails) receiptDetails.open=true;sync();}
  }
  for (const button of form.querySelectorAll('[data-execution-review]')) button.addEventListener('click',()=>{
    if (busy || pending || completed || !fresh || changed) return;
    send(base(button.dataset.executionReview),true);
  });
  form.elements.action.addEventListener?.('change',sync);
  form.elements.capital_lamports?.addEventListener?.('input',()=>{
    const raw=value('capital_lamports'),target=document.querySelector('#capital-preview');
    if (target) target.textContent=/^\d{1,20}$/.test(raw) ? `${raw.padStart(10,'0').slice(0,-9)}.${raw.padStart(10,'0').slice(-9)} SOL` : 'Enter an exact nonnegative integer in lamports.';
  });
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy || completed || !fresh || changed) return;
    if (!pending) {
      const action=value('action'),command={...base(action),expected_revision:Number(value('revision'))};
      if (action==='restrict') command.mode=value('mode');
      else if (action==='activate') {command.release_id=value('release_id');command.capital_lamports=value('capital_lamports');}
      else if (action==='adopt_release') {
        if (!selection?.selection || !selection.selection_hash) {message.textContent='Review a current full-library weekly selection first.';return;}
        command.expected_revision=selection.selection.revision;command.release_id=value('release_id');command.reason=value('reason');
        command.wallet_head_hash=selection.selection.wallet_head_hash;command.risk_head_hash=selection.selection.risk_head_hash;command.selection_hash=selection.selection_hash;
      } else {message.textContent='Unsupported execution action.';return;}
      busy=true;sync();
      const review=typeof window!=='undefined' ? window.PeritusWorkspace?.review : globalThis.PeritusWorkspace?.review;
      let approved=false;
      try {approved=review ? await review({title:action==='restrict' ? 'Apply execution restriction?' : action==='activate' ? 'Activate approved release?' : 'Adopt weekly winner?',
        description:action==='restrict' ? 'The owner worker rechecks holdings, pending effects and the selected restriction. Stops and accounting remain intact.' : 'This is a deliberate owner action within the approved envelope. All original release, capital, risk and weekly-selection gates still apply.',
        fields:[['Action',action.replaceAll('_',' ')],['Wallet',command.wallet],['Restriction',command.mode ?? '—'],['Release',command.release_id ?? '—'],['Capital · lamports',command.capital_lamports ?? 'unchanged'],['Request',command.id]],command}) : false;}
      finally {busy=false;sync();}
      if (!approved || !fresh || changed) return;
      pending=command;storage('set',pending);
    }
    await send(pending,false);
  });
  const retained=storage('get');
  if (retained?.version==='owner_execution_command_v1' && retained.wallet===value('wallet')) {
    pending=retained;original.value=JSON.stringify(pending,null,2);
    changed=pending.engineering_hash!==value('engineering_hash');
    message.textContent='An original request is awaiting outcome review. Retry preserves its identity and command; do not create a replacement approval.';
    if(receiptDetails) receiptDetails.open=true;
  }
  if (changed && !pending) message.textContent='Exact application source needs administrator approval. Reload after the reviewed source and envelope are accepted.';
  sync();
})();
