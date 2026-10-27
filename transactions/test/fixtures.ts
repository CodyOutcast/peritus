/** Labeled, noncryptographic transaction fixtures. No key or signing occurs. */
import { digest,sha } from '../src/journal.ts';
import type { Candidate,Command,Effects,Intent,Wire } from '../src/journal.ts';
export const now = '2026-10-23T00:00:00.000Z';
export function intent(wallet = '11111111111111111111111111111111'): Intent {
  return {version:'execution_intent_v1',wallet,release:'00000000-0000-4000-8000-000000000001',targetVersion:'1'.repeat(64),
    mint:'22222222222222222222222222222222',side:'buy',action:'entry-1',policyHash:'2'.repeat(64),riskHash:'3'.repeat(64),
    amount:'100',minimumOutput:'50',reservedLamports:'120',reservedTokenUnits:'0',expectedEffectsHash:'4'.repeat(64),
    limits:{maximumNetworkLamports:'10',maximumRentLamports:'5',maximumTipLamports:'5'}};
}
export function fixtureWire(seed: number | string = 1): {candidate:Candidate;wire:Wire} {
  const seedBytes = typeof seed === 'number' ? Buffer.alloc(32,seed) : Buffer.from(sha(Buffer.from(seed)),'hex');
  const message = Buffer.concat([Buffer.from([128,1,0,0,1]),seedBytes,seedBytes,Buffer.from([0,0])]);
  const unsigned = Buffer.concat([Buffer.from([1]),Buffer.alloc(64),message]);
  const sig = typeof seed === 'number' ? Buffer.alloc(64,seed+1) : Buffer.concat([seedBytes,seedBytes]);
  const signed = Buffer.concat([Buffer.from([1]),sig,message]);
  return {candidate:{messageHash:sha(message),unsignedWireHash:sha(unsigned),effectsHash:'4'.repeat(64),lastValidBlockHeight:100},
    wire:{transactionBase64:signed.toString('base64'),signatureBase64:sig.toString('base64'),wireHash:sha(signed)}};
}
export function quote(at = now): Command {
  return {kind:'quoted',quote:{quoteHash:digest('quote'),quotedAt:at,expiresAt:new Date(Date.parse(at)+5000).toISOString()}};
}
export function effects(at = now): Effects {
  return {signatureBase64:fixtureWire().wire.signatureBase64,slot:80,blockHash:'5'.repeat(64),observedAt:at,snapshotHash:'6'.repeat(64),
    inputUnits:'100',outputUnits:'50',networkLamports:'10',rentLamports:'5',tipLamports:'5',postings:[
      {asset:'SOL',account:'wallet:cash',delta:'-120'},{asset:'SOL',account:'external:swap',delta:'100'},
      {asset:'SOL',account:'external:fees',delta:'20'},
      {asset:intent().mint,account:'wallet:token',delta:'50'},{asset:intent().mint,account:'external:swap',delta:'-50'}]};
}
export function expiry(at = now, wire = fixtureWire().wire): Command {
  return {kind:'expired_unlanded',proof:{signatureBase64:wire.signatureBase64,finalizedBlockHeight:101,
    historySearched:true,signatureAbsent:true,transactionAbsent:true,walletSnapshotHash:'a'.repeat(64),snapshotComplete:true,
    snapshotSlot:90,observedAt:at}};
}
