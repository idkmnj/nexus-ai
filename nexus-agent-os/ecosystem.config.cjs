// PM2 process config. Secrets come from the environment only —
// never put DATABASE_URL / tokens / keys in this file.
module.exports = {
  apps: [
    {
      name: 'nexus-agent-os',
      script: 'run.py',
      interpreter: 'python3',
      args: '--web',
      cwd: __dirname,
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 3000,
      max_memory_restart: '700M',
      env: { NEXUS_ENV: 'development' },
      env_production: { NEXUS_ENV: 'production' },
    },
    {
      name: 'nexus-engine-node',
      script: 'server.js',
      interpreter: 'node',
      cwd: __dirname,
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 3000,
      max_memory_restart: '700M',
      env: { NODE_ENV: 'development' },
      env_production: { NODE_ENV: 'production' },
    },
  ],
};
