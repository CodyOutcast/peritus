/** Fixed disabled executor entry. The Python coordinator owns orchestration;
 * the existing TypeScript journal/crypto package remains the sole transaction
 * interpreter. No key path, model/storage key or caller command is inherited. */
import { spawn } from 'node:child_process';
import { requireThat } from './journal.ts';
try {
  const check=process.argv.length === 3 && process.argv[2] === '--check';
  requireThat((process.argv.length === 2 || check) && process.versions.node === '24.22.1'
    && process.execPath === '/opt/peritus/node/bin/node','executor_fixed_installed_runtime_required');
  const env:NodeJS.ProcessEnv={LANG:'C.UTF-8',PYTHONDONTWRITEBYTECODE:'1',PYTHONNOUSERSITE:'1',
    OPENBLAS_NUM_THREADS:'1',OMP_NUM_THREADS:'1',POLARS_MAX_THREADS:'1',
    PERITUS_CONFIG_FILE:'/opt/peritus/app/config/application.toml'};
  for (const key of ['PERITUS_DATABASE_DSN','PERITUS_DATA_DIR','PERITUS_TRADING_WALLET_ADDRESS','HELIUS_API_KEY','JUPITER_API_KEY']) {
    requireThat(process.env[key] && process.env[key]!.length<=4096,'executor_component_configuration_required');env[key]=process.env[key];
  }
  const args=['-I','-B','-m','peritus.operations.executor'];if(check) args.push('--check');
  const child=spawn('/opt/peritus/app/.venv/bin/python',args,
    {cwd:'/opt/peritus/app',env,stdio:['ignore','inherit','inherit']});
  for (const signal of ['SIGTERM','SIGINT'] as const) process.on(signal,() => child.kill(signal));
  child.on('error',() => {process.stderr.write('Executor unavailable.\n');process.exitCode=2;});
  child.on('exit',(code,signal) => {process.exitCode=code??(signal?2:0);});
} catch {process.stderr.write('Executor unavailable.\n');process.exitCode=2;}
