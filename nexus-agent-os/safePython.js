// Safe Python execution — bubblewrap jail REQUIRED.
//
// There is deliberately no fallback: if bwrap is missing or the jail
// cannot start, execution is refused (503) rather than run raw on the
// host. Inside the jail: no network, no /etc, no home, no server env
// (clearenv), read-only system dirs, only the caller's workspace
// bound at /work, PID/IPC/UTS/user namespaces, all caps dropped, new
// session, die-with-parent. Code runs via argv (python3 -I script) —
// never through a shell. Timeout + output cap enforced host-side.
import { spawn, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { redactSecrets } from './policy.js';

export class JailUnavailableError extends Error {
  constructor(message = 'python jail unavailable (bubblewrap required)') {
    super(message); this.status = 503; this.code = 'jail_unavailable';
  }
}

let bwrapCache;
export function findBwrap(env = process.env) {
  if (bwrapCache !== undefined && !env.BWRAP_PATH) return bwrapCache;
  const candidate = env.BWRAP_PATH || 'bwrap';
  const probe = spawnSync(candidate, ['--version'], { encoding: 'utf8' });
  const found = probe.status === 0 ? candidate : null;
  if (!env.BWRAP_PATH) bwrapCache = found;
  return found;
}

export function jailStatus(env = process.env) {
  const bwrap = findBwrap(env);
  return { available: Boolean(bwrap), required: true,
           engine: bwrap ? 'bubblewrap' : null };
}

function jailArgv(bwrap, workDir) {
  const argv = [bwrap];
  for (const src of ['/usr', '/lib', '/lib64']) {
    if (existsSync(src)) argv.push('--ro-bind', src, src);
  }
  argv.push(
    '--symlink', 'usr/bin', '/bin',
    '--tmpfs', '/tmp',
    '--bind', workDir, '/work', '--chdir', '/work',
    '--unshare-user', '--unshare-net', '--unshare-ipc',
    '--unshare-uts', '--unshare-pid',
    '--cap-drop', 'ALL', '--new-session', '--die-with-parent',
    '--clearenv',
    '--setenv', 'PATH', '/usr/bin:/bin',
    '--setenv', 'HOME', '/work',
    '--setenv', 'LANG', 'C.UTF-8',
    '--setenv', 'PYTHONDONTWRITEBYTECODE', '1',
    '/usr/bin/python3', '-I', '/work/_run.py',
  );
  return argv;
}

// runSafePython({ code, workDir?, timeoutMs?, env? })
// workDir: caller's per-user workspace (bound rw at /work). Without
// one an ephemeral temp dir is used and deleted afterwards.
export async function runSafePython({
  code, workDir, timeoutMs = 10000, maxOutput = 20000, env = process.env,
} = {}) {
  const source = String(code || '');
  if (!source.trim()) {
    const e = new Error('code required'); e.status = 400; throw e;
  }
  if (source.length > 50000) {
    const e = new Error('code too large'); e.status = 413; throw e;
  }
  const bwrap = findBwrap(env);
  if (!bwrap) throw new JailUnavailableError();
  const ownDir = !workDir;
  const dir = workDir || await mkdtemp(path.join(tmpdir(), 'nexus-py-'));
  const script = path.join(dir, '_run.py');
  await writeFile(script, source, { mode: 0o600 });
  const timeout = Math.min(Math.max(Number(timeoutMs) || 10000, 100), 30000);
  try {
    return await new Promise((resolve, reject) => {
      const child = spawn(jailArgv(bwrap, dir)[0],
                          jailArgv(bwrap, dir).slice(1),
                          { stdio: ['ignore', 'pipe', 'pipe'] });
      let out = ''; let truncated = false; let timedOut = false;
      const timer = setTimeout(() => {
        timedOut = true; child.kill('SIGKILL');
      }, timeout);
      const collect = (chunk) => {
        if (out.length >= maxOutput) { truncated = true; return; }
        out += chunk.toString('utf8');
        if (out.length > maxOutput) {
          out = out.slice(0, maxOutput); truncated = true;
        }
      };
      child.stdout.on('data', collect);
      child.stderr.on('data', collect);
      child.on('error', (e) => {
        clearTimeout(timer);
        reject(new JailUnavailableError(
          `jail failed to start: ${redactSecrets(e.message)}`));
      });
      child.on('close', (exitCode) => {
        clearTimeout(timer);
        resolve({
          ok: exitCode === 0 && !timedOut,
          exitCode, timedOut, truncated,
          output: redactSecrets(out.trim()),
          jail: 'bubblewrap',
        });
      });
    });
  } finally {
    await rm(script, { force: true }).catch(() => {});
    if (ownDir) await rm(dir, { recursive: true, force: true }).catch(() => {});
  }
}
