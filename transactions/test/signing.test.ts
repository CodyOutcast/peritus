/** Public RFC8032 fixture key only, written to an isolated private directory.
 * These signatures prove mechanics, never a real wallet or financial authority. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync,linkSync,mkdtempSync,rmSync,symlinkSync,unlinkSync,writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { canonical,digest,identity,initial,sha,transition } from '../src/journal.ts';
import { signOriginal } from '../src/signing.ts';
import { base58,verifySignedV0 } from '../src/signature.ts';
import type { Root,Event } from '../src/history.ts';
import { intent } from './fixtures.ts';
const now=new Date().toISOString();
const seed=Buffer.from('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60','hex');
const pub=Buffer.from('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a','hex');
function fixture() {
  const wallet=base58(pub),i=intent(wallet),message=Buffer.concat([Buffer.from([128,1,0,0,1]),pub,Buffer.alloc(32,3),Buffer.from([0,0])]);
  const unsigned=Buffer.concat([Buffer.from([1]),Buffer.alloc(64),message]);
  const candidate={messageHash:sha(message),unsignedWireHash:sha(unsigned),effectsHash:i.expectedEffectsHash,lastValidBlockHeight:100};
  const quote={quoteHash:digest('original build'),quotedAt:now,expiresAt:new Date(Date.parse(now)+5000).toISOString()};
  const root:Root={id:'00000000-0000-4000-8000-000000000099',identity_hash:identity(i),wallet,intent:i,intent_hash:digest(i),
    created_at:now,phase:'reserved',sequence:0,head_hash:digest(i),trading_authorized:false};
  const events:Event[]=[];let p=initial(now);
  for (const command of [{kind:'quoted' as const,quote},{kind:'simulated' as const,candidate}]) {
    p=transition(i,p,command,now);const payload={command,at:now,projection:p};
    events.push({id:String(events.length),intent_id:root.id,sequence:++root.sequence,previous_hash:root.head_hash,
      payload,canonical_payload:'',event_hash:''});
    const e=events.at(-1)!;e.canonical_payload=canonical(payload);e.event_hash=sha(Buffer.from(e.previous_hash+'\n'+e.canonical_payload));
    root.head_hash=e.event_hash;root.phase=p.phase;
  }
  return {root,events,expected:{...candidate,wallet,quoteHash:quote.quoteHash},unsignedBase64:unsigned.toString('base64')};
}
function keyFixture(fn:(key:string,directory:string) => void) {
  const directory=mkdtempSync(join(homedir(),'.peritus-public-rfc-sign-test-'));chmodSync(directory,0o700);
  const key=join(directory,'public-rfc8032.json');writeFileSync(key,JSON.stringify([...seed,...pub]),{mode:0o600});
  try {fn(key,directory);} finally {rmSync(directory,{recursive:true,force:true});}
}
test('exact original v0 candidate signs deterministically with public test key, shared journal and independent verifier',() => keyFixture(key => {
  const f=fixture(),out=signOriginal(f.root,f.events,f.expected,f.unsignedBase64,now,key);
  const checked=verifySignedV0(out.wire,f.expected);
  assert.equal(checked.signatureVerified,true);assert.equal(out.payload.projection.phase,'signed');
  assert.equal(out.payload.projection.tradingAuthorized,false);
  assert.deepEqual(signOriginal(f.root,f.events,f.expected,f.unsignedBase64,now,key),out);
}));
test('wrong journal, unsigned candidate, effects, payer, quote and clock fail before any key read',() => {
  const original=fixture();
  for (const fault of ['head','event','effects','payer','quote','wire','expired']) {
    const f=structuredClone(original);let at=now;
    if (fault==='head') f.root.head_hash='0'.repeat(64);
    if (fault==='event') f.events[0]!.payload.projection.phase='simulated';
    if (fault==='effects') f.expected.effectsHash='0'.repeat(64);
    if (fault==='payer') f.expected.wallet=base58(Buffer.alloc(32,2));
    if (fault==='quote') f.expected.quoteHash='0'.repeat(64);
    if (fault==='wire') f.unsignedBase64=Buffer.from([1,2,3]).toString('base64');
    if (fault==='expired') at=new Date(Date.parse(now)+5000).toISOString();
    assert.throws(() => signOriginal(f.root,f.events,f.expected,f.unsignedBase64,at,'/missing-key-must-not-be-read'),
      /journal_|signer_original|signer_exact|signing_candidate_or_clock/);
  }
});
test('key permissions, symlink, hardlink, public half and derived address cannot be supplied by caller claims',() => keyFixture((key,directory) => {
  const f=fixture(),run=(path=key) => signOriginal(f.root,f.events,f.expected,f.unsignedBase64,now,path);
  chmodSync(key,0o644);assert.throws(run,/key_file_permissions/);chmodSync(key,0o600);
  const alias=join(directory,'alias');symlinkSync(key,alias);assert.throws(() => run(alias));
  const hardlink=join(directory,'hardlink');linkSync(key,hardlink);assert.throws(run,/key_file_permissions/);unlinkSync(hardlink);
  writeFileSync(key,JSON.stringify([...seed,...Buffer.alloc(32)]));assert.throws(run,/derived_wallet_mismatch/);
  writeFileSync(key,'[1,2,3]');assert.throws(run,/json_keypair/);
}));
