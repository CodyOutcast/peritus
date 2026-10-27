/** Durable order mechanics. No wallet key, signer, RPC client or funded authority.
 * Wire envelopes below are structural evidence, not signature/effect acceptance.
 * The future signer and submitter must independently authorize every use.
 */
import { createHash } from 'node:crypto';

export class JournalError extends Error {}
export function requireThat(ok: unknown, reason: string): asserts ok {
  if (!ok) throw new JournalError(reason);
}
export function canonical(value: unknown): string {
  if (value === null || typeof value === 'boolean' || typeof value === 'string') return JSON.stringify(value);
  if (typeof value === 'number') {
    requireThat(Number.isSafeInteger(value), 'integer_json_required'); return String(value);
  }
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  requireThat(typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype, 'plain_json_required');
  return '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + canonical((value as Record<string, unknown>)[k])).join(',') + '}';
}
export const digest = (value: unknown): string => sha(Buffer.from(canonical(value)));
export const sha = (bytes: Uint8Array): string => createHash('sha256').update(bytes).digest('hex');
export const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
export const address = (v: unknown): v is string => typeof v === 'string' && /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(v);
export function units(value: unknown): bigint {
  requireThat(typeof value === 'string' && /^(0|[1-9][0-9]{0,19})$/.test(value), 'raw_units_required');
  const n = BigInt(value); requireThat(n <= 18446744073709551615n, 'u64_bound'); return n;
}
export function time(value: unknown): number {
  requireThat(typeof value === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(value), 'utc_clock_required');
  const n = Date.parse(value); requireThat(Number.isFinite(n) && new Date(n).toISOString() === value, 'valid_clock_required'); return n;
}
export function integer(n: unknown): asserts n is number {
  requireThat(typeof n === 'number' && Number.isSafeInteger(n) && n >= 0, 'nonnegative_integer_required');
}
export function exact(obj: object, keys: string[]): void {
  requireThat(canonical(Object.keys(obj).sort()) === canonical(keys.sort()), 'unexpected_or_missing_fields');
}
export interface Intent {
  version: 'execution_intent_v1'|'execution_intent_v2'; wallet: string; release: string; targetVersion: string; mint: string;
  side: 'buy' | 'sell'; action: string; policyHash: string; riskHash: string;
  amount: string; minimumOutput: string; reservedLamports: string; reservedTokenUnits: string;
  expectedEffectsHash: string; limits: { maximumNetworkLamports: string; maximumRentLamports: string; maximumTipLamports: string };
}
export function validateIntent(i: Intent): void {
  exact(i, ['version','wallet','release','targetVersion','mint','side','action','policyHash','riskHash','amount','minimumOutput',
    'reservedLamports','reservedTokenUnits','expectedEffectsHash','limits']);
  requireThat(['execution_intent_v1','execution_intent_v2'].includes(i.version) && address(i.wallet) && address(i.mint), 'intent_identity');
  requireThat(/^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(i.release), 'release_uuid');
  requireThat(hash(i.targetVersion) && hash(i.policyHash) && hash(i.riskHash) && hash(i.expectedEffectsHash), 'intent_hashes');
  requireThat((i.side === 'buy' || i.side === 'sell') && /^[a-z0-9_-]{1,64}$/.test(i.action), 'intent_action');
  requireThat(units(i.amount) > 0n && units(i.minimumOutput) > 0n, 'intent_amount');
  units(i.reservedLamports); units(i.reservedTokenUnits);
  exact(i.limits, ['maximumNetworkLamports','maximumRentLamports','maximumTipLamports']);
  for (const x of Object.values(i.limits)) units(x);
  const fees = units(i.limits.maximumNetworkLamports) + units(i.limits.maximumRentLamports) + units(i.limits.maximumTipLamports);
  requireThat(units(i.reservedLamports) >= fees + (i.side === 'buy' ? units(i.amount) : 0n), 'cash_reservation');
  requireThat(units(i.reservedTokenUnits) === (i.side === 'sell' ? units(i.amount) : 0n), 'token_reservation');
}
export function identity(i: Intent): string {
  validateIntent(i); return digest([i.wallet,i.release,i.targetVersion,i.mint,i.side,i.action]);
}
export interface Quote { quoteHash: string; quotedAt: string; expiresAt: string }
export interface Candidate { messageHash: string; unsignedWireHash: string; effectsHash: string; lastValidBlockHeight: number }
export interface Wire { transactionBase64: string; signatureBase64: string; wireHash: string }
export interface Posting { asset: string; account: string; delta: string }
export interface Effects {
  signatureBase64: string; slot: number; blockHash: string; observedAt: string; snapshotHash: string;
  inputUnits: string; outputUnits: string; networkLamports: string; rentLamports: string; tipLamports: string;
  postings: Posting[];
}
export interface Expiry {
  signatureBase64: string; finalizedBlockHeight: number; historySearched: true; signatureAbsent: true;
  transactionAbsent: true; walletSnapshotHash: string; snapshotComplete: true; snapshotSlot: number; observedAt: string;
}
export type Command =
  | { kind: 'quoted'; quote: Quote }
  | { kind: 'simulated'; candidate: Candidate }
  | { kind: 'signed'; wire: Wire }
  | { kind: 'broadcast_started'; wireHash: string; currentBlockHeight: number }
  | { kind: 'submission_result'; outcome: 'accepted' | 'unknown' | 'rejected'; wireHash: string; signatureBase64: string }
  | { kind: 'confirmed'; effects: Effects }
  | { kind: 'finalized'; signatureBase64: string; blockHash: string; slot: number; finalizedSnapshotHash: string }
  | { kind: 'rolled_back'; signatureBase64: string; originalEffectsHash: string; reversal: Posting[]; evidenceHash: string }
  | { kind: 'chain_failed'; signatureBase64: string; finalized: true; errorHash: string; walletSnapshotHash: string }
  | { kind: 'expired_unlanded'; proof: Expiry }
  | { kind: 'replacement'; targetVersion: string; riskRecheckHash: string; inventorySnapshotHash: string }
  | { kind: 'cancelled'; reason: 'target_obsolete' | 'admission_denied' | 'operator_cancelled' };
export type Phase = 'reserved' | 'quoted' | 'simulated' | 'signed' | 'unresolved' | 'confirmed' | 'finalized' | 'failed' | 'expired' | 'cancelled';
export interface Projection {
  version: 'execution_projection_v1'; phase: Phase; attempt: number; sends: number; lastAt: string;
  quote: Quote | null; candidate: Candidate | null; wire: Wire | null; effects: Effects | null;
  // Journal mechanics never confer financial or signing authority.
  tradingAuthorized: false; discrepancies: string[]; retiredWireHashes: string[];
}
export function initial(at: string): Projection {
  time(at); return { version:'execution_projection_v1', phase:'reserved', attempt:0, sends:0, lastAt:at,
    quote:null, candidate:null, wire:null, effects:null, tradingAuthorized:false, discrepancies:[], retiredWireHashes:[] };
}
export function boundedBase64(text: string, max: number): Buffer {
  requireThat(typeof text === 'string' && text.length <= Math.ceil(max/3)*4, 'bounded_base64');
  const b = Buffer.from(text,'base64'); requireThat(b.toString('base64') === text && b.length > 0 && b.length <= max, 'canonical_base64'); return b;
}
export function structuralWire(w: Wire, c: Candidate): void {
  exact(w, ['transactionBase64','signatureBase64','wireHash']);
  const b = boundedBase64(w.transactionBase64,1232), sig = boundedBase64(w.signatureBase64,64);
  requireThat(sig.length === 64 && sig.some(x => x !== 0) && b[0] === 1 && b.length >= 104, 'single_signature_wire');
  requireThat(b.subarray(1,65).equals(sig) && sha(b) === w.wireHash, 'wire_signature_or_hash');
  requireThat(b[65] === 128 && b[66] === 1, 'single_payer_v0_message');
  requireThat(sha(b.subarray(65)) === c.messageHash, 'signed_message_changed');
  const unsigned = Buffer.from(b); unsigned.fill(0,1,65);
  requireThat(sha(unsigned) === c.unsignedWireHash, 'unsigned_candidate_changed');
}
function postings(rows: Posting[]): void {
  requireThat(Array.isArray(rows) && rows.length >= 2 && rows.length <= 256, 'postings_bound');
  const sums = new Map<string,bigint>(), seen = new Set<string>();
  for (const r of rows) {
    exact(r,['asset','account','delta']);
    requireThat((r.asset === 'SOL' || address(r.asset)) && /^[a-z0-9:_-]{1,128}$/.test(r.account), 'posting_identity');
    requireThat(/^-?[1-9][0-9]{0,19}$/.test(r.delta) && BigInt(r.delta) <= 18446744073709551615n && BigInt(r.delta) >= -18446744073709551615n, 'posting_delta');
    const key = r.asset + ':' + r.account; requireThat(!seen.has(key),'duplicate_posting_account'); seen.add(key);
    sums.set(r.asset,(sums.get(r.asset) ?? 0n) + BigInt(r.delta));
  }
  requireThat([...sums.values()].every(x => x === 0n), 'unbalanced_asset_postings');
}
function sameSignature(p: Projection, signature: string): void { requireThat(p.wire && signature === p.wire.signatureBase64, 'original_signature_required'); }
export function transition(i: Intent, previous: Projection, c: Command, at: string): Projection {
  validateIntent(i); requireThat(time(at) >= time(previous.lastAt), 'journal_clock_reversal');
  requireThat(Buffer.byteLength(canonical(c)) <= 32768, 'command_bound');
  const p: Projection = structuredClone(previous);
  const phase = (...allowed: Phase[]) => requireThat(allowed.includes(p.phase), 'illegal_transition_' + p.phase + '_' + c.kind);
  switch (c.kind) {
    case 'quoted': {
      exact(c,['kind','quote']); exact(c.quote,['quoteHash','quotedAt','expiresAt']); phase('reserved');
      requireThat(hash(c.quote.quoteHash) && time(c.quote.quotedAt) <= time(at) && time(at) < time(c.quote.expiresAt)
        && time(c.quote.expiresAt) - time(c.quote.quotedAt) <= 5000, 'quote_freshness');
      p.quote = structuredClone(c.quote); p.phase = 'quoted'; break;
    }
    case 'simulated': {
      exact(c,['kind','candidate']); exact(c.candidate,['messageHash','unsignedWireHash','effectsHash','lastValidBlockHeight']); phase('quoted');
      requireThat(p.quote && time(at) < time(p.quote.expiresAt), 'quote_expired');
      const x = c.candidate; integer(x.lastValidBlockHeight);
      requireThat(hash(x.messageHash) && hash(x.unsignedWireHash) && x.effectsHash === i.expectedEffectsHash, 'candidate_effects_binding');
      p.candidate = structuredClone(x); p.phase = 'simulated'; break;
    }
    case 'signed': {
      exact(c,['kind','wire']); phase('simulated'); requireThat(p.candidate && p.quote && time(at) < time(p.quote.expiresAt), 'signing_candidate_or_clock');
      structuralWire(c.wire,p.candidate); requireThat(!p.retiredWireHashes.includes(c.wire.wireHash),'replacement_reuses_retired_wire'); p.wire = structuredClone(c.wire); p.phase = 'signed'; break;
    }
    case 'broadcast_started': {
      exact(c,['kind','wireHash','currentBlockHeight']); phase('signed','unresolved'); integer(c.currentBlockHeight);
      requireThat(p.wire && p.candidate && c.wireHash === p.wire.wireHash && c.currentBlockHeight <= p.candidate.lastValidBlockHeight, 'broadcast_exact_unexpired_bytes');
      requireThat(p.sends < 3, 'bounded_identical_rebroadcasts'); p.sends++; p.phase = 'unresolved'; break;
    }
    case 'submission_result': {
      exact(c,['kind','outcome','wireHash','signatureBase64']); phase('unresolved'); sameSignature(p,c.signatureBase64);
      requireThat(p.wire && c.wireHash === p.wire.wireHash && ['accepted','unknown','rejected'].includes(c.outcome), 'submission_identity');
      // Even a transport rejection cannot establish that an earlier send did not land.
      break;
    }
    case 'confirmed': {
      exact(c,['kind','effects']); phase('signed','unresolved'); const e = c.effects;
      exact(e,['signatureBase64','slot','blockHash','observedAt','snapshotHash','inputUnits','outputUnits','networkLamports','rentLamports','tipLamports','postings']);
      sameSignature(p,e.signatureBase64); integer(e.slot);
      requireThat(hash(e.blockHash) && hash(e.snapshotHash) && time(e.observedAt) <= time(at), 'confirmation_evidence');
      // A real adverse fill must be recorded and reconciled, never discarded to
      // preserve the expected outcome. Discrepancies remain latched in this intent.
      const input=units(e.inputUnits), admitted=units(i.amount);
      if (i.version === 'execution_intent_v2' && i.side === 'buy' ? input === 0n || input > admitted : input !== admitted)
        p.discrepancies.push('actual_input_mismatch');
      if (units(e.outputUnits) < units(i.minimumOutput)) p.discrepancies.push('actual_output_below_minimum');
      if (units(e.networkLamports) > units(i.limits.maximumNetworkLamports)) p.discrepancies.push('actual_network_over_limit');
      if (units(e.rentLamports) > units(i.limits.maximumRentLamports)) p.discrepancies.push('actual_rent_over_limit');
      if (units(e.tipLamports) > units(i.limits.maximumTipLamports)) p.discrepancies.push('actual_tip_over_limit');
      postings(e.postings); p.effects = structuredClone(e); p.phase = 'confirmed'; break;
    }
    case 'finalized': {
      exact(c,['kind','signatureBase64','blockHash','slot','finalizedSnapshotHash']); phase('confirmed'); sameSignature(p,c.signatureBase64);
      requireThat(p.effects && c.blockHash === p.effects.blockHash && c.slot === p.effects.slot && hash(c.finalizedSnapshotHash), 'finality_evidence');
      p.phase = 'finalized'; break;
    }
    case 'rolled_back': {
      exact(c,['kind','signatureBase64','originalEffectsHash','reversal','evidenceHash']); phase('confirmed'); sameSignature(p,c.signatureBase64);
      requireThat(p.effects && c.originalEffectsHash === digest(p.effects) && hash(c.evidenceHash), 'rollback_original_effects');
      postings(c.reversal);
      const inverse = p.effects.postings.map(x => ({ ...x, delta:String(-BigInt(x.delta)) }));
      requireThat(canonical(c.reversal) === canonical(inverse), 'exact_reversal_required');
      p.phase = 'unresolved'; p.effects = null; break;
    }
    case 'chain_failed': {
      exact(c,['kind','signatureBase64','finalized','errorHash','walletSnapshotHash']); phase('signed','unresolved'); sameSignature(p,c.signatureBase64);
      requireThat(c.finalized === true && hash(c.errorHash) && hash(c.walletSnapshotHash), 'finalized_failure_required'); p.phase = 'failed'; break;
    }
    case 'expired_unlanded': {
      exact(c,['kind','proof']); phase('signed','unresolved'); const x = c.proof;
      exact(x,['signatureBase64','finalizedBlockHeight','historySearched','signatureAbsent','transactionAbsent','walletSnapshotHash','snapshotComplete','snapshotSlot','observedAt']);
      sameSignature(p,x.signatureBase64); integer(x.finalizedBlockHeight); integer(x.snapshotSlot);
      requireThat(p.candidate && x.finalizedBlockHeight > p.candidate.lastValidBlockHeight && x.historySearched === true
        && x.signatureAbsent === true && x.transactionAbsent === true && x.snapshotComplete === true
        && hash(x.walletSnapshotHash) && time(x.observedAt) <= time(at) && time(at)-time(x.observedAt) <= 5000, 'expiry_and_wallet_proof_required');
      p.phase = 'expired'; break;
    }
    case 'replacement': {
      exact(c,['kind','targetVersion','riskRecheckHash','inventorySnapshotHash']); phase('failed','expired');
      requireThat(c.targetVersion === i.targetVersion && hash(c.riskRecheckHash) && hash(c.inventorySnapshotHash), 'replacement_current_admission');
      requireThat(p.attempt < 2, 'bounded_replacements');
      if (p.wire) p.retiredWireHashes.push(p.wire.wireHash);
      p.attempt++; p.sends = 0; p.quote = null; p.candidate = null; p.wire = null; p.effects = null; p.phase = 'reserved'; break;
    }
    case 'cancelled': {
      exact(c,['kind','reason']); phase('reserved','quoted','simulated','failed','expired');
      requireThat(['target_obsolete','admission_denied','operator_cancelled'].includes(c.reason),'cancellation_reason'); p.phase = 'cancelled'; break;
    }
    default: throw new JournalError('unknown_command');
  }
  p.lastAt = at; return p;
}
