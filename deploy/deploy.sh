#!/usr/bin/env bash
# Build the VyapaarOS image with Cloud Build and deploy it to Cloud Run. Safe to re-run.
#
#   PROJECT_ID=my-project FIREBASE_WEB_CONFIG='{"apiKey":"..."}' \
#   PLANNER_MODEL=... LIVE_MODEL=... CAPTURE_MODEL=... deploy/deploy.sh
#
# Optional: REGION, SERVICE, GOOGLE_CLOUD_LOCATION, STORAGE_BUCKET, AGENT_ENGINE_RESOURCE, LIVE_VOICE,
# MAX_INSTANCES (default 2),
# IMAGE (deploy an existing image and skip the build), TAG, and for Twilio SMS:
# SMS_MODE=twilio TWILIO_ACCOUNT_SID plus TWILIO_FROM_NUMBER or TWILIO_MESSAGING_SERVICE_SID
# (the auth token comes from the Secret Manager secret created by setup.sh).
# Unset model variables leave that feature off; the API answers 503 for it.
set -euo pipefail

# shellcheck source=deploy/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

SMS_MODE="${SMS_MODE:-demo}"
MAX_INSTANCES="${MAX_INSTANCES:-2}"
: "${FIREBASE_WEB_CONFIG:?Set FIREBASE_WEB_CONFIG to the Firebase web app config JSON (Firebase console > Project settings > Your apps).}"
if ! printf '%s' "$FIREBASE_WEB_CONFIG" | python3 -c 'import json, sys; json.load(sys.stdin)' 2>/dev/null; then
  echo "FIREBASE_WEB_CONFIG must be a JSON object." >&2
  exit 1
fi

secret_flags=(--clear-secrets)
if [[ "$SMS_MODE" == "twilio" ]]; then
  : "${TWILIO_ACCOUNT_SID:?SMS_MODE=twilio needs TWILIO_ACCOUNT_SID.}"
  if [[ -z "${TWILIO_FROM_NUMBER:-}${TWILIO_MESSAGING_SERVICE_SID:-}" ]]; then
    echo "SMS_MODE=twilio needs TWILIO_FROM_NUMBER or TWILIO_MESSAGING_SERVICE_SID." >&2
    exit 1
  fi
  if ! gc secrets describe "$TWILIO_SECRET" >/dev/null 2>&1; then
    echo "Secret $TWILIO_SECRET is missing. Run TWILIO_AUTH_TOKEN=... deploy/setup.sh first." >&2
    exit 1
  fi
  secret_flags=(--set-secrets="TWILIO_AUTH_TOKEN=${TWILIO_SECRET}:latest")
elif [[ "$SMS_MODE" != "demo" ]]; then
  echo "SMS_MODE must be demo or twilio." >&2
  exit 1
fi

if [[ -z "${IMAGE:-}" ]]; then
  IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPOSITORY}/${SERVICE}:${TAG:-$(date -u +%Y%m%d-%H%M%S)}"
  log "Building $IMAGE with Cloud Build"
  gc builds submit "$ROOT" --tag="$IMAGE" --region="$REGION" \
    --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILD_SA}" \
    --default-buckets-behavior=regional-user-owned-bucket
fi

AUTH_MODE=firebase
STORE=firestore
GOOGLE_GENAI_USE_VERTEXAI=true
GOOGLE_CLOUD_PROJECT="$PROJECT_ID"
STORAGE_BUCKET="${STORAGE_BUCKET#gs://}"
env_vars=(
  AUTH_MODE STORE GOOGLE_GENAI_USE_VERTEXAI GOOGLE_CLOUD_PROJECT GOOGLE_CLOUD_LOCATION
  PLANNER_MODEL LIVE_MODEL LIVE_VOICE CAPTURE_MODEL STORAGE_BUCKET AGENT_ENGINE_RESOURCE
  FIREBASE_WEB_CONFIG SMS_MODE TWILIO_ACCOUNT_SID TWILIO_FROM_NUMBER
  TWILIO_MESSAGING_SERVICE_SID
)
export "${env_vars[@]}"

# An env-vars file keeps JSON values (FIREBASE_WEB_CONFIG) intact; --set-env-vars
# would split them on commas. Empty values are left out.
env_file="$(mktemp)"
trap 'rm -f "$env_file"' EXIT
python3 - "$env_file" "${env_vars[@]}" <<'PY'
import json
import os
import sys

path, *names = sys.argv[1:]
with open(path, "w") as fh:
    for name in names:
        if value := os.environ.get(name, ""):
            fh.write(f"{name}: {json.dumps(value)}\n")
PY

# Recovery runs outside requests, so keep one instance with CPU always allocated.
# Session affinity and the 60-minute timeout keep /api/voice WebSockets on one instance.
# --max-instances caps cost: a traffic spike or abuse cannot scale out unbounded billable instances.
log "Deploying $SERVICE to Cloud Run in $REGION"
gc run deploy "$SERVICE" \
  --image="$IMAGE" \
  --region="$REGION" \
  --service-account="$RUN_SA" \
  --allow-unauthenticated \
  --min-instances=1 \
  --max-instances="$MAX_INSTANCES" \
  --no-cpu-throttling \
  --session-affinity \
  --timeout=3600 \
  --memory=1Gi \
  --env-vars-file="$env_file" \
  "${secret_flags[@]}"

url="$(gc run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
domain="${url#https://}"

log "Authorizing $domain for Firebase sign-in"
token="$(gcloud auth print-access-token)"
config_url="https://identitytoolkit.googleapis.com/admin/v2/projects/${PROJECT_ID}/config"
domains="$(curl -fsS -H "Authorization: Bearer $token" -H "X-Goog-User-Project: $PROJECT_ID" "$config_url")"
patch="$(printf '%s' "$domains" | python3 -c '
import json, sys
domains = json.load(sys.stdin).get("authorizedDomains", [])
if sys.argv[1] not in domains:
    print(json.dumps({"authorizedDomains": [*domains, sys.argv[1]]}))
' "$domain")"
if [[ -n "$patch" ]]; then
  curl -fsS -X PATCH -H "Authorization: Bearer $token" -H "X-Goog-User-Project: $PROJECT_ID" \
    -H "Content-Type: application/json" --data "$patch" \
    "${config_url}?updateMask=authorizedDomains" >/dev/null
fi

cat >&2 <<EOF

Deployed $IMAGE
  URL: $url
Next: after signing in once, make yourself the admin with
  GOOGLE_CLOUD_PROJECT=$PROJECT_ID python -m server.provision admin YOUR_EMAIL
EOF
