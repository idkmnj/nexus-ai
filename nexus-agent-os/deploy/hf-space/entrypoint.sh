#!/bin/sh
# NEXUS Agent OS — HF Space entrypoint.
# Data: HF persistent storage mounts at /data (paid add-on). Without it
# the container filesystem is EPHEMERAL: accounts/memory/keys vanish on
# rebuild/restart. We link users/ + profiles/ into /data when writable.
set -eu
APP_DIR="${NEXUS_APP_DIR:-/app}"
cd "$APP_DIR"

DATA_DIR="${NEXUS_DATA_DIR:-/data}"
if mkdir -p "$DATA_DIR/users" "$DATA_DIR/profiles" 2>/dev/null \
   && [ -w "$DATA_DIR" ]; then
  echo "[hf] persistent data dir: $DATA_DIR"
else
  DATA_DIR="$APP_DIR/.data"
  mkdir -p "$DATA_DIR/users" "$DATA_DIR/profiles"
  echo "[hf] WARNING: /data not writable — EPHEMERAL storage." >&2
  echo "[hf] Enable Persistent Storage in Space settings or data is lost on restart." >&2
fi

for d in users profiles; do
  if [ -L "$APP_DIR/$d" ]; then
    rm "$APP_DIR/$d"
  elif [ -d "$APP_DIR/$d" ]; then
    # move any seed content once, then replace with symlink
    cp -a "/app/$d/." "$DATA_DIR/$d/" 2>/dev/null || true
    rm -rf "$APP_DIR/$d"
  fi
  ln -s "$DATA_DIR/$d" "$APP_DIR/$d"
done

# Master key: prefer Space secret NEXUS_MASTER_KEY. Fallback: generate
# once into the data dir (survives only with persistent storage).
if [ -z "${NEXUS_MASTER_KEY:-}" ]; then
  if [ -f "$DATA_DIR/master.key" ]; then
    NEXUS_MASTER_KEY="$(cat "$DATA_DIR/master.key")"
  else
    NEXUS_MASTER_KEY="$(python3 -c 'import secrets,base64;print(base64.b64encode(secrets.token_bytes(32)).decode())')"
    printf '%s' "$NEXUS_MASTER_KEY" > "$DATA_DIR/master.key"
    chmod 600 "$DATA_DIR/master.key" 2>/dev/null || true
    echo "[hf] WARNING: generated master key in data dir. Set Space secret" >&2
    echo "[hf] NEXUS_MASTER_KEY for stable encryption across rebuilds." >&2
  fi
  export NEXUS_MASTER_KEY
fi

export NEXUS_ENV="${NEXUS_ENV:-production}"
export NEXUS_HOST="0.0.0.0"
export NEXUS_PORT="${PORT:-7860}"
exec python3 run.py --web
