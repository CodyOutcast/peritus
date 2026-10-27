import { test } from 'node:test';
import assert from 'node:assert/strict';
import { canonical,digest,identity,initial,sha,structuralWire,transition,units } from '../src/journal.ts';
import type { Command,Projection } from '../src/journal.ts';
import { now,intent,fixtureWire,quote,effects,expiry } from './fixtures.ts';
const i = intent(), f = fixtureWire();
function run(commands:Command[],p = initial(now)): Projection {
  for (const c of commands) p = transition(i,p,c,now); return p;
}
function signed(): Projection { return run([quote(),{kind:'simulated',candidate:f.candidate},{kind:'signed',wire:f.wire}]); }
const send:Command = {kind:'broadcast_started',wireHash:f.wire.wireHash,currentBlockHeight:100};
test('identity excludes mutable effects, and malformed exact units/fields are refused',() => {
  assert.equal(identity(i),identity({...i,minimumOutput:'51'}));
  assert.notEqual(digest(i),digest({...i,minimumOutput:'51'}));
  for (const n of ['01','-1','1.0','18446744073709551616',1,true]) assert.throws(() => units(n));
  for (const x of [NaN,Infinity,1.2,undefined,2n]) assert.throws(() => canonical(x));
  assert.throws(() => identity({...i,unexpected:true} as typeof i));
  assert.throws(() => identity({...i,reservedLamports:'119'}));
  assert.throws(() => identity({...i,side:'sell',reservedTokenUnits:'99'}));
});
test('message and identical wire bytes bind the persisted candidate, without claiming signature acceptance',() => {
  structuralWire(f.wire,f.candidate);
  for (const candidate of [{...f.candidate,messageHash:'0'.repeat(64)},{...f.candidate,unsignedWireHash:'0'.repeat(64)}])
    assert.throws(() => structuralWire(f.wire,candidate));
  const altered = Buffer.from(f.wire.transactionBase64,'base64'); altered[0] = 2;
  assert.throws(() => structuralWire({...f.wire,transactionBase64:altered.toString('base64'),wireHash:sha(altered)},f.candidate));
  assert.equal(signed().tradingAuthorized,false);
});
test('no signing before committed simulation; fresh quote and original effects are required',() => {
  assert.throws(() => run([{kind:'signed',wire:f.wire}]));
  assert.throws(() => run([quote(),{kind:'simulated',candidate:{...f.candidate,effectsHash:'a'.repeat(64)}}]));
  const quoted = run([quote()]);
  assert.throws(() => transition(i,quoted,{kind:'simulated',candidate:f.candidate},'2026-10-23T00:00:05.000Z'));
  assert.throws(() => transition(i,initial(now),quote(),'2026-10-22T23:59:59.999Z'));
});
test('acceptance, rejection and timeouts remain unresolved, permit only three exact-byte sends',() => {
  let p = run([send],signed());
  for (const outcome of ['accepted','unknown','rejected'] as const) {
    p = run([{kind:'submission_result',outcome,wireHash:f.wire.wireHash,signatureBase64:f.wire.signatureBase64}],p);
    assert.equal(p.phase,'unresolved'); assert.equal(p.effects,null);
  }
  assert.throws(() => run([{...send,wireHash:'0'.repeat(64)} as Command],p));
  assert.throws(() => run([{...send,currentBlockHeight:101} as Command],p));
  assert.throws(() => run([{kind:'replacement',targetVersion:i.targetVersion,riskRecheckHash:'a'.repeat(64),inventorySnapshotHash:'b'.repeat(64)}],p));
  p = run([send,send],p); assert.throws(() => run([send],p));
  assert.throws(() => run([{kind:'cancelled',reason:'operator_cancelled'}],p));
});
test('expiry needs finalized height past validity, full history and recent complete wallet state',() => {
  const c = expiry(); assert.equal(run([c],signed()).phase,'expired');
  assert.equal(c.kind,'expired_unlanded'); if (c.kind !== 'expired_unlanded') throw Error('fixture');
  for (const change of [{finalizedBlockHeight:100},{historySearched:false},{signatureAbsent:false},{transactionAbsent:false},
    {snapshotComplete:false},{signatureBase64:Buffer.alloc(64,3).toString('base64')}, {observedAt:'2026-10-22T23:59:54.000Z'}]) {
    assert.throws(() => run([{...c,proof:{...c.proof,...change}} as Command],signed()));
  }
});
test('replacement retains logical intent and needs new quote, effects, target and current-risk receipts',() => {
  const replacement:Command = {kind:'replacement',targetVersion:i.targetVersion,riskRecheckHash:'a'.repeat(64),inventorySnapshotHash:'b'.repeat(64)};
  const p = run([expiry(),replacement],signed()); assert.equal(p.phase,'reserved'); assert.equal(p.attempt,1); assert.equal(p.wire,null);
  assert.throws(() => run([{...replacement,targetVersion:'0'.repeat(64)}],run([expiry()],signed())));
  assert.throws(() => run([send],p));
  assert.throws(() => run([quote(),{kind:'simulated',candidate:f.candidate},{kind:'signed',wire:f.wire}],p),/retired_wire/);
  let q = p;
  for (let n=0;n<2;n++) {
    const next = fixtureWire(n+2);
    q = run([quote(),{kind:'simulated',candidate:next.candidate},{kind:'signed',wire:next.wire},expiry(now,next.wire)],q);
    if (n===0) q = run([replacement],q); else assert.throws(() => run([replacement],q));
  }
});
test('actual confirmations are balanced per asset; finality binds exact slot/block and never enables trading',() => {
  const e = effects(); let p = run([{kind:'confirmed',effects:e}],signed());
  assert.equal(p.phase,'confirmed'); assert.deepEqual(p.effects,e);
  assert.throws(() => run([{kind:'finalized',signatureBase64:e.signatureBase64,slot:e.slot+1,blockHash:e.blockHash,finalizedSnapshotHash:'a'.repeat(64)}],p));
  p = run([{kind:'finalized',signatureBase64:e.signatureBase64,slot:e.slot,blockHash:e.blockHash,finalizedSnapshotHash:'a'.repeat(64)}],p);
  assert.equal(p.phase,'finalized'); assert.equal(p.tradingAuthorized,false); assert.throws(() => run([send],p));
  const bad = structuredClone(e); bad.postings[0]!.delta = '-119'; assert.throws(() => run([{kind:'confirmed',effects:bad}],signed()));
});
test('adverse actual effects are retained with persistent discrepancy evidence',() => {
  const e = {...effects(),inputUnits:'101',outputUnits:'49',networkLamports:'11',rentLamports:'6',tipLamports:'6'};
  const p = run([{kind:'confirmed',effects:e}],signed()); assert.equal(p.phase,'confirmed'); assert.deepEqual(p.effects,e);
  assert.deepEqual(p.discrepancies,['actual_input_mismatch','actual_output_below_minimum','actual_network_over_limit','actual_rent_over_limit','actual_tip_over_limit']);
});
test('buy input is a positive spend ceiling; unused quote budget is not an adverse fill',() => {
  const e={...effects(),inputUnits:'99'};
  const current={...i,version:'execution_intent_v2' as const};
  const p=transition(current,signed(),{kind:'confirmed',effects:e},now);
  assert.equal(p.phase,'confirmed');assert.deepEqual(p.effects,e);assert.deepEqual(p.discrepancies,[]);
  for(const inputUnits of ['0','101']) {
    const adverse=transition(current,signed(),{kind:'confirmed',effects:{...e,inputUnits}},now);
    assert.ok(adverse.discrepancies.includes('actual_input_mismatch'));
  }
  const sell={...i,side:'sell' as const,reservedTokenUnits:i.amount};
  const before=signed();
  assert.ok(transition(sell,before,{kind:'confirmed',effects:e},now).discrepancies.includes('actual_input_mismatch'));
  // Version-one projection history retains its original exact-input rule.
  assert.ok(run([{kind:'confirmed',effects:e}],signed()).discrepancies.includes('actual_input_mismatch'));
});
test('fork rollback appends the exact inverse; re-confirmation can land in a different block',() => {
  const e = effects(), confirmed = run([{kind:'confirmed',effects:e}],signed());
  const reversal = e.postings.map(x => ({...x,delta:String(-BigInt(x.delta))}));
  const c:Command = {kind:'rolled_back',signatureBase64:e.signatureBase64,originalEffectsHash:digest(e),reversal,evidenceHash:'b'.repeat(64)};
  assert.throws(() => run([{...c,reversal:reversal.slice(1)}],confirmed));
  const p = run([c],confirmed); assert.equal(p.phase,'unresolved'); assert.equal(p.effects,null);
  assert.deepEqual(confirmed.effects,e);
  assert.equal(run([{kind:'confirmed',effects:{...e,slot:81,blockHash:'c'.repeat(64)}}],p).effects!.slot,81);
});
test('a chain failure is replacement evidence only with finalized failure and reconciled wallet',() => {
  const c:Command = {kind:'chain_failed',signatureBase64:f.wire.signatureBase64,finalized:true,errorHash:'b'.repeat(64),walletSnapshotHash:'c'.repeat(64)};
  assert.equal(run([c],signed()).phase,'failed');
  assert.throws(() => run([{...c,finalized:false} as unknown as Command],signed()));
  assert.throws(() => run([{...c,signatureBase64:'wrong'}],signed()));
});
