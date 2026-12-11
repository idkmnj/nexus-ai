#!/usr/bin/env bash
# Backup tenant data (users/ + profiles/). Contains encrypted keys and
# password/token HASHES — still treat the archive as sensitive.
# Usage: scripts/backup.sh [dest-dir]   (default ./backups)
set -euo pipefail
cd "$(dirname "$0")/.."
DEST="${1:-backups}"
mkdir -p "$DEST"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="$DEST/nexus-backup-$STAMP.tar.gz"
tar -czf "$OUT" users profiles 2>/dev/null || tar -czf "$OUT" users
chmod 600 "$OUT"
echo "backup: $OUT"
echo "REMINDER: back up NEXUS_MASTER_KEY separately — without it,"
echo "encrypted user API keys in this archive cannot be decrypted."
# Restore: stop service, tar -xzf <archive> in app root, start service.
