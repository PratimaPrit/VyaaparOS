# shellcheck shell=bash
# Shared settings for deploy/setup.sh and deploy/deploy.sh. Source it; do not run it.

: "${PROJECT_ID:?Set PROJECT_ID to the Google Cloud project ID.}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-vyapaar}"
# Vertex AI location for Gemini, Gemini Live and Agent Engine. Model availability
# differs by region, so this is separate from the Cloud Run REGION.
GOOGLE_CLOUD_LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
REPOSITORY="${REPOSITORY:-$SERVICE}"
# Bare bucket names (no gs:// prefix).
STORAGE_BUCKET="${STORAGE_BUCKET:-${PROJECT_ID}-${SERVICE}-files}"
STAGING_BUCKET="${STAGING_BUCKET:-gs://${PROJECT_ID}-${SERVICE}-staging}"
TWILIO_SECRET="${TWILIO_SECRET:-${SERVICE}-twilio-auth-token}"
RUN_SA="${SERVICE}-run@${PROJECT_ID}.iam.gserviceaccount.com"
BUILD_SA="${SERVICE}-build@${PROJECT_ID}.iam.gserviceaccount.com"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

gc() {
  gcloud --project="$PROJECT_ID" --quiet "$@"
}

log() {
  printf '\n==> %s\n' "$*" >&2
}

# Firebase CLI: use an installed `firebase`, else npx. It authenticates with
# `firebase login` or Application Default Credentials.
firebase_cli() {
  if command -v firebase >/dev/null 2>&1; then
    firebase --project="$PROJECT_ID" --non-interactive "$@"
  else
    npx --yes firebase-tools --project="$PROJECT_ID" --non-interactive "$@"
  fi
}
