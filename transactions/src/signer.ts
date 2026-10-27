/** Disabled fixed service entry point. No shell, caller-selected interpreter,
 * inherited model/RPC credentials, key bytes, signing request or network I/O. */
import { spawn } from 'node:child_process';
import { requireThat } from './journal.ts';
try {
  requireThat(process.argv.length === 2 && process.versions.node === '24.22.1'
    && process.execPath === '/opt/peritus/node/bin/node','signer_fixed_installed_runtime_required');
  const env:NodeJS.ProcessEnv={LANG:'C.UTF-8',PYTHONDONTWRITEBYTECODE:'1',PYTHONNOUSERSITE:'1',
    OPENBLAS_NUM_THREADS:'1',OMP_NUM_THREADS:'1',POLARS_MAX_THREADS:'1',
    PERITUS_CONFIG_FILE:'/opt/peritus/app/config/application.toml'};
  for (const key of ['PERITUS_DATABASE_DSN','PERITUS_DATA_DIR','PERITUS_TRADING_WALLET_ADDRESS','PERITUS_SIGNER_KEYPAIR_FILE']) {
    requireThat(process.env[key] && process.env[key]!.length<=4096,'signer_component_configuration_required');env[key]=process.env[key];
  }
  const child=spawn('/opt/peritus/app/.venv/bin/python',['-I','-m','peritus.operations.signer'],
    {cwd:'/opt/peritus/app',env,stdio:['ignore','inherit','inherit']});
  for (const signal of ['SIGTERM','SIGINT'] as const) process.on(signal,() => child.kill(signal));
  child.on('error',() => {process.stderr.write('Signer unavailable.\n');process.exitCode=2;});
  child.on('exit',(code,signal) => {process.exitCode=code??(signal?2:0);});
} catch {process.stderr.write('Signer unavailable.\n');process.exitCode=2;}
