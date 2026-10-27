import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { Client } from 'pg';
import { Store } from '../src/store.ts';
import { canonical,digest,initial,sha,transition } from '../src/journal.ts';
import type { Command } from '../src/journal.ts';
import { intent,fixtureWire,quote,effects,expiry } from './fixtures.ts';
const configText = process.env.PERITUS_JOURNAL_TEST_CONFIG;
let walletNo = 0;
const alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
const wallet = () => '3'.repeat(31) + alphabet[++walletNo]!;
const clock = () => new Date().toISOString();
async function connect(): Promise<Client> {
  const config = JSON.parse(configText!);
  assert.equal(config.database,'peritus_test','No other database may be used by these fixtures');
  const c = new Client({...config,connectionTimeoutMillis:3000}); await c.connect();
  assert.equal((await c.query('SELECT current_database() AS db')).rows[0].db,'peritus_test'); return c;
}
async function signed(s:Store,id:string): Promise<ReturnType<typeof fixtureWire>> {
  const f = fixtureWire(id); await s.append(id,randomUUID(),quote(clock()));
  await s.append(id,randomUUID(),{kind:'simulated',candidate:f.candidate}); await s.append(id,randomUUID(),{kind:'signed',wire:f.wire});return f;
}

test('real PostgreSQL journal: atomic durability, races, failures and recovery', {skip:!configText}, async t => {
  const c = await connect(), other = await connect(), s = new Store(c), s2 = new Store(other), f = fixtureWire();
  try {
    await t.test('same intent races deduplicate; changed limits or second wallet action do not',async () => {
      // Repeated fresh-wallet insert races exercise both unique indexes rather
      // than only deduplicating a root which is already committed.
      for (let attempt=0;attempt<16;attempt++) {
        const race = intent(wallet()); const [left,right] = await Promise.all([s.reserve(race),s2.reserve(race)]);
        assert.equal(left,right); await s.append(left,randomUUID(),{kind:'cancelled',reason:'operator_cancelled'});
      }
      const i = intent(wallet()); const [a,b] = await Promise.all([s.reserve(i),s2.reserve(i)]); assert.equal(a,b);
      await assert.rejects(s.reserve({...i,minimumOutput:'51'}),/changed_effects/);
      await assert.rejects(s2.reserve({...i,action:'entry-2'}),/execution_one_active_wallet/);
      const q = quote(clock()), key = randomUUID();
      const [p1,p2] = await Promise.all([s.append(a,key,q),s2.append(a,key,q)]); assert.deepEqual(p1,p2);
      assert.equal((await s.inspect(a)).sequence,1);
      await assert.rejects(s.append(a,key,{kind:'cancelled',reason:'operator_cancelled'}),/event_identity_reused/);
      await s.append(a,randomUUID(),{kind:'cancelled',reason:'operator_cancelled'});
      assert.equal(await s.reserve(i),a); // Reply-loss retry after terminal status.
      assert.notEqual(await s.reserve({...i,action:'entry-2'}),a);
      assert.equal(await s2.reserve(i),a); // Old reply retry while its successor holds the wallet.
    });
    await t.test('signed bytes survive a cold connection before any broadcast',async () => {
      const i = intent(wallet()), id = await s.reserve(i); const f = await signed(s,id);
      const cold = await connect(); try {
        const recovered = await new Store(cold).unresolved(i.wallet); assert.equal(recovered.length,1);
        assert.deepEqual(recovered[0]!.projection.wire,f.wire); assert.equal(recovered[0]!.projection.sends,0);
        assert.equal((await s.inspect(id)).projection.tradingAuthorized,false);
      } finally { await cold.end(); }
      const p = await s.append(id,randomUUID(),{kind:'broadcast_started',wireHash:f.wire.wireHash,currentBlockHeight:100});
      assert.equal(p.phase,'unresolved'); assert.equal(p.sends,1);
      // Crash/timeout after the durable send marker and before a response.
      const p2 = (await s2.inspect(id)).projection; assert.equal(p2.phase,'unresolved'); assert.deepEqual(p2.wire,f.wire);
      await s2.append(id,randomUUID(),{kind:'submission_result',outcome:'accepted',wireHash:f.wire.wireHash,signatureBase64:f.wire.signatureBase64});
      assert.equal((await s.inspect(id)).projection.effects,null);
    });
    await t.test('different event identities cannot duplicate a state transition',async () => {
      const id = await s.reserve(intent(wallet())), q = quote(clock());
      const responses = await Promise.allSettled([s.append(id,randomUUID(),q),s2.append(id,randomUUID(),q)]);
      assert.equal(responses.filter(x => x.status==='fulfilled').length,1); assert.equal((await s.inspect(id)).sequence,1);
    });
    await t.test('failure or expiry retains reservation until linked replacement or cancellation',async () => {
      const i = intent(wallet()), id = await s.reserve(i); const f = await signed(s,id);
      await s.append(id,randomUUID(),expiry(clock(),f.wire));
      await assert.rejects(s2.reserve({...i,action:'other'}),/execution_one_active_wallet/);
      const replacement:Command = {kind:'replacement',targetVersion:i.targetVersion,riskRecheckHash:'b'.repeat(64),inventorySnapshotHash:'c'.repeat(64)};
      const p = await s.append(id,randomUUID(),replacement); assert.equal(p.attempt,1); assert.equal(p.wire,null);
      await assert.rejects(s.append(id,randomUUID(),{kind:'signed',wire:f.wire}),/illegal_transition/);
      await s.append(id,randomUUID(),{kind:'cancelled',reason:'target_obsolete'});
      assert.equal((await s.inspect(id)).projection.phase,'cancelled');
    });
    await t.test('confirmation, rollback and finality append history; original retry returns original receipt',async () => {
      const id = await s.reserve(intent(wallet())); const signedFixture = await signed(s,id);
      const e = {...effects(clock()),signatureBase64:signedFixture.wire.signatureBase64}, key = randomUUID();
      const original = await s.append(id,key,{kind:'confirmed',effects:e});
      const reversal = e.postings.map(x => ({...x,delta:String(-BigInt(x.delta))}));
      await s.append(id,randomUUID(),{kind:'rolled_back',signatureBase64:e.signatureBase64,originalEffectsHash:digest(e),reversal,evidenceHash:'c'.repeat(64)});
      assert.equal((await s.inspect(id)).projection.phase,'unresolved');
      assert.deepEqual(await s.append(id,key,{kind:'confirmed',effects:e}),original);
      const e2 = {...e,slot:81,blockHash:'d'.repeat(64)}; await s.append(id,randomUUID(),{kind:'confirmed',effects:e2});
      await s.append(id,randomUUID(),{kind:'finalized',signatureBase64:e2.signatureBase64,slot:e2.slot,blockHash:e2.blockHash,finalizedSnapshotHash:'a'.repeat(64)});
      const x = await s.inspect(id); assert.equal(x.projection.phase,'finalized'); assert.equal(x.sequence,7);
      const old = await c.query("SELECT payload FROM execution_journal WHERE intent_id=$1 AND payload->'command'->>'kind'='confirmed' ORDER BY sequence",[id]);
      assert.equal(old.rows.length,2); assert.equal(old.rows[0].payload.command.effects.slot,80);
    });
    await t.test('an interrupted SQL transaction publishes no partial journal/root; DB loss fails before any external work',async () => {
      const id = await s.reserve(intent(wallet())), doomed = await connect();
      // Error listeners are required when PostgreSQL terminates an idle client.
      doomed.on('error',() => {}); const pid = (await doomed.query('SELECT pg_backend_pid() AS pid')).rows[0].pid;
      await doomed.query('BEGIN');
      const root = (await doomed.query('SELECT * FROM execution_intent WHERE id=$1 FOR UPDATE',[id])).rows[0];
      const at = clock(), command = quote(at), projection = transition(root.intent,initial(root.created_at.toISOString()),command,at);
      const payload = {command,at,projection}, encoded = canonical(payload);
      await doomed.query(`INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
        VALUES($1,$2,1,$3,$4,$5,$6)`,[randomUUID(),id,root.head_hash,payload,encoded,sha(Buffer.from(root.head_hash+'\n'+encoded))]);
      assert.equal((await doomed.query('SELECT sequence FROM execution_intent WHERE id=$1',[id])).rows[0].sequence,1);
      await c.query('SELECT pg_terminate_backend($1)',[pid]); await doomed.end().catch(() => {});
      assert.equal((await s.inspect(id)).sequence,0);
      await assert.rejects(new Store(doomed).append(id,randomUUID(),quote(clock())));
      assert.equal((await s.inspect(id)).sequence,0);
      const p = await s.append(id,randomUUID(),quote(clock())); assert.equal(p.phase,'quoted');
    });
    await t.test('root/event tampering, premature release and funded authority are refused in SQL',async () => {
      const id = await s.reserve(intent(wallet())); await signed(s,id);
      for (const sql of ["UPDATE execution_intent SET phase='finalized' WHERE id=$1",'DELETE FROM execution_intent WHERE id=$1',
        'UPDATE execution_intent SET trading_authorized=true WHERE id=$1','DELETE FROM execution_journal WHERE intent_id=$1',
        "UPDATE execution_journal SET event_hash=repeat('0',64) WHERE intent_id=$1"]) await assert.rejects(c.query(sql,[id]));
      const row = (await c.query('SELECT * FROM execution_intent WHERE id=$1',[id])).rows[0];
      await assert.rejects(c.query(`INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
        VALUES($1,$2,$3,$4,$5,$6,$7)`,[randomUUID(),id,row.sequence+1,row.head_hash,{},canonical({}),'0'.repeat(64)]));
      assert.equal((await s.inspect(id)).projection.phase,'signed');
    });
    await t.test('one physical signature cannot be claimed by concurrent intents or reused after retirement',async () => {
      const f = fixtureWire('cross-intent-duplicate-fixture'), a = await s.reserve(intent(wallet())), b = await s2.reserve(intent(wallet()));
      for (const [store,id] of [[s,a],[s2,b]] as const) {
        await store.append(id,randomUUID(),quote(clock())); await store.append(id,randomUUID(),{kind:'simulated',candidate:f.candidate});
      }
      const keys = [randomUUID(),randomUUID()];
      const results = await Promise.allSettled([s.append(a,keys[0]!,{kind:'signed',wire:f.wire}),s2.append(b,keys[1]!,{kind:'signed',wire:f.wire})]);
      assert.equal(results.filter(r => r.status==='fulfilled').length,1);
      const winner = results[0]!.status==='fulfilled' ? a : b, loser = winner===a ? b : a;
      const key = winner===a ? keys[0]! : keys[1]!;
      assert.equal((await s.inspect(loser)).projection.phase,'simulated');
      assert.equal((await s.inspect(loser)).sequence,2);
      assert.equal((await s.append(winner,key,{kind:'signed',wire:f.wire})).phase,'signed');
      await s.append(winner,randomUUID(),expiry(clock(),f.wire));
      await s.append(winner,randomUUID(),{kind:'cancelled',reason:'target_obsolete'});
      await assert.rejects(s2.append(loser,randomUUID(),{kind:'signed',wire:f.wire}),/execution_physical_signature_once/);
      await assert.rejects(s.verifyStoredSignature(winner)); // Mechanical fake is never a cryptographic acceptance.
    });
    await t.test('published v0 signature verifies from durable original bytes, without financial acceptance',async () => {
      const published = JSON.parse(readFileSync(new URL('./fixtures/published-v0.json',import.meta.url),'utf8'));
      const id = await s.reserve({...intent(published.wallet),action:'published-v0-fixture'});
      await assert.rejects(s.verifyStoredSignature(id),/stored_signed_candidate_required/);
      const bytes = Buffer.from(published.transaction_base64,'base64'), unsigned = Buffer.from(bytes); unsigned.fill(0,1,65);
      await s.append(id,randomUUID(),quote(clock()));
      await s.append(id,randomUUID(),{kind:'simulated',candidate:{messageHash:published.message_sha256,unsignedWireHash:sha(unsigned),
        effectsHash:'4'.repeat(64),lastValidBlockHeight:100}});
      await s.append(id,randomUUID(),{kind:'signed',wire:{transactionBase64:published.transaction_base64,signatureBase64:published.signature_base64,wireHash:published.wire_sha256}});
      const proof = await s2.verifyStoredSignature(id);
      assert.equal(proof.signatureBase58,published.signature); assert.equal(proof.signatureVerified,true);
      assert.equal(proof.financialEffectsAccepted,false); assert.equal(proof.tradingAuthorized,false);
    });
    await t.test('every original active and terminal journal replays without an RPC or signer',async () => {
      const ids = (await c.query('SELECT id FROM execution_intent ORDER BY id')).rows;
      for (const r of ids) { const x = await s.inspect(r.id); assert.equal(x.projection.tradingAuthorized,false); }
      assert.ok(ids.length >= 7);
    });
  } finally { await c.end(); await other.end(); }
});
