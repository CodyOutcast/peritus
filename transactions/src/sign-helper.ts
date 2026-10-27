/** Fixed private stdin adapter. The signer supplies the configured key path as
 * argv, never a socket caller. No environment/DB/network client is imported. */
import { signOriginal } from './signing.ts';
import { exact,requireThat } from './journal.ts';
try {
  requireThat(process.argv.length === 3,'signer_fixed_key_argument_required');
  const chunks:Buffer[]=[];let size=0;
  for await (const chunk of process.stdin) {
    size+=chunk.length;requireThat(size<=4*1024*1024,'signer_original_packet_bound');chunks.push(chunk);
  }
  const input=JSON.parse(Buffer.concat(chunks).toString('utf8'));
  exact(input,['root','events','expected','unsignedBase64','at']);
  const result=signOriginal(input.root,input.events,input.expected,input.unsignedBase64,input.at,process.argv[2]!);
  process.stdout.write(JSON.stringify(result));
} catch {
  // No key bytes, provider packets, candidate bytes or arbitrary errors in logs.
  process.stderr.write('signer_request_refused\n');process.exitCode=1;
}
