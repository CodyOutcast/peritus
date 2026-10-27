/** Independent public-byte verification only. Never reads a key or signs/sends.
 * Valid signatures establish transaction identity, not authorized instructions,
 * financial effects, lookup contents, recent blockhash validity or activation.
 */
import { createPublicKey,verify } from 'node:crypto';
import { boundedBase64,exact,requireThat,sha } from './journal.ts';
import type { Wire } from './journal.ts';
const alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
export function base58(bytes:Uint8Array): string {
  requireThat(bytes.length > 0 && bytes.length <= 64,'base58_size');
  let n = 0n; for (const b of bytes) n = n*256n + BigInt(b);
  let text = ''; while (n) {text = alphabet[Number(n%58n)]! + text; n /= 58n;}
  let zero = 0; while (zero < bytes.length && bytes[zero] === 0) zero++;
  return '1'.repeat(zero) + text;
}
export function unbase58(text:string,length:32|64): Buffer {
  requireThat(typeof text === 'string' && text.length > 0 && text.length <= 88,'base58_text_bound');
  let n = 0n; for (const c of text) { const value = alphabet.indexOf(c); requireThat(value >= 0,'base58_alphabet'); n = n*58n + BigInt(value); }
  const out = Buffer.alloc(length); for (let k=length-1;k>=0;k--) {out[k] = Number(n%256n); n /= 256n;}
  requireThat(n === 0n && base58(out) === text,'base58_canonical_size'); return out;
}
class Reader {
  readonly bytes:Buffer; offset = 0;
  constructor(bytes:Buffer) {this.bytes = bytes;}
  take(size:number): Buffer {
    requireThat(this.offset+size <= this.bytes.length,'v0_truncated');
    const out = this.bytes.subarray(this.offset,this.offset+size); this.offset += size; return out;
  }
  byte(): number {return this.take(1)[0]!;}
  short(): number {
    let n = 0;
    for (let k=0;k<3;k++) {
      const b = this.byte(); requireThat(k !== 2 || b <= 3,'compact_u16_overflow'); n += (b & 127)*2**(7*k);
      if (b < 128) {requireThat(k === 0 || b !== 0,'compact_u16_noncanonical'); return n;}
    }
    throw Error('compact_u16_unterminated');
  }
}
export interface CompiledInstruction {programIdIndex:number;accounts:number[];dataBase64:string}
export interface Lookup {key:string;writableIndexes:number[];readonlyIndexes:number[]}
export interface V0Layout {
  version:0; payer:string; staticAccounts:string[]; readonlyUnsigned:number;
  blockhash:string; instructions:CompiledInstruction[];lookups:Lookup[];resolvedAccountCount:number;
}
export function decodeV0Message(bytes:Buffer): V0Layout {
  requireThat(bytes.length > 0 && bytes.length <= 1167,'v0_message_size'); const r = new Reader(bytes);
  requireThat(r.byte() === 128,'only_v0_message_supported');
  requireThat(r.byte() === 1 && r.byte() === 0,'one_writable_payer_required');
  const readonlyUnsigned = r.byte(), count = r.short();
  requireThat(count >= 1 && count <= 64 && readonlyUnsigned <= count-1,'v0_static_header_bounds');
  const staticAccounts = Array.from({length:count},() => base58(r.take(32)));
  requireThat(new Set(staticAccounts).size === count,'v0_duplicate_static_keys');
  const blockhash = base58(r.take(32)), instructionCount = r.short(); requireThat(instructionCount <= 26,'v0_instruction_bound');
  const instructions:CompiledInstruction[] = [];
  for (let k=0;k<instructionCount;k++) {
    const programIdIndex = r.byte(), accounts = [...r.take(r.short())], dataBase64 = r.take(r.short()).toString('base64');
    requireThat(programIdIndex > 0 && programIdIndex < count,'v0_static_program_required');
    instructions.push({programIdIndex,accounts,dataBase64});
  }
  const tableCount = r.short(); requireThat(tableCount <= 64,'v0_lookup_bound'); const lookups:Lookup[] = [];
  let resolvedAccountCount = count;
  for (let k=0;k<tableCount;k++) {
    const key = base58(r.take(32)), writableIndexes = [...r.take(r.short())], readonlyIndexes = [...r.take(r.short())];
    const all = [...writableIndexes,...readonlyIndexes];
    requireThat(all.length > 0 && new Set(all).size === all.length,'v0_empty_or_duplicate_lookup_indexes');
    requireThat(!lookups.some(x => x.key === key),'v0_duplicate_lookup_table');
    resolvedAccountCount += all.length; requireThat(resolvedAccountCount <= 64,'v0_resolved_account_bound');
    lookups.push({key,writableIndexes,readonlyIndexes});
  }
  requireThat(r.offset === bytes.length,'v0_trailing_bytes');
  requireThat(instructions.every(i => i.accounts.every(a => a < resolvedAccountCount)),'v0_account_index_out_of_bounds');
  return {version:0,payer:staticAccounts[0]!,staticAccounts,readonlyUnsigned,blockhash,instructions,lookups,resolvedAccountCount};
}
function littleEndian(bytes:Buffer): bigint {
  let n = 0n; for (let i=bytes.length-1;i>=0;i--) n = n*256n + BigInt(bytes[i]!); return n;
}
function canonicalPoint(bytes:Buffer): boolean {
  const y = littleEndian(bytes) & ((1n<<255n)-1n), p = (1n<<255n)-19n;
  return y < p && y !== 0n && y !== 1n && y !== p-1n;
}
export function verifyEd25519(publicKey:Buffer,message:Buffer,signature:Buffer): boolean {
  requireThat(publicKey.length === 32 && signature.length === 64 && message.length <= 1232,'ed25519_input_bounds');
  const order = (1n<<252n)+27742317777372353535851937790883648493n;
  if (!canonicalPoint(publicKey) || !canonicalPoint(signature.subarray(0,32)) || littleEndian(signature.subarray(32)) >= order) return false;
  // RFC8410 SubjectPublicKeyInfo, id-Ed25519; no private material is accepted.
  const key = createPublicKey({key:Buffer.concat([Buffer.from('302a300506032b6570032100','hex'),publicKey]),format:'der',type:'spki'});
  return verify(null,message,key,signature);
}
export interface VerifiedV0Signature {
  version:'verified_v0_signature_v1';wallet:string;signatureBase58:string;signatureBase64:string;
  wireHash:string;messageHash:string;unsignedWireHash:string;signatureVerified:true;layout:V0Layout;
  signingAuthorized:false;financialEffectsAccepted:false;tradingAuthorized:false;
}
export function verifySignedV0(wire:Wire,expected:{wallet:string;messageHash:string;unsignedWireHash:string}): VerifiedV0Signature {
  exact(wire,['transactionBase64','signatureBase64','wireHash']);
  const bytes = boundedBase64(wire.transactionBase64,1232), sig = boundedBase64(wire.signatureBase64,64);
  requireThat(bytes[0] === 1 && sig.length === 64 && sig.some(x => x !== 0) && bytes.subarray(1,65).equals(sig),'single_signed_v0_envelope');
  requireThat(sha(bytes) === wire.wireHash,'signed_wire_hash');
  const message = bytes.subarray(65), layout = decodeV0Message(message), messageHash = sha(message);
  const unsigned = Buffer.from(bytes); unsigned.fill(0,1,65); const unsignedWireHash = sha(unsigned);
  requireThat(layout.payer === expected.wallet && base58(unbase58(expected.wallet,32)) === expected.wallet,'signed_payer_mismatch');
  requireThat(messageHash === expected.messageHash && unsignedWireHash === expected.unsignedWireHash,'signed_candidate_changed');
  requireThat(verifyEd25519(unbase58(layout.payer,32),message,sig),'invalid_ed25519_signature');
  return {version:'verified_v0_signature_v1',wallet:layout.payer,signatureBase58:base58(sig),signatureBase64:wire.signatureBase64,
    wireHash:wire.wireHash,messageHash,unsignedWireHash,signatureVerified:true,layout,
    signingAuthorized:false,financialEffectsAccepted:false,tradingAuthorized:false};
}
