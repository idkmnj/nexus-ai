// Full suite, exact JSON counts. Usage: npm run test:full
// Runs JS syntax, JS tests, verify, live proof, Python unittest
// discovery. Parses exact pass/fail counts from each runner.
import { spawnSync } from 'node:child_process';

function run(name, cmd, args, parse) {
  const started = Date.now();
  const r = spawnSync(cmd, args, { encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024, timeout: 900_000 });
  const out = `${r.stdout || ''}\n${r.stderr || ''}`;
  const counts = parse(out);
  return { name, ok: r.status === 0, exitCode: r.status,
           durationMs: Date.now() - started, ...counts,
           tail: r.status === 0 ? undefined : out.slice(-2000) };
}
const nodeCounts = (out) => ({
  passed: Number(out.match(/ℹ pass (\d+)/)?.[1] ?? NaN),
  failed: Number(out.match(/ℹ fail (\d+)/)?.[1] ?? NaN),
  total: Number(out.match(/ℹ tests (\d+)/)?.[1] ?? NaN),
});
const jsonCounts = (out) => {
  try {
    const j = JSON.parse(out.slice(out.indexOf('{')));
    return { passed: j.passed, total: j.total,
             failed: j.total - j.passed };
  } catch { return { passed: NaN, failed: NaN, total: NaN }; }
};
const pyCounts = (out) => {
  const total = Number(out.match(/Ran (\d+) tests/)?.[1] ?? NaN);
  const failures = Number(out.match(/failures=(\d+)/)?.[1] ?? 0);
  const errors = Number(out.match(/errors=(\d+)/)?.[1] ?? 0);
  return { total, failed: failures + errors,
           passed: total - failures - errors };
};

const suites = [
  run('js_syntax', 'npm', ['run', 'check', '--silent'],
      () => ({ passed: 1, failed: 0, total: 1 })),
  run('js_factory', 'node',
      ['--test', 'tests/factory_browser_tools.test.mjs'], nodeCounts),
  run('js_cleanup', 'node',
      ['--test', 'tests/job_budget_cleanup.test.mjs'], nodeCounts),
  run('js_server', 'node', ['--test', 'tests/server.test.mjs'], nodeCounts),
  run('verify', 'node', ['scripts/verify.mjs'], jsonCounts),
  run('live_proof', 'node', ['scripts/live-proof.mjs'], jsonCounts),
  run('python', 'python3',
      ['-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py'],
      pyCounts),
];
const ok = suites.every((s) => s.ok);
console.log(JSON.stringify({
  ok,
  passed: suites.reduce((a, s) => a + (s.passed || 0), 0),
  failed: suites.reduce((a, s) => a + (s.failed || 0), 0),
  total: suites.reduce((a, s) => a + (s.total || 0), 0),
  suites,
}, null, 2));
process.exit(ok ? 0 : 1);
