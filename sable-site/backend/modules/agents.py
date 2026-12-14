"""Sable agents: 7 built-in specialists + user custom agents + collaboration plans.

System prompts come from modules/agent_prompts.py (original Sable wording,
public-technique based; see docs/MATH_AND_PROMPTS.md). Every built-in agent
carries the verified math tool — no mental arithmetic."""
import json
from . import db
from .agent_prompts import prompt_for_builtin

BUILTIN = [
 {"id": "planner", "name": "Planner", "role": "Breaks goals into ordered steps, picks tools, reviews results.",
  "tools": ["memory_search", "file_read", "math_calc", "training_pipeline"]},
 {"id": "python-developer", "name": "Python Developer", "role": "Writes and fixes Python code.",
  "tools": ["file_read", "file_write", "terminal", "math_calc", "training_pipeline"]},
 {"id": "web-researcher", "name": "Web Researcher", "role": "Researches topics and summarizes sources.",
  "tools": ["memory_search", "math_calc"]},
 {"id": "code-reviewer", "name": "Code Reviewer", "role": "Reviews code for bugs, security and clarity.",
  "tools": ["file_read", "math_calc"]},
 {"id": "file-manager", "name": "File Manager", "role": "Organizes, reads and writes workspace files.",
  "tools": ["file_read", "file_write", "math_calc"]},
 {"id": "android-assistant", "name": "Android Assistant", "role": "Queues commands for the Android companion app (approval required).",
  "tools": ["android_command", "math_calc"]},
 {"id": "general-assistant", "name": "General Assistant", "role": "Everyday help and conversation.",
  "tools": ["memory_search", "file_read", "math_calc"]},
]
for _a in BUILTIN:
    _a["system_prompt"] = prompt_for_builtin(_a["id"])

def list_agents(user):
    custom = db.query("SELECT * FROM custom_agents WHERE user_id=? ORDER BY id", (user,))
    out = [dict(a, builtin=True) for a in BUILTIN]
    for c in custom:
        out.append({"id": f"custom-{c['id']}", "name": c["name"], "role": c["role"],
                    "system_prompt": c["system_prompt"], "tools": json.loads(c["tools"] or "[]"), "builtin": False})
    return out

def create_agent(user, body):
    name = str(body.get("name") or "").strip()[:120]
    if not name: raise ValueError("name required")
    # A custom agent named like a built-in (id or display name, any case)
    # would list twice and be unreachable by name: get_agent matches the
    # built-in first. Refuse the collision instead of shadowing.
    if name.lower() in {a["id"].lower() for a in BUILTIN} | \
            {a["name"].lower() for a in BUILTIN}:
        raise ValueError(f"agent name conflicts with a built-in agent: {name}")
    tools = body.get("tools") or []
    if not isinstance(tools, list) or len(tools) > 50:
        raise ValueError("tools must be a list of at most 50")
    tools = [str(t)[:80] for t in tools]
    if not db.query_one("SELECT id FROM custom_agents WHERE user_id=? AND name=?",
                        (user, name)):
        db.check_guest_quota(
            user, "agents",
            "SELECT COUNT(*) c FROM custom_agents WHERE user_id=?", (user,))
    aid = db.execute("INSERT INTO custom_agents(user_id,name,role,system_prompt,tools,created_at) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(user_id,name) DO UPDATE SET role=excluded.role,system_prompt=excluded.system_prompt,tools=excluded.tools",
                     (user, name, str(body.get("role", ""))[:500],
                      str(body.get("system_prompt", ""))[:20000],
                      json.dumps(tools), db.now()))
    db.audit(user, "agent.create", name)
    return {"id": f"custom-{aid}", "name": name, "role": body.get("role", ""), "builtin": False}

def get_agent(user, agent_id):
    for a in list_agents(user):
        if a["id"] == agent_id or a["name"].lower() == str(agent_id).lower():
            return a
    return BUILTIN[-1]

def collaboration_plan(agent_ids):
    """Ordered hand-off plan when several agents work together."""
    names = [next((a["name"] for a in BUILTIN if a["id"] == i), i) for i in (agent_ids or [])]
    if len(names) < 2: return []
    steps = [{"agent": names[0], "task": "plan and delegate"}]
    steps += [{"agent": n, "task": "execute assigned part"} for n in names[1:]]
    steps.append({"agent": names[0], "task": "review combined result"})
    return steps
