-- NEXUS Agent OS (Postgres/Neon). Identity always derives from session.
CREATE TABLE IF NOT EXISTS users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  username TEXT UNIQUE NOT NULL,
  email TEXT UNIQUE,
  display_name TEXT,
  password_hash TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'restricted',
  preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT UNIQUE NOT NULL,
  source_channel TEXT NOT NULL DEFAULT 'web',
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sessions_token_idx ON sessions(token_hash);
CREATE TABLE IF NOT EXISTS memory (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  layer TEXT NOT NULL CHECK (layer IN ('SOUL','MEMORY','USER')),
  source_tag TEXT NOT NULL DEFAULT 'local',
  content TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS memory_user_idx ON memory(user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS skills (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  source_tag TEXT NOT NULL DEFAULT 'api',
  skill_markdown TEXT NOT NULL,
  approved_by_user BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(user_id, name)
);
CREATE TABLE IF NOT EXISTS conversations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT 'محادثة جديدة',
  source_tag TEXT NOT NULL DEFAULT 'api',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS conversations_user_idx
  ON conversations(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id UUID NOT NULL
    REFERENCES conversations(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user','assistant','system','tool')),
  content TEXT NOT NULL,
  route_mode TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conversation_idx
  ON messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS messages_user_idx ON messages(user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS message_feedback (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  message_id UUID NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  rating SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(user_id, message_id)
);
CREATE TABLE IF NOT EXISTS learned_patterns (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  pattern_key VARCHAR(120) NOT NULL,
  sample_prompt TEXT NOT NULL,
  learned_rule TEXT NOT NULL,
  likes_count INT NOT NULL DEFAULT 0 CHECK (likes_count >= 0),
  dislikes_count INT NOT NULL DEFAULT 0 CHECK (dislikes_count >= 0),
  score INT NOT NULL DEFAULT 0,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, pattern_key)
);
CREATE INDEX IF NOT EXISTS learned_patterns_user_score_idx
  ON learned_patterns(user_id, score DESC, updated_at DESC);
CREATE TABLE IF NOT EXISTS self_capabilities (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  capability_name VARCHAR(120) NOT NULL,
  description TEXT NOT NULL,
  workflow_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
  usage_count INT NOT NULL DEFAULT 0 CHECK (usage_count >= 0),
  success_rate NUMERIC(5,2) NOT NULL DEFAULT 100.00
    CHECK (success_rate >= 0 AND success_rate <= 100),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, capability_name)
);
CREATE INDEX IF NOT EXISTS self_capabilities_user_idx
  ON self_capabilities(user_id, success_rate DESC, usage_count DESC);

-- learned UUID check (run manually to verify types after migration):
-- SELECT table_name, column_name, data_type FROM information_schema.columns
--  WHERE table_name IN ('learned_patterns','self_capabilities')
--    AND column_name IN ('id','user_id');
-- Expected: id=uuid, user_id=uuid for both tables.
