/** Fixed private journal adapter for the executor's existing wallet transaction.
 * One replay/transition implementation; no DB, key or network in this process. */
import { canonical,exact,requireThat,sha,transition } from './journal.ts';
import { replayHistory } from './history.ts';
import { verifySignedV0 } from './signature.ts';
try {
  requireThat(process.argv.length === 2,'fixed_journal_helper_arguments');
  const chunks:Buffer[]=[];let size=0;
  for await (const chunk of process.stdin) {
    size+=chunk.length;requireThat(size<=4*1024*1024,'journal_packet_bound');chunks.push(chunk);
  }
  const input=JSON.parse(Buffer.concat(chunks).toString('utf8'));
  exact(input,['root','events','command','at']);
  const p=replayHistory(input.root,input.events);
  const verified=p.wire && p.candidate ? verifySignedV0(p.wire,{wallet:input.root.wallet,...p.candidate}) : null;
  // Pre-signing transitions remain mechanics; the separate signer owns signing.
  requireThat(input.command===null || (input.command.kind!=='signed' &&
    (verified || ['quoted','simulated','cancelled'].includes(input.command.kind))), 'original_signed_journal_required');
  const payload=input.command===null ? null : {command:input.command,at:input.at,
    projection:transition(input.root.intent,p,input.command,input.at)};
  process.stdout.write(JSON.stringify({projection:p,verified,payload,
    canonical_payload:payload===null ? null : canonical(payload),
    event_hash:payload===null ? null : sha(Buffer.from(input.root.head_hash+'\n'+canonical(payload)))}));
} catch {
  process.stderr.write('journal_request_refused\n');process.exitCode=1;
}
