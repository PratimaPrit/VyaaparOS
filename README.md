# VyapaarOS

Voice-first procurement and receivables for a kirana shop. The hackathon demo uses a React/TypeScript PWA, FastAPI, a persistent SQLite database, two seeded shops, and idempotent mock supplier and messaging adapters. The account menu switches shop or role in local demo mode. Demo identities are for loopback use.

## Run locally

Use Python 3.12 and Node.js 22.13 or later. From the project root on Windows:

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.venv/Scripts/python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. For frontend development, run the API on port 8000 and run `npm --prefix frontend run dev` in another terminal. Local records persist in `.data`. Set `DATA_DIR` to use another database.

## Reference workflow

1. Select **Order and send reminders**, then **Prepare plan**. You can also type or dictate in English, Hindi or Hinglish. Local voice capture uses the browser’s speech recognition and requires microphone permission and browser support. With Gemini Live configured, the browser streams microphone audio via the authenticated backend.
2. Review 50 one-kilogram rice packets from Supplier B for ₹8,500, ₹1,500 of budget remaining, and 12 individual reminder previews. Edit quantities, budget, due date, recipients or wording before approval.
3. Select **Approve plan** as the shop owner. Track order and message submission receipts, including skipped or failed actions, under **Workflows**. Inventory lists on-hand stock. Submitting a purchase order leaves on-hand stock at its current level until goods are received.

The local interpreter covers the seeded catalog and example command patterns. Unresolved purchase fields appear in an editable clarification form. The Gemini planner supports free-form requests when configured. Invoice-photo extraction and Gemini Enterprise registration are stretch features.

## Service boundaries

- `server/intent.py` and `server/agents.py` interpret goals. Gemini agents only propose structured intent. The server independently validates the request and reads business facts.
- `server/workflows.py` handles quotes, owner-approved plan versions, per-customer invoice grouping, action claims, receipts, retry and recovery. It rechecks terms and current balances before submission. Unknown provider results remain visible for reconciliation.
- `server/store.py` supports local SQLite and transactional Firestore. The pilot stores each workflow with its action records and audit history in one document. This limits workflow size to Firestore’s document size limit when using the managed store.
- `server/main.py` serves the UI, authenticated API, live audio gateway and recovery worker. `/docs` exposes the HTTP contracts. The mock provider stores receipts separately from workflow updates to exercise recovery after a crash.

## Google Cloud configuration

The included Dockerfile builds the frontend and serves it with FastAPI on Cloud Run. Cloud mode requires a project, application default credentials, Firebase Authentication with email/password enabled, and a Firestore Native database. The backend service identity needs access to the configured Firestore database, Firebase token revocation checks and the selected Vertex AI services.

| Setting | Use |
| --- | --- |
| `AUTH_MODE=firebase`, `STORE=firestore` | Verify Firebase user tokens and resolve roles from shop membership records. Cloud Run always requires Firebase authentication. |
| `FIREBASE_WEB_CONFIG` | JSON containing the Firebase web app configuration for sign-in. |
| `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI=true` | Select the project, region and Vertex AI SDK mode. |
| `PLANNER_MODEL` | Set an available Gemini model ID to enable the ADK planner and its four specialist tools. |
| `LIVE_MODEL` | Set a supported Live audio model to enable server-side Gemini Live sessions. |
| `AGENT_ENGINE_RESOURCE` | Use a deployed ADK agent resource for planning. Otherwise the configured ADK planner runs inside the API service. |

Install `requirements-cloud.txt` for these integrations. Create each Firebase user, then run `python -m server.provision sharma FIREBASE_UID owner` with project administrator credentials to load sample shop data and assign membership. The user signs in again to receive the shop claim. Replace the last argument with `staff` for a draft-only account. Configure the Firestore collection-group single-field ascending index for `flows.status` used by the recovery scan. For continuous recovery on Cloud Run, allocate CPU outside requests and keep at least one instance running.

To deploy the optional remote planner, set `STAGING_BUCKET` to a staging bucket URI, set the project, location and planner model, and run `python -m server.deploy_agent`. Configure the returned resource on the API. Supplier and messaging adapters stay mocked in cloud demo mode.

## Verification

```powershell
.venv/Scripts/python -m pip install -r requirements-test.txt
.venv/Scripts/python -m unittest discover -s tests -v
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:e2e
```

Browser tests use installed Chrome. Set `BROWSER_CHANNEL=msedge` for Edge. They start a separate API on port 8021 with an isolated temporary database. Backend tests cover multilingual intent, ambiguous packs, budget and deadline rejection, changed quotes, stale approvals, shop and role isolation, concurrent restart, partial retry, and invoice settlement.
