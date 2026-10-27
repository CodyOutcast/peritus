/** PostgreSQL is the only journal. Every call uses a fresh bounded transaction;
 * no automatic transaction retry may repeat an external side effect. */
import { randomUUID } from 'node:crypto';
import type { ClientBase } from 'pg';
import { canonical,digest,identity,requireThat,sha,transition,validateIntent } from './journal.ts';
import type { Command,Intent,Projection } from './journal.ts';
import { verifySignedV0 } from './signature.ts';
import type { VerifiedV0Signature } from './signature.ts';

import { replayHistory } from './history.ts';
import type { Root,Event } from './history.ts';
const busy = new WeakSet<ClientBase>();
export class Store {
  private readonly client: ClientBase;
  constructor(client: ClientBase) { this.client = client; }
  private async transaction<T>(fn:() => Promise<T>): Promise<T> {
    requireThat(!busy.has(this.client),'journal_connection_already_in_use'); busy.add(this.client);
    try {
      await this.client.query('BEGIN');
      await this.client.query("SET LOCAL statement_timeout='5s'");
      await this.client.query("SET LOCAL lock_timeout='3s'");
      await this.client.query('SET LOCAL synchronous_commit=on');
      const result = await fn(); await this.client.query('COMMIT'); return result;
    } catch (e) { try { await this.client.query('ROLLBACK'); } catch { /* original DB error */ } throw e; }
    finally { busy.delete(this.client); }
  }
  async reserve(intent:Intent): Promise<string> {
    validateIntent(intent); const key = identity(intent), h = digest(intent);
    return this.transaction(async () => {
      // Identity and active-wallet are separate unique indexes. ON CONFLICT on
      // identity alone can still lose a simultaneous insert to the wallet index.
      // The wallet fence orders admission; the index remains the DB backstop.
      await this.client.query('SELECT pg_advisory_xact_lock(71933540,hashtext($1))',[intent.wallet]);
      const old = (await this.client.query<Root>('SELECT * FROM execution_intent WHERE identity_hash=$1 FOR UPDATE',[key])).rows[0];
      const row = old ?? (await this.client.query<Root>(`INSERT INTO execution_intent
        (id,identity_hash,wallet,intent,intent_hash,head_hash) VALUES($1,$2,$3,$4,$5,$5) RETURNING *`,
        [randomUUID(),key,intent.wallet,intent,h])).rows[0];
      requireThat(row && row.intent_hash === h && canonical(row.intent) === canonical(intent), 'intent_identity_reused_with_changed_effects');
      return row.id;
    });
  }
  private async read(id:string,lock:boolean): Promise<{root:Root;projection:Projection}> {
    const root = (await this.client.query<Root>('SELECT * FROM execution_intent WHERE id=$1' + (lock ? ' FOR UPDATE' : ''),[id])).rows[0];
    requireThat(root,'intent_missing_or_corrupt');
    const events = (await this.client.query<Event>('SELECT * FROM execution_journal WHERE intent_id=$1 ORDER BY sequence LIMIT 129',[id])).rows;
    return {root,projection:replayHistory(root,events)};
  }
  async inspect(id:string): Promise<{intent:Intent;projection:Projection;sequence:number}> {
    // Lock also serializes the root/event snapshot under READ COMMITTED.
    return this.transaction(async () => {
      const {root,projection} = await this.read(id,true); return {intent:root.intent,projection,sequence:root.sequence};
    });
  }
  async append(id:string,eventId:string,command:Command): Promise<Projection> {
    return this.transaction(async () => {
      const {root,projection} = await this.read(id,true);
      const old = (await this.client.query<Event>('SELECT * FROM execution_journal WHERE id=$1',[eventId])).rows[0];
      if (old) {
        requireThat(old.intent_id === id && canonical(old.payload.command) === canonical(command), 'event_identity_reused');
        // Return the original receipt, even when the journal has advanced.
        return old.payload.projection;
      }
      requireThat(root.sequence < 128, 'journal_event_bound');
      const at = (await this.client.query<{at:Date}>('SELECT clock_timestamp() AS at')).rows[0]!.at.toISOString();
      const p = transition(root.intent,projection,command,at), payload = {command,at,projection:p}, encoded = canonical(payload);
      await this.client.query(`INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
        VALUES($1,$2,$3,$4,$5,$6,$7)`,[eventId,id,root.sequence+1,root.head_hash,payload,encoded,sha(Buffer.from(root.head_hash+'\n'+encoded))]);
      return p;
    });
  }
  async verifyStoredSignature(id:string): Promise<VerifiedV0Signature> {
    return this.transaction(async () => {
      const {root,projection} = await this.read(id,true);
      requireThat(projection.wire && projection.candidate,'stored_signed_candidate_required');
      return verifySignedV0(projection.wire,{wallet:root.wallet,...projection.candidate});
    });
  }
  async unresolved(wallet:string): Promise<Array<{id:string;intent:Intent;projection:Projection}>> {
    return this.transaction(async () => {
      const roots = (await this.client.query<{id:string}>(`SELECT id FROM execution_intent WHERE wallet=$1
        AND phase NOT IN ('finalized','cancelled') ORDER BY id FOR UPDATE`,[wallet])).rows;
      requireThat(roots.length <= 1,'multiple_active_wallet_intents');
      const result = [];
      for (const r of roots) { const {root,projection} = await this.read(r.id,true); result.push({id:r.id,intent:root.intent,projection}); }
      return result;
    });
  }
}
