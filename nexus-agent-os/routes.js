// Chat route — calls the legendary engine only.
// Kept untouched: schema.sql, policy.js, memoryRoutes.js, server.js, UI.
// Engine: appEngine.js only.
//
// registerChatRoute(app, deps)
//   deps.auth(req,res,next)      sets req.user.id from session/JWT
//   deps.getContext(userId)      -> { memories, skills, preferences,
//                                     history, pendingRestore,
//                                     resolveRestore(restore) }
//                                    ONLY that user's rows (pg WHERE
//                                    user_id = $1 with the auth id)
//   deps.callModel(args)         provider call (key server-side only)
//   deps.runTool(args)           optional verification tool
//   deps.saveTurn(userId, prompt, reply) optional persistence
import { runAppLegendaryEngine } from './appEngine.js';
import { shouldUseFactoryMode, runFactoryPipeline } from './factoryPipeline.js';
import { selectSkills } from './skillSelector.js';
import { redactSecrets } from './policy.js';
import { recordFeedbackLearning } from './learning.js';
import { runMultiBotConversation } from './multiBotConversation.js';

const RESTORE_PROMPT = 'هل تريد استرجاع بيانات محادثة الـ API الخاصة بك؟';

export function registerChatRoute(app, deps) {
  app.post('/api/chat', deps.auth, async (req, res) => {
    try {
      // Identity from auth ONLY. req.body.userId / user_id are ignored:
      // they can never select another user's memory/skills/preferences.
      const userId = req.user?.id ?? req.userId ?? req.auth?.userId;
      if (!userId) return res.status(401).json({ error: 'unauthorized' });

      const prompt = String(req.body?.task ?? req.body?.prompt ?? '');
      const ctx = (await deps.getContext(userId)) || {};

      // API-memory restore gate: ask before injecting any context.
      let { memories = [], skills = [], preferences = {}, history = [] } = ctx;
      // Skill selector: only this user's approved skills, ranked
      // for this prompt (deterministic, no model call).
      const selectedSkills = selectSkills(prompt, skills, { limit: 4 });
      if (selectedSkills.length) {
        skills = selectedSkills.map((x) => x.skill);
      }
      if (ctx.pendingRestore && typeof req.body?.restore_context !== 'boolean') {
        return res.json({
          restore_prompt: {
            question: RESTORE_PROMPT,
            options: ['restore', 'new_session'],
          },
          answer: RESTORE_PROMPT,
        });
      }
      if (ctx.pendingRestore && req.body.restore_context === false) {
        memories = []; skills = []; history = []; selectedSkills.length = 0; // clean
        await ctx.resolveRestore?.(false);
      } else if (ctx.pendingRestore && req.body.restore_context === true) {
        await ctx.resolveRestore?.(true);
      }

      const requestedMode = String(req.body?.pipeline_mode
        || req.body?.factory_mode || req.body?.mode || '');
      if (shouldUseFactoryMode(prompt, requestedMode)) {
        const factory = await runFactoryPipeline({
          userId, prompt, history,
          learnedRules: ctx.learnedRules || [],
          capabilities: ctx.capabilities || [],
          preferences, mode: ctx.mode || 'restricted',
          confirmed: Boolean(req.body?.confirmed),
          callModel: (args) => deps.callModel({
            ...args, apiKey: req.headers?.['x-llm-api-key'] || '' }),
        });
        if (!factory.ok) {
          return res.status(factory.status || 403).json({
            error: factory.error, blocked: factory.blocked,
            answer: factory.error,
            needsExpertReview: factory.needsExpertReview });
        }
        await deps.saveTurn?.(userId, redactSecrets(prompt), factory.reply);
        return res.json({ answer: factory.reply, mode: 'factory',
                          selected_skills: selectedSkills.map((x) => x.name),
                          stages: factory.stages,
                          smart: { route_mode: 'factory' } });
      }

      const result = await runAppLegendaryEngine({
        userId,
        prompt,
        history,
        memories,
        skills,
        preferences,
        sourceTag: ctx.sourceTag || 'api',
        mode: ctx.mode || 'restricted',
        confirmed: Boolean(req.body?.confirmed),
        // Own key only, per-request header; never stored/logged.
        // No distillation / auto-skills / auto-memory from replies.
        callModel: (args) => deps.callModel({
          ...args, apiKey: req.headers?.['x-llm-api-key'] || '' }),
        runTool: deps.runTool,
        autoDraftSkill: false,
      });

      if (!result.ok) {
        return res.status(result.status || 403).json({
          error: result.message, blocked: result.blocked,
          answer: result.message,
          needsExpertReview: result.needsExpertReview,
        });
      }
      await deps.saveTurn?.(userId, redactSecrets(prompt), result.reply);
      return res.json({
        answer: result.reply,
        smart: {
          route_mode: result.routeMode,
          compressed: result.compressed,
          reviewed: result.reviewed,
          verified: result.verified,
          source_tag: result.sourceTag,
        },
        skill_draft: result.skillDraft,
        selected_skills: selectedSkills.map((x) => x.name),
      });
    } catch (err) {
      return res.status(500).json({
        error: redactSecrets(String(err?.message || err)).slice(0, 400),
      });
    }
  });
}

export default registerChatRoute;

// Full secure data routes. deps: { pool, requireAuth, getContext,
// callModel, runTool }. Every query is scoped by req.user.id from
// requireAuth; body userId/user_id are never read.
export function chatAndDataRoutes(app, deps) {
  const { pool, requireAuth } = deps;
  registerChatRoute(app, {
    auth: requireAuth,
    getContext: deps.getContext,
    callModel: deps.callModel,
    runTool: deps.runTool,
    saveTurn: async (userId, prompt, reply) => {
      const conv = await pool.query(
        `INSERT INTO conversations(user_id,title) VALUES($1,$2)
         RETURNING id`, [userId, prompt.slice(0, 80) || 'محادثة']);
      const cid = conv.rows[0].id;
      await pool.query(
        `INSERT INTO messages(conversation_id,user_id,role,content)
         VALUES($1,$2,'user',$3),($1,$2,'assistant',$4)`,
        [cid, userId, prompt, reply]);
    },
  });

  // Miracle route: factory pipeline explicitly, session identity,
  // own learned rules/capabilities/skills only.
  app.post('/api/miracle', requireAuth, async (req, res) => {
    try {
      const prompt = String(req.body?.prompt ?? req.body?.task ?? '');
      const ctx = (await deps.getContext(req.user.id)) || {};
      const selected = selectSkills(prompt, ctx.skills || [], { limit: 4 });
      const result = await runFactoryPipeline({
        userId: req.user.id, prompt, history: ctx.history || [],
        learnedRules: ctx.learnedRules || [],
        capabilities: [...(ctx.capabilities || []),
          ...selected.map((x) => ({ capability_name: x.name,
                                     description: x.description }))],
        preferences: ctx.preferences || {},
        mode: ctx.mode || 'restricted',
        confirmed: Boolean(req.body?.confirmed),
        callModel: (args) => deps.callModel({
          ...args, apiKey: req.headers?.['x-llm-api-key'] || '' }),
      });
      if (!result.ok) {
        return res.status(result.status || 403).json({
          ok: false, blocked: result.blocked, error: result.error,
          jailbreakBlocked: Boolean(result.jailbreakBlocked),
          budget: result.budget,
          needsExpertReview: result.needsExpertReview });
      }
      return res.json({ ok: true, mode: 'miracle', stages: result.stages,
                        answer: result.reply, budget: result.budget,
                        jailbreakSanitized: Boolean(result.jailbreakSanitized),
                        selected_skills: selected.map((x) => x.name) });
    } catch (err) {
      return res.status(500).json({ ok: false,
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });

  // Multi-bot conversation: Planner/Executor/Reviewer, session
  // identity only (body userId ignored). With the caller's own
  // per-request key each bot speaks via that model; without a key
  // deterministic local bots run. Nothing auto-saved.
  app.post('/api/bots/conversation', requireAuth, async (req, res) => {
    try {
      const apiKey = req.headers?.['x-llm-api-key'] || '';
      const result = await runMultiBotConversation({
        userId: req.user.id,
        topic: String(req.body?.topic ?? req.body?.prompt ?? ''),
        agents: req.body?.agents,
        maxTurns: req.body?.maxTurns,
        mode: req.user.mode || 'restricted',
        confirmed: Boolean(req.body?.confirmed),
        stepHandler: apiKey ? async ({ agent, topic, history }) => {
          const transcript = history
            .map((m) => `${m.from}: ${m.content}`).join('\n')
            .slice(-6000);
          return deps.callModel({
            userId: req.user.id, apiKey, routeMode: 'fast',
            messages: [
              { role: 'system', content:
                `أنت ${agent} ضمن فريق بوتات معزول لهذا المستخدم. `
                + 'رد بدورك فقط باختصار ووضوح، بلا أسرار. '
                + 'إن كنت المراجع واعتمدت التنفيذ فاختم بـ APPROVED.' },
              { role: 'user', content:
                `الموضوع: ${topic}\nالمحادثة حتى الآن:\n${transcript}` },
            ] });
        } : undefined,
      });
      if (!result.ok) {
        return res.status(result.status || 400).json({
          ok: false, blocked: result.blocked, error: result.error,
          jailbreakBlocked: Boolean(result.jailbreakBlocked),
          needsExpertReview: result.needsExpertReview });
      }
      return res.json(result);
    } catch (err) {
      return res.status(500).json({ ok: false,
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });

  app.get('/api/auth/me', requireAuth, (req, res) => res.json({
    ok: true,
    user: { username: req.user.username, email: req.user.email,
            displayName: req.user.display_name, mode: req.user.mode,
            preferences: req.user.preferences || {} },
  }));

  app.post('/api/preferences', requireAuth, async (req, res) => {
    const prefs = { shortStyle: Boolean(req.body?.preferences?.shortStyle) };
    await pool.query('UPDATE users SET preferences=$2 WHERE id=$1',
                     [req.user.id, JSON.stringify(prefs)]);
    return res.json({ ok: true, user: { username: req.user.username,
                                        preferences: prefs } });
  });

  app.post('/api/memory/add', requireAuth, async (req, res) => {
    const layer = String(req.body?.layer || 'MEMORY').toUpperCase();
    const content = redactSecrets(String(req.body?.content || ''))
      .trim().slice(0, 2000);
    if (!['SOUL', 'MEMORY', 'USER'].includes(layer) || !content) {
      return res.status(400).json({ ok: false, error: 'invalid memory' });
    }
    await pool.query(
      'INSERT INTO memory(user_id,layer,source_tag,content) VALUES($1,$2,$3,$4)',
      [req.user.id, layer, 'local', content]);
    return res.json({ ok: true, layer });
  });

  app.get('/api/conversations', requireAuth, async (req, res) => {
    const { rows } = await pool.query(
      `SELECT id,title,source_tag,created_at,updated_at
         FROM conversations WHERE user_id=$1
        ORDER BY updated_at DESC LIMIT 50`, [req.user.id]);
    return res.json({ ok: true, conversations: rows });
  });

  app.get('/api/conversations/:id/messages', requireAuth, async (req, res) => {
    const { rows } = await pool.query(
      `SELECT m.id,m.role,m.content,m.route_mode,m.created_at
         FROM messages m JOIN conversations c ON c.id=m.conversation_id
        WHERE c.id=$1 AND c.user_id=$2 AND m.user_id=$2
        ORDER BY m.created_at LIMIT 200`,
      [req.params.id, req.user.id]);
    return res.json({ ok: true, messages: rows });
  });

  app.post('/api/feedback', requireAuth, async (req, res) => {
    const rating = req.body?.rating === 1 ? 1
      : req.body?.rating === -1 ? -1 : 0;
    if (!rating || !req.body?.message_id) {
      return res.status(400).json({ ok: false, error: 'invalid feedback' });
    }
    const own = await pool.query(
      `SELECT m.id,m.content,
              (SELECT p.content FROM messages p
                WHERE p.conversation_id=m.conversation_id
                  AND p.user_id=m.user_id AND p.role='user'
                  AND p.created_at<=m.created_at
                ORDER BY p.created_at DESC LIMIT 1) AS prompt,
              (SELECT f.rating FROM message_feedback f
                WHERE f.message_id=m.id AND f.user_id=m.user_id)
                AS old_rating
         FROM messages m WHERE m.id=$1 AND m.user_id=$2`,
      [req.body.message_id, req.user.id]);
    if (!own.rows.length) {
      return res.status(404).json({ ok: false, error: 'message not found' });
    }
    await pool.query(
      `INSERT INTO message_feedback(message_id,user_id,rating)
       VALUES($1,$2,$3) ON CONFLICT(user_id,message_id)
       DO UPDATE SET rating=EXCLUDED.rating`,
      [req.body.message_id, req.user.id, rating]);
    const learning = await recordFeedbackLearning(
      pool.query.bind(pool), {
        userId: req.user.id, prompt: own.rows[0].prompt || '',
        reply: own.rows[0].content || '',
        oldRating: own.rows[0].old_rating, newRating: rating });
    return res.json({ ok: true, rating, learning });
  });
}
