#!/usr/bin/env bash
# One-time, idempotent Google Cloud setup for VyapaarOS. Safe to re-run.
#
#   PROJECT_ID=my-project deploy/setup.sh
#
# Optional: REGION (asia-south1), SERVICE (vyapaar), GOOGLE_CLOUD_LOCATION (us-central1),
# STORAGE_BUCKET, STAGING_BUCKET, REPOSITORY, and TWILIO_AUTH_TOKEN (stored in Secret Manager).
# Needs gcloud signed in as a project owner, and Node.js for the Firebase CLI.
set -euo pipefail

# shellcheck source=deploy/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

# Retry an IAM call while a just-created service account propagates.
with_retry() {
  local attempt
  for attempt in 1 2 3 4 5; do
    if "$@"; then
      return 0
    fi
    log "Retrying in 10s (attempt $attempt of 5)"
    sleep 10
  done
  "$@"
}

grant_project_role() {
  with_retry gc projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$1" --role="$2" --condition=None >/dev/null
}

ensure_service_account() {
  if ! gc iam service-accounts describe "$1" >/dev/null 2>&1; then
    gc iam service-accounts create "${1%%@*}" --display-name="$2"
  fi
}

ensure_bucket() {
  local bucket="gs://${1#gs://}"
  if ! gc storage buckets describe "$bucket" >/dev/null 2>&1; then
    gc storage buckets create "$bucket" --location="$2" \
      --uniform-bucket-level-access --public-access-prevention
  else
    gc storage buckets update "$bucket" \
      --uniform-bucket-level-access --public-access-prevention >/dev/null
  fi
}

log "Enabling APIs"
gc services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  firestore.googleapis.com \
  aiplatform.googleapis.com \
  storage.googleapis.com \
  logging.googleapis.com \
  secretmanager.googleapis.com \
  identitytoolkit.googleapis.com \
  firebase.googleapis.com \
  firebaserules.googleapis.com \
  discoveryengine.googleapis.com \
  iam.googleapis.com

log "Linking Firebase to $PROJECT_ID"
firebase_projects="$(firebase_cli projects:list --json)"
if [[ "$firebase_projects" != *"\"projectId\": \"$PROJECT_ID\""* ]]; then
  firebase_cli projects:addfirebase "$PROJECT_ID"
fi

log "Enabling two-step verification (SMS multi-factor) for password sign-in"
# Needs Firebase Authentication with Identity Platform (Firebase console > Authentication > Settings > Upgrade).
mfa_token="$(gcloud auth print-access-token)"
if ! curl -fsS -X PATCH -H "Authorization: Bearer $mfa_token" -H "X-Goog-User-Project: $PROJECT_ID" \
  -H "Content-Type: application/json" \
  --data '{"mfa":{"state":"ENABLED","enabledProviders":["PHONE_SMS"]}}' \
  "https://identitytoolkit.googleapis.com/admin/v2/projects/${PROJECT_ID}/config?updateMask=mfa" >/dev/null; then
  echo "Could not enable SMS multi-factor. Upgrade to Identity Platform in the Firebase console" \
    "(Authentication > Settings), enable SMS multi-factor authentication there, and rerun." >&2
  exit 1
fi

log "Creating the Firestore Native database"
if ! gc firestore databases describe --database='(default)' >/dev/null 2>&1; then
  gc firestore databases create --database='(default)' --location="$REGION" \
    --type=firestore-native
fi

log "Deploying firestore.rules and firestore.indexes.json"
workdir="$(mktemp -d)"
trap 'rm -rf "$workdir"' EXIT
cp "$ROOT/firestore.rules" "$ROOT/firestore.indexes.json" "$workdir/"
cat >"$workdir/firebase.json" <<'JSON'
{
  "firestore": {
    "database": "(default)",
    "rules": "firestore.rules",
    "indexes": "firestore.indexes.json"
  }
}
JSON
(cd "$workdir" && firebase_cli deploy --only firestore)

log "Creating buckets"
ensure_bucket "$STORAGE_BUCKET" "$REGION"
ensure_bucket "$STAGING_BUCKET" "$GOOGLE_CLOUD_LOCATION"

log "Creating the Artifact Registry repository"
if ! gc artifacts repositories describe "$REPOSITORY" --location="$REGION" >/dev/null 2>&1; then
  gc artifacts repositories create "$REPOSITORY" --location="$REGION" \
    --repository-format=docker --description="VyapaarOS images"
fi

log "Creating service accounts"
ensure_service_account "$RUN_SA" "VyapaarOS Cloud Run runtime"
ensure_service_account "$BUILD_SA" "VyapaarOS Cloud Build"

# Runtime: Firestore data, Vertex AI (Gemini, Live, Agent Engine queries), log
# writing, and Firebase token revocation checks.
for role in roles/datastore.user roles/aiplatform.user roles/logging.logWriter \
  roles/firebaseauth.viewer; do
  grant_project_role "$RUN_SA" "$role"
done
# Invoice photos: create and read objects only; the runtime can never delete or overwrite them.
for role in roles/storage.objectCreator roles/storage.objectViewer; do
  with_retry gc storage buckets add-iam-policy-binding "gs://${STORAGE_BUCKET#gs://}" \
    --member="serviceAccount:$RUN_SA" --role="$role" >/dev/null
done
# Earlier setups granted objectAdmin; drop it on re-run (absent binding is fine).
gc storage buckets remove-iam-policy-binding "gs://${STORAGE_BUCKET#gs://}" \
  --member="serviceAccount:$RUN_SA" --role=roles/storage.objectAdmin >/dev/null 2>&1 || true
grant_project_role "$BUILD_SA" roles/cloudbuild.builds.builder

if [[ -n "${TWILIO_AUTH_TOKEN:-}" ]]; then
  log "Storing TWILIO_AUTH_TOKEN in Secret Manager as $TWILIO_SECRET"
  if ! gc secrets describe "$TWILIO_SECRET" >/dev/null 2>&1; then
    gc secrets create "$TWILIO_SECRET" --replication-policy=automatic
  fi
  current="$(gc secrets versions access latest --secret="$TWILIO_SECRET" 2>/dev/null || true)"
  if [[ "$current" != "$TWILIO_AUTH_TOKEN" ]]; then
    printf '%s' "$TWILIO_AUTH_TOKEN" |
      gc secrets versions add "$TWILIO_SECRET" --data-file=- >/dev/null
  fi
  unset current
  with_retry gc secrets add-iam-policy-binding "$TWILIO_SECRET" \
    --member="serviceAccount:$RUN_SA" --role=roles/secretmanager.secretAccessor >/dev/null
fi

cat >&2 <<EOF

Setup complete for $PROJECT_ID.
  Cloud Run region:     $REGION
  Vertex AI location:   $GOOGLE_CLOUD_LOCATION
  Storage bucket:       $STORAGE_BUCKET
  Agent staging bucket: $STAGING_BUCKET
  Runtime identity:     $RUN_SA

Next:
  1. In the Firebase console, enable Authentication > Email/Password, register a
     web app, and export its config as FIREBASE_WEB_CONFIG='{"apiKey":...}'.
  2. Deploy the planner: STAGING_BUCKET=$STAGING_BUCKET python -m server.deploy_agent
  3. Deploy the service: deploy/deploy.sh
EOF
