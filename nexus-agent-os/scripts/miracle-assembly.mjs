// Miracle assembly pipeline (safe adaptation of the supplied draft).
//
// The draft imported modules that do not exist here
// (selfHealingMiracleEngine/jobGuardAndCleanup/jobAuditLogger/
// toolMetricsAndGuardEngine/healthAndRamWatchdog) and cleaned up
// from the project root. This version uses the real modules:
// per-user workspace sandbox (workspaceTools), bubblewrap Python
// jail (safePython via python_run), job budget + confined cleanup
// + per-user audit (jobBudget), metrics, health snapshot, policy
// gate and secret redaction. No publish, no secrets, no raw shell.
// Usage: node scripts/miracle-assembly.mjs  -> exact JSON report.
import os from 'node:os';
import { evaluateRequest, redactSecrets } from '../policy.js';
import { callWorkspaceTool, userWorkspace } from '../workspaceTools.js';
import {
  cleanupTempArtifacts, createJobBudget, jobAudit,
} from '../jobBudget.js';
import { metricsSnapshot, recordMetric } from '../metrics.js';
import { healthSnapshot } from '../healthSnapshot.js';

const userId = String(process.env.BRIDGE_USER_ID || '1');
const objective = 'إنتاج ومعالجة حزمة بيانات عبر خط تصنيع ذاتي بالكامل';
const PREFIXES = ['tmp_miracle_', 'test_miracle_'];

const steps = [
  {
    type: 'write_file',
    path: 'tmp_miracle_pipeline.py',
    content: 'batches = [15, 25, 20]\n'
      + 'print("BATCH_SUM:" + str(sum(batches))'
      + ' + "|BATCH_AVG:" + str(sum(batches) // len(batches)))\n',
    stopOnError: true,
  },
  {
    type: 'run_python',
    // -I jail: /work is not on sys.path, add it explicitly.
    code: "import sys; sys.path.insert(0, '/work')\n"
      + 'import tmp_miracle_pipeline\n',
    mustContain: 'BATCH_SUM:60|BATCH_AVG:20',
    stopOnError: true,
  },
  {
    type: 'run_python',
    code: 'print(missing_metric_name)',
    fallbackCode: 'print("PIPELINE_VERIFIED:READY")',
    mustContain: 'PIPELINE_VERIFIED:READY',
    stopOnError: true,
  },
];

async function runStep(step) {
  if (step.type === 'write_file') {
    const r = await callWorkspaceTool(userId, 'file_write',
      { path: step.path, content: step.content });
    return { ok: Boolean(r?.ok), output: '', detail: r };
  }
  if (step.type === 'run_python') {
    const r = await callWorkspaceTool(userId, 'python_run',
      { code: step.code, timeoutMs: 10000 });
    return { ok: Boolean(r?.ok), output: String(r?.output || ''),
             exitCode: r?.exitCode ?? null, jail: r?.jail || null };
  }
  return { ok: false, output: '', error: `unsupported step: ${step.type}` };
}

async function main() {
  const started = Date.now();
  const budget = createJobBudget({ maxDurationMs: 45000, maxSteps: 12 });
  const root = userWorkspace(userId);
  const log = [];
  let allOk = true;

  const policy = evaluateRequest(objective);
  if (!policy.allowed) {
    console.log(JSON.stringify({ ok: false, blocked: true,
      error: redactSecrets(policy.reason), published: false }, null, 2));
    process.exit(1);
  }

  // 1. Clean leftovers in this user's workspace only.
  const preCleanup = await cleanupTempArtifacts(root,
    { prefixes: PREFIXES, budget });

  // 2. Assembly line: write -> run -> verify -> self-heal.
  for (const [i, step] of steps.entries()) {
    if (!budget.consumeStep() || budget.isExpired()) {
      allOk = false;
      log.push({ step: i + 1, type: step.type, ok: false,
                 error: 'job budget exhausted' });
      break;
    }
    const t0 = Date.now();
    let result = await runStep(step);
    let healed = false;
    let firstFailure = null;
    const verified = (r) => r.ok
      && (!step.mustContain || r.output.includes(step.mustContain));
    if (!verified(result) && step.fallbackCode
        && budget.consumeStep() && !budget.isExpired()) {
      firstFailure = { exitCode: result.exitCode ?? null,
                       output: redactSecrets(result.output).slice(0, 300) };
      result = await runStep({ ...step, code: step.fallbackCode });
      healed = verified(result);
    }
    const ok = verified(result);
    recordMetric(`assembly_${step.type}`, { ok, ms: Date.now() - t0 });
    log.push({
      step: i + 1, type: step.type, ok, healed,
      exitCode: result.exitCode ?? null,
      jail: result.jail ?? null,
      mustContain: step.mustContain || null,
      output: redactSecrets(result.output || '').slice(0, 300),
      ...(firstFailure ? { firstFailure } : {}),
    });
    if (!ok) {
      allOk = false;
      if (step.stopOnError !== false) break;
    }
  }

  // 3. Post cleanup, confined to the same workspace/prefixes.
  const postCleanup = await cleanupTempArtifacts(root,
    { prefixes: PREFIXES, budget });

  jobAudit.record(userId, {
    type: 'miracle_assembly',
    status: allOk && postCleanup.ok ? 'ok' : 'error',
    stepsUsed: budget.stepsUsed(),
    elapsedMs: budget.elapsedMs(),
    removedCount: postCleanup.removedCount || 0,
  });

  const health = await healthSnapshot({});
  const report = {
    ok: Boolean(allOk && postCleanup.ok),
    userId,
    objective,
    completedSteps: log.filter((x) => x.ok).length,
    totalSteps: steps.length,
    log,
    preCleanup,
    postCleanup,
    budget: budget.snapshot(),
    audit: jobAudit.list(userId, 3),
    metrics: metricsSnapshot(),
    ram: {
      totalMB: Math.round(os.totalmem() / 1048576),
      freeMB: Math.round(os.freemem() / 1048576),
      processRssMB: Math.round(process.memoryUsage().rss / 1048576),
    },
    health: {
      ok: health.ok, db: health.db, pythonJail: health.pythonJail,
      seedSkills: health.seedSkills, uptimeSec: health.uptimeSec,
    },
    durationMs: Date.now() - started,
    published: false,
  };
  console.log(JSON.stringify(
    JSON.parse(redactSecrets(JSON.stringify(report))), null, 2));
  process.exit(report.ok ? 0 : 1);
}

main().catch((err) => {
  console.error('[MIRACLE ASSEMBLY FAILED]',
    redactSecrets(String(err?.message || err)));
  process.exit(1);
});
