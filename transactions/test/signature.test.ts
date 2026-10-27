import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { base58,decodeV0Message,unbase58,verifyEd25519,verifySignedV0 } from '../src/signature.ts';
import { sha } from '../src/journal.ts';
import { fixtureWire } from './fixtures.ts';
const published = JSON.parse(readFileSync(new URL('./fixtures/published-v0.json',import.meta.url),'utf8'));
function inputs() {
  const bytes = Buffer.from(published.transaction_base64,'base64'), unsigned = Buffer.from(bytes); unsigned.fill(0,1,65);
  return {wire:{transactionBase64:published.transaction_base64,signatureBase64:published.signature_base64,wireHash:published.wire_sha256},
    expected:{wallet:published.wallet,messageHash:published.message_sha256,unsignedWireHash:sha(unsigned)}};
}
test('published signed v0 transaction verifies exact bytes, payer and signature without producing authority',() => {
  const {wire,expected} = inputs(), verified = verifySignedV0(wire,expected);
  assert.equal(verified.signatureBase58,published.signature); assert.equal(verified.signatureVerified,true);
  assert.equal(verified.layout.version,0); assert.ok(verified.layout.instructions.length > 0);
  assert.ok(verified.layout.lookups.length > 0); assert.equal(verified.layout.payer,published.wallet);
  assert.equal(verified.signingAuthorized,false); assert.equal(verified.financialEffectsAccepted,false); assert.equal(verified.tradingAuthorized,false);
});
test('RFC8032 public verification vector and malformed variants, no private key in the fixture',() => {
  const key = Buffer.from('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a','hex');
  const signature = Buffer.from('e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b','hex');
  assert.equal(verifyEd25519(key,Buffer.alloc(0),signature),true);
  assert.equal(verifyEd25519(key,Buffer.from([1]),signature),false);
  const altered = Buffer.from(signature); altered[0]! ^= 1;
  assert.equal(verifyEd25519(key,Buffer.alloc(0),altered),false);
  const weak = Buffer.alloc(32); weak[0] = 1; const forged = Buffer.alloc(64); forged[0] = 1;
  assert.equal(verifyEd25519(weak,Buffer.alloc(0),forged),false);
  assert.throws(() => verifyEd25519(key.subarray(1),Buffer.alloc(0),signature));
  const noncanonical = Buffer.alloc(32,255); noncanonical[0] = 237; noncanonical[31] = 127; // y = 2^255-19
  assert.equal(verifyEd25519(noncanonical,Buffer.alloc(0),signature),false);
  const largeScalar = Buffer.from(signature); largeScalar.fill(255,32);
  assert.equal(verifyEd25519(key,Buffer.alloc(0),largeScalar),false);
});
test('wire, signature metadata, candidate, payer, and message changes are rejected independently',() => {
  const {wire,expected} = inputs();
  assert.throws(() => verifySignedV0({...wire,wireHash:'0'.repeat(64)},expected));
  assert.throws(() => verifySignedV0({...wire,signatureBase64:Buffer.alloc(64,1).toString('base64')},expected));
  assert.throws(() => verifySignedV0(wire,{...expected,wallet:'11111111111111111111111111111111'}));
  assert.throws(() => verifySignedV0(wire,{...expected,messageHash:'0'.repeat(64)}));
  assert.throws(() => verifySignedV0(wire,{...expected,unsignedWireHash:'0'.repeat(64)}));
  const bytes = Buffer.from(wire.transactionBase64,'base64'); bytes[1]! ^= 1;
  assert.throws(() => verifySignedV0({...wire,transactionBase64:bytes.toString('base64'),signatureBase64:bytes.subarray(1,65).toString('base64'),wireHash:sha(bytes)},expected),/invalid_ed25519/);
  const message = Buffer.from(wire.transactionBase64,'base64'); message[100]! ^= 1;
  const unsigned = Buffer.from(message); unsigned.fill(0,1,65);
  assert.throws(() => verifySignedV0({...wire,transactionBase64:message.toString('base64'),wireHash:sha(message)},
    {...expected,messageHash:sha(message.subarray(65)),unsignedWireHash:sha(unsigned)}),/invalid_ed25519|payer_mismatch/);
});
test('strict message reader rejects truncation, trailing bytes, unsupported versions and compact aliases',() => {
  const message = Buffer.from(published.transaction_base64,'base64').subarray(65);
  for (const end of [0,1,4,5,37,message.length-1]) assert.throws(() => decodeV0Message(message.subarray(0,end)));
  assert.throws(() => decodeV0Message(Buffer.concat([message,Buffer.from([0])])),/trailing/);
  for (const version of [0,129,255]) {const x = Buffer.from(message); x[0] = version; assert.throws(() => decodeV0Message(x));}
  const bad = Buffer.from(message); bad[1] = 2; assert.throws(() => decodeV0Message(bad),/one_writable_payer/);
  const alias = Buffer.concat([message.subarray(0,4),Buffer.from([message[4]!|128,0]),message.subarray(5)]);
  assert.throws(() => decodeV0Message(alias),/noncanonical/);
  assert.throws(() => decodeV0Message(Buffer.from([128,1,0,0,255,255,4])),/overflow/);
});
test('instruction indexes, static privileges and lookup vectors are fully bounded',() => {
  const prefix = Buffer.concat([Buffer.from([128,1,0,1,2]),Buffer.alloc(32,1),Buffer.alloc(32,2),Buffer.alloc(32,3)]);
  const instruction = Buffer.from([1,1,2,0,2,0]); // one program-1 instruction; accounts 0 and loaded 2; empty data
  const table = Buffer.concat([Buffer.from([1]),Buffer.alloc(32,4),Buffer.from([1,0,0])]);
  const good = Buffer.concat([prefix,instruction,table]); assert.equal(decodeV0Message(good).resolvedAccountCount,3);
  const readonly = Buffer.from(good); readonly[3] = 2; assert.throws(() => decodeV0Message(readonly),/header/);
  const alias = Buffer.from(good); alias.copy(alias,37,5,37); assert.throws(() => decodeV0Message(alias),/duplicate_static/);
  const program = Buffer.from(good); program[prefix.length+1] = 2; assert.throws(() => decodeV0Message(program),/static_program/);
  const account = Buffer.from(good); account[prefix.length+4] = 3; assert.throws(() => decodeV0Message(account),/account_index/);
  const duplicate = Buffer.concat([prefix,instruction,Buffer.from([1]),Buffer.alloc(32,4),Buffer.from([1,0,1,0])]);
  assert.throws(() => decodeV0Message(duplicate),/duplicate_lookup/);
  const empty = Buffer.concat([prefix,instruction,Buffer.from([1]),Buffer.alloc(32,4),Buffer.from([0,0])]);
  assert.throws(() => decodeV0Message(empty),/empty_or_duplicate/);
});
test('base58 has exact canonical widths and round trips raw zero, payer and signature bytes',() => {
  for (const bytes of [Buffer.alloc(32),Buffer.alloc(64),Buffer.alloc(32,255),unbase58(published.wallet,32),unbase58(published.signature,64)])
    assert.deepEqual(unbase58(base58(bytes),bytes.length as 32|64),bytes);
  for (const value of ['0','1'.repeat(33),'O'.repeat(32),'1'.repeat(89)]) assert.throws(() => unbase58(value,32));
});
test('noncryptographic journal fixtures remain unaccepted by the independent verifier',() => {
  const {wire,candidate} = fixtureWire(); const wallet = base58(Buffer.alloc(32,1));
  assert.throws(() => verifySignedV0(wire,{wallet,...candidate}),/invalid_ed25519/);
});
