#!/usr/bin/env bash
# NEXUS Agent OS -> Google Cloud Run (owner-run; needs your Google
# account + a billing-enabled project). Nothing here embeds secrets:
# the master key is generated locally and stored in Secret Manager.
#
# Usage:
#   export PROJECT_ID=my-project REGION=me-central1   # or europe-west1
#   ./deploy/cloud-run/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/../.."

: "${PROJECT_ID:?set PROJECT_ID to your Google Cloud project id}"
REGION="${REGION:-me-central1}"
SERVICE="${SERVICE:-nexus-agent}"
BUCKET_USERS="${BUCKET_USERS:-${PROJECT_ID}-nexus-users}"
BUCKET_PROFILES="${BUCKET_PROFILES:-${PROJECT_ID}-nexus-profiles}"

command -v gcloud >/dev/null || { echo "gcloud CLI not found: https://cloud.google.com/sdk/docs/install"; exit 1; }
ACCOUNT="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null || true)"
[ -n "$ACCOUNT" ] || { echo "Not logged in. Run: gcloud auth login"; exit 1; }
echo "Account: $ACCOUNT  Project: $PROJECT_ID  Region: $REGION"
gcloud config set project "$PROJECT_ID" >/dev/null

gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com \
  storage.googleapis.com

# --- master key in Secret Manager (created once, never printed) ---
if ! gcloud secrets describe nexus-master-key >/dev/null 2>&1; then
  python3 -c "import secrets,base64;print(base64.b64encode(secrets.token_bytes(32)).decode())" \
    | gcloud secrets create nexus-master-key --data-file=- >/dev/null
  echo "Created secret nexus-master-key (back it up separately!)"
fi
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
gcloud secrets add-iam-policy-binding nexus-master-key \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role=roles/secretmanager.secretAccessor >/dev/null

# --- persistent data bucket (users/ + profiles/ survive revisions) ---
for B in "$BUCKET_USERS" "$BUCKET_PROFILES"; do
  gcloud storage buckets describe "gs://${B}" >/dev/null 2>&1 || \
    gcloud storage buckets create "gs://${B}" --location="$REGION" \
      --uniform-bucket-level-access
  gcloud storage buckets add-iam-policy-binding "gs://${B}" \
    --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
    --role=roles/storage.objectAdmin >/dev/null
done

# --- deploy: ONE always-on instance (background/cron/Telegram +
# in-memory rate limits + file state assume a single writer) ---
gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --platform managed \
  --allow-unauthenticated \
  --min-instances 1 \
  --max-instances 1 \
  --cpu 1 --memory 1Gi \
  --no-cpu-throttling \
  --timeout 3600 \
  --execution-environment gen2 \
  --set-env-vars "NEXUS_ENV=production,NEXUS_HOST=0.0.0.0,NEXUS_BLOCK_PRIVATE_URLS=1" \
  --set-secrets "NEXUS_MASTER_KEY=nexus-master-key:latest" \
  --add-volume "name=users,type=cloud-storage,bucket=${BUCKET_USERS}" \
  --add-volume-mount "volume=users,mount-path=/app/users" \
  --add-volume "name=profiles,type=cloud-storage,bucket=${BUCKET_PROFILES}" \
  --add-volume-mount "volume=profiles,mount-path=/app/profiles"

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')"
echo "Deployed: $URL"
echo "Verify:   curl -s $URL/healthz"
