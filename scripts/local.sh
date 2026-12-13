#!/usr/bin/env bash
# Run VyapaarOS locally with Firebase sign-in. Every setting comes from .env (copy .env.example).
# - FIREBASE_AUTH_EMULATOR_HOST set: the Firebase Auth Emulator (started unless already running),
#   with the local test accounts created on every start.
# - Otherwise: the real Firebase project GOOGLE_CLOUD_PROJECT (needs `gcloud auth application-default login`).
set -euo pipefail
cd "$(dirname "$0")/.."

[[ -f .env ]] || { echo "Missing .env. Copy .env.example to .env and fill it in." >&2; exit 1; }
set -a
# shellcheck disable=SC1091
. ./.env
set +a

: "${PORT:?Set PORT in .env}" "${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT in .env}" \
  "${FIREBASE_WEB_CONFIG:?Set FIREBASE_WEB_CONFIG in .env}" "${AUTH_MODE:?Set AUTH_MODE in .env}" \
  "${STORE:?Set STORE in .env}"
PYTHON=${PYTHON:-.venv/bin/python}
serve() { "$PYTHON" -m uvicorn server.main:app --host 127.0.0.1 --port "$PORT"; }

if [[ -z "${FIREBASE_AUTH_EMULATOR_HOST:-}" ]]; then
  echo "Sign in at http://localhost:$PORT (Firebase project $GOOGLE_CLOUD_PROJECT)." >&2
  exec "$PYTHON" -m uvicorn server.main:app --host 127.0.0.1 --port "$PORT"
fi

: "${LOCAL_PASSWORD:?Set LOCAL_PASSWORD in .env (password of the emulator test accounts)}"
EMULATOR=http://$FIREBASE_AUTH_EMULATOR_HOST
emulator_pid=
cleanup() { [[ -n "$emulator_pid" ]] && kill "$emulator_pid" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

if ! curl -fsS "$EMULATOR/" >/dev/null 2>&1; then
  # The emulator port is set in firebase.json; keep it equal to FIREBASE_AUTH_EMULATOR_HOST.
  npx -y firebase-tools@latest emulators:start --only auth --project "$GOOGLE_CLOUD_PROJECT" &
  emulator_pid=$!
  for _ in $(seq 120); do
    curl -fsS "$EMULATOR/" >/dev/null 2>&1 && break
    kill -0 "$emulator_pid" 2>/dev/null || { echo "The Auth Emulator failed to start." >&2; exit 1; }
    sleep 1
  done
  curl -fsS "$EMULATOR/" >/dev/null || { echo "The Auth Emulator did not come up on $EMULATOR." >&2; exit 1; }
fi

"$PYTHON" -m server.provision local-accounts --password "$LOCAL_PASSWORD"
echo "Sign in at http://localhost:$PORT with the emulator test accounts (see README)." >&2
serve &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true; cleanup' EXIT INT TERM
wait "$server_pid"
