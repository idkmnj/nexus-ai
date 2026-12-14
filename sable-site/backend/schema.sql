-- SABLE AGENT V2 schema (SQLite, stdlib sqlite3)
CREATE TABLE IF NOT EXISTS memory_items(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
 content TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_memory_user ON memory_items(user_id);
CREATE TABLE IF NOT EXISTS skills(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, name TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '', instructions TEXT NOT NULL DEFAULT '',
 tools TEXT NOT NULL DEFAULT '[]', enabled INTEGER NOT NULL DEFAULT 1,
 source TEXT NOT NULL DEFAULT 'created', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS custom_agents(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, name TEXT NOT NULL,
 role TEXT NOT NULL DEFAULT '', system_prompt TEXT NOT NULL DEFAULT '',
 tools TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS providers(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, type TEXT NOT NULL,
 name TEXT NOT NULL, base_url TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
 api_key_enc TEXT NOT NULL DEFAULT '', usage_prompt_tokens INTEGER NOT NULL DEFAULT 0,
 usage_completion_tokens INTEGER NOT NULL DEFAULT 0, usage_requests INTEGER NOT NULL DEFAULT 0,
 last_error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS mcp_servers(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, name TEXT NOT NULL,
 command TEXT NOT NULL, args TEXT NOT NULL DEFAULT '[]', env TEXT NOT NULL DEFAULT '{}',
 enabled INTEGER NOT NULL DEFAULT 1, tools TEXT NOT NULL DEFAULT '[]',
 last_discovered_at TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS runtime_tasks(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, type TEXT NOT NULL,
 payload TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'queued',
 result TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, started_at TEXT NOT NULL DEFAULT '', finished_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS connectors(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, name TEXT NOT NULL,
 config_enc TEXT NOT NULL DEFAULT '', allowed_ids TEXT NOT NULL DEFAULT '[]',
 enabled INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS android_commands(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, command TEXT NOT NULL,
 args TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'queued_waiting_companion',
 created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(
 user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(user_id,key));
CREATE TABLE IF NOT EXISTS audit_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, action TEXT NOT NULL,
 detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, action TEXT NOT NULL,
 detail TEXT NOT NULL DEFAULT '', approved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS external_skill_activations(
 user_id TEXT NOT NULL, skill_name TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
 enabled INTEGER NOT NULL DEFAULT 0, approved INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL, PRIMARY KEY(user_id,skill_name));
CREATE TABLE IF NOT EXISTS schedules(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, type TEXT NOT NULL,
 payload TEXT NOT NULL DEFAULT '{}', interval_seconds INTEGER NOT NULL DEFAULT 0,
 next_run_at TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS android_devices(
 device_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
 token_hash TEXT NOT NULL, created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL DEFAULT '');

-- Email auth (our own login): scrypt password hashes, hashed session tokens.
CREATE TABLE IF NOT EXISTS auth_users(
 id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, pw_hash TEXT NOT NULL,
 created_at REAL NOT NULL, failed_count INTEGER NOT NULL DEFAULT 0,
 locked_until REAL NOT NULL DEFAULT 0,
 totp_enc TEXT NOT NULL DEFAULT '', totp_enabled INTEGER NOT NULL DEFAULT 0,
 totp_last_counter INTEGER NOT NULL DEFAULT -1,
 recovery_hashes TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS auth_sessions(
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES auth_users(id),
 created_at REAL NOT NULL, expires_at REAL NOT NULL, last_seen REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);
CREATE TABLE IF NOT EXISTS auth_attempts(
 id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL, ip TEXT NOT NULL DEFAULT '',
 ok INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_auth_attempts ON auth_attempts(email,ip,at);

-- Performance indexes (also created by modules/db.py init for old DBs)
-- idx_memory_user_layer created by db.init after layer migration
-- idx_memory_user_imp created by db.init after importance migration
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id,id DESC);
CREATE INDEX IF NOT EXISTS idx_providers_user ON providers(user_id,type);
CREATE INDEX IF NOT EXISTS idx_tasks_user ON runtime_tasks(user_id,id DESC);

-- Per-user envelope encryption: random DEK per user, stored only wrapped
-- under a master-derived KEK (modules/vault.py). Deleting the row
-- crypto-shreds all of that user's sealed records.
CREATE TABLE IF NOT EXISTS user_keys(
 user_id TEXT PRIMARY KEY, wrapped_dek TEXT NOT NULL,
 created_at TEXT NOT NULL, rotated_at TEXT NOT NULL DEFAULT '');

-- Saved conversations (per-user isolated; guest identity persists by cookie)
CREATE TABLE IF NOT EXISTS conversations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
 title TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id,updated_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS conversation_messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL
   REFERENCES conversations(id) ON DELETE CASCADE,
 user_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
 who TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_conv_msgs ON conversation_messages(conversation_id,id);
