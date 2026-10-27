/** Private signer primitive. Only the independent signer calls this after its
 * original DB gates, while all authority locks remain held. Never broadcasts. */
import { createPrivateKey,createPublicKey,sign } from 'node:crypto';
import { closeSync,constants,fstatSync,lstatSync,openSync,readSync } from 'node:fs';
import { dirname,isAbsolute,resolve } from 'node:path';
import { boundedBase64,canonical,exact,requireThat,sha,time,transition } from './journal.ts';
import type { Candidate,Wire } from './journal.ts';
import { replayHistory } from './history.ts';
import type { Root,Event } from './history.ts';
import { base58,decodeV0Message,verifySignedV0 } from './signature.ts';

function privateKey(path:string,wallet:string) {
  requireThat(isAbsolute(path) && resolve(path) === path,'signer_absolute_key_path');
  // No symlink in the configured path. Administrator-owned ancestors may be
  // shared but cannot be writable by another identity; the leaf is private.
  for (let p=dirname(path);;p=dirname(p)) {
    const s=lstatSync(p);
    requireThat(s.isDirectory() && !s.isSymbolicLink() && (s.uid === 0 || s.uid === process.getuid!())
      && (s.mode & 0o022) === 0,'signer_key_parent_permissions');
    if (p === dirname(p)) break;
  }
  const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  const raw=Buffer.alloc(4097);
  let bytes:Buffer|undefined;
  try {
    const s=fstatSync(fd);
    requireThat(s.isFile() && s.uid === process.getuid!() && (s.mode & 0o777) === 0o600 && s.nlink === 1
      && s.size > 0 && s.size <= 4096,'signer_key_file_permissions');
    let n=0,k=0; while ((k=readSync(fd,raw,n,raw.length-n,null)) > 0) {n+=k;requireThat(n<=4096,'signer_key_file_bound');}
    const values:unknown=JSON.parse(raw.subarray(0,n).toString('utf8'));
    requireThat(Array.isArray(values) && values.length === 64 && values.every(x => Number.isInteger(x) && x>=0 && x<=255),
      'signer_json_keypair_required');
    bytes=Buffer.from(values); values.fill(0);
    // RFC8410 PKCS8 Ed25519 seed. Derive rather than trust the public half.
    const der=Buffer.concat([Buffer.from('302e020100300506032b657004220420','hex'),bytes.subarray(0,32)]);
    try {
      const key=createPrivateKey({key:der,format:'der',type:'pkcs8'});
      const pub=createPublicKey(key).export({format:'der',type:'spki'}).subarray(-32);
      requireThat(pub.equals(bytes.subarray(32)) && base58(pub) === wallet,'signer_derived_wallet_mismatch');
      return key;
    } finally {der.fill(0);}
  } finally {raw.fill(0);bytes?.fill(0);closeSync(fd);}
}

export function signOriginal(root:Root,events:Event[],expected:Candidate & {wallet:string;quoteHash:string},
  unsignedBase64:string,at:string,keyPath:string) {
  exact(expected,['wallet','quoteHash','messageHash','unsignedWireHash','effectsHash','lastValidBlockHeight']);
  const projection=replayHistory(root,events);
  requireThat(projection.phase === 'simulated' && root.sequence < 128 && projection.candidate && projection.quote
    && expected.wallet === root.wallet && projection.quote.quoteHash === expected.quoteHash
    && canonical(projection.candidate) === canonical({messageHash:expected.messageHash,unsignedWireHash:expected.unsignedWireHash,
      effectsHash:expected.effectsHash,lastValidBlockHeight:expected.lastValidBlockHeight}),'signer_original_candidate_required');
  const unsigned=boundedBase64(unsignedBase64,1232), message=unsigned.subarray(65);
  requireThat(unsigned[0] === 1 && unsigned.subarray(1,65).equals(Buffer.alloc(64))
    && sha(unsigned) === expected.unsignedWireHash && sha(message) === expected.messageHash
    && decodeV0Message(message).payer === root.wallet,'signer_exact_unsigned_candidate_required');
  // Exercise the exact signed transition (including original quote freshness)
  // before reading a key. A placeholder is structural only, never persisted.
  const placeholder=Buffer.from(unsigned);placeholder.fill(1,1,65);
  transition(root.intent,projection,{kind:'signed',wire:{transactionBase64:placeholder.toString('base64'),
    signatureBase64:placeholder.subarray(1,65).toString('base64'),wireHash:sha(placeholder)}},at);
  requireThat(time(at)<=Date.now() && Date.now()<time(projection.quote.expiresAt),'signer_current_crypto_clock_required');
  const key=privateKey(keyPath,root.wallet);
  requireThat(Date.now()<time(projection.quote.expiresAt),'signer_current_crypto_clock_required');
  const signature=sign(null,message,key);
  requireThat(Date.now()<time(projection.quote.expiresAt),'signer_current_crypto_clock_required');
  const signed=Buffer.concat([Buffer.from([1]),signature,message]);
  const wire:Wire={transactionBase64:signed.toString('base64'),signatureBase64:signature.toString('base64'),wireHash:sha(signed)};
  verifySignedV0(wire,expected);
  const command={kind:'signed' as const,wire}, payload={command,at,projection:transition(root.intent,projection,command,at)};
  return {wire,payload,canonical_payload:canonical(payload),event_hash:sha(Buffer.from(root.head_hash+'\n'+canonical(payload)))};
}
