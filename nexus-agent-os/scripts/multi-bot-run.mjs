// One real multi-bot conversation: prints thread/turns/final.
// Local deterministic bots, no key, no publish.
import { runMultiBotConversation }
  from '../multiBotConversation.js';

const result = await runMultiBotConversation({
  userId: process.env.BRIDGE_USER_ID || '1',
  topic: process.argv.slice(2).join(' ')
    || 'ابني خطة عملية لإطلاق مشروع صغير ومراجعته',
  maxTurns: 6,
});
console.log(JSON.stringify({
  ok: result.ok, threadId: result.threadId,
  turnsUsed: result.turnsUsed, approved: result.approved,
  agents: result.agents,
  turns: (result.messages || []).map((m) => ({
    turn: m.turn, from: m.from, content: m.content })),
  finalExecution: result.finalExecution,
  final: result.final, published: false,
}, null, 2));
