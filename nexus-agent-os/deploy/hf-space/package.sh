#!/bin/sh
# Assemble a ready-to-upload HF Space folder (no secrets, no user data).
set -eu
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$HOME/workspace/nexus-agent-hf-space}"
rm -rf "$OUT"
mkdir -p "$OUT"
# app source (exclude data/secrets/caches/tests bulk)
for p in run.py config.yaml nexus_os companion skills assets scripts; do
  cp -r "$SRC/$p" "$OUT/"
done
for p in API-GATEWAY.md CAPABILITIES.md FREE-MODELS.md MOOD-CLIPS.md \
         PROTOCOL.md SCENARIOS.md SECURITY-AUDIT.md SOCIAL.md DEPLOY.md; do
  [ -f "$SRC/$p" ] && cp "$SRC/$p" "$OUT/"
done
find "$OUT" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$OUT" -name '*.pyc' -delete
# HF root files overwrite
cp "$SRC/deploy/hf-space/Dockerfile" "$OUT/Dockerfile"
cp "$SRC/deploy/hf-space/README.md" "$OUT/README.md"
cp "$SRC/deploy/hf-space/entrypoint.sh" "$OUT/entrypoint.sh"
cp "$SRC/deploy/hf-space/HF-DEPLOY.md" "$OUT/HF-DEPLOY.md"
chmod +x "$OUT/entrypoint.sh"
printf '.env\nusers/\nprofiles/\n__pycache__/\n*.pyc\n' > "$OUT/.gitignore"
printf '.env\nusers/\nprofiles/\n__pycache__/\n*.pyc\n.git/\n' > "$OUT/.dockerignore"
echo "HF Space package ready: $OUT"
find "$OUT" -type f | wc -l
