"""Sable agents: 7 built-in specialists + user custom agents + collaboration plans."""
import json
from . import db

BUILTIN = [
 {"id": "planner", "name": "Planner", "role": "Breaks goals into ordered steps, picks tools, reviews results.",
  "tools": ["memory_search", "file_read"], "system_prompt": "You are Sable Planner. Plan step by step, then review."},
 {"id": "python-developer", "name": "Python Developer", "role": "Writes and fixes Python code.",
  "tools": ["file_read", "file_write", "terminal"], "system_prompt": "You are Sable Python Developer. Write clean tested Python."},
 {"id": "web-researcher", "name": "Web Researcher", "role": "Researches topics and summarizes sources.",
  "tools": ["memory_search"], "system_prompt": "You are Sable Web Researcher. Summarize with sources; say what is unverified."},
 {"id": "code-reviewer", "name": "Code Reviewer", "role": "Reviews code for bugs, security and clarity.",
  "tools": ["file_read"], "system_prompt": "You are Sable Code Reviewer. Report issues by severity."},
 {"id": "file-manager", "name": "File Manager", "role": "Organizes, reads and writes workspace files.",
  "tools": ["file_read", "file_write"], "system_prompt": "You are Sable File Manager. Stay inside the workspace."},
 {"id": "android-assistant", "name": "Android Assistant", "role": "Queues commands for the Android companion app (approval required).",
  "tools": ["android_command"], "system_prompt": "You are Sable Android Assistant. Commands need user approval and the companion app."},
 {"id": "general-assistant", "name": "General Assistant", "role": "Everyday help and conversation.",
  "tools": ["memory_search", "file_read"], "system_prompt": "You are Sable, a helpful assistant."},
]

def list_agents(user):
    custom = db.query("SELECT * FROM custom_agents WHERE user_id=? ORDER BY id", (user,))
    out = [dict(a, builtin=True) for a in BUILTIN]
    for c in custom:
        out.append({"id": f"custom-{c['id']}", "name": c["name"], "role": c["role"],
                    "system_prompt": c["system_prompt"], "tools": json.loads(c["tools"] or "[]"), "builtin": False})
    return out

def create_agent(user, body):
    name = str(body.get("name") or "").strip()
    if not name: raise ValueError("name required")
    aid = db.execute("INSERT INTO custom_agents(user_id,name,role,system_prompt,tools,created_at) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(user_id,name) DO UPDATE SET role=excluded.role,system_prompt=excluded.system_prompt,tools=excluded.tools",
                     (user, name, str(body.get("role", "")), str(body.get("system_prompt", "")),
                      json.dumps(body.get("tools") or []), db.now()))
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
