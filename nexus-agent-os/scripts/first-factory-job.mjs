// First factory job: runs the miracle/factory pipeline end-to-end
// with the labeled local fallback (no API key), selected seed
// skills, metrics + error memory. JSON out.
import { runFactoryPipeline } from '../factoryPipeline.js';
import { callDirectModel } from '../appEngine.js';
import { loadSeedSkills } from '../seedSkills.js';
import { selectSkills } from '../skillSelector.js';
import { metricsSnapshot } from '../metrics.js';

const prompt = process.argv.slice(2).join(' ')
  || 'معجزة مصنع: ابني نظام مهام عراقي بسيط مع اختبار وأمان احسب 347*28';
const skills = await loadSeedSkills();
const selected = selectSkills(prompt, skills, { limit: 4 });
const result = await runFactoryPipeline({
  userId: 'first-factory-job', prompt,
  capabilities: selected.map((x) => ({
    capability_name: x.name, description: x.description })),
  callModel: ({ messages, routeMode }) => callDirectModel({
    apiKey: '', messages, routeMode }),
});
console.log(JSON.stringify({
  ok: result.ok, mode: result.mode, stages: result.stages,
  selectedSkills: selected.map((x) => x.name),
  attempts: result.attempts, healed: result.healed,
  reply: result.reply,
  metrics: metricsSnapshot().metrics,
}, null, 2));
process.exit(result.ok ? 0 : 1);
