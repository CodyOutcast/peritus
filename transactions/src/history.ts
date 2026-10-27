/** The one bounded replay engine, shared by DB store and signer process. */
import { canonical,digest,identity,initial,requireThat,sha,transition } from './journal.ts';
import type { Command,Intent,Projection } from './journal.ts';
export type Root = { id:string; identity_hash:string; wallet:string; intent:Intent; intent_hash:string; created_at:Date|string;
  phase:string; sequence:number; head_hash:string; trading_authorized:false };
export type Event = { id:string; intent_id:string; sequence:number; previous_hash:string; event_hash:string;
  canonical_payload:string; payload:{command:Command;at:string;projection:Projection} };
export function replayHistory(root:Root,events:Event[]): Projection {
  requireThat(root && root.trading_authorized === false && root.intent_hash === digest(root.intent)
    && root.identity_hash === identity(root.intent) && root.wallet === root.intent.wallet,'intent_missing_or_corrupt');
  requireThat(events.length === root.sequence && events.length <= 128,'journal_sequence_corrupt');
  const createdAt = root.created_at instanceof Date ? root.created_at.toISOString() : root.created_at;
  let p = initial(createdAt), head = root.intent_hash, sequence = 0;
  for (const e of events) {
    requireThat(e.intent_id === root.id && e.sequence === ++sequence && e.previous_hash === head
      && e.canonical_payload === canonical(e.payload) && e.event_hash === sha(Buffer.from(head+'\n'+e.canonical_payload)),
    'journal_chain_corrupt');
    p = transition(root.intent,p,e.payload.command,e.payload.at);
    requireThat(canonical(p) === canonical(e.payload.projection),'journal_projection_corrupt'); head = e.event_hash;
  }
  requireThat(root.head_hash === head && root.phase === p.phase,'journal_head_corrupt'); return p;
}
