# VyapaarOS

Voice-first procurement and receivables for a kirana shop. The hackathon demo uses a React/TypeScript PWA, FastAPI, a persistent SQLite database, two seeded shops, and idempotent mock supplier and messaging adapters. Everyone signs in with Firebase Authentication (Google or email and password); locally that runs against the Firebase Auth Emulator.

## Features

- Voice or text requests in English, Hindi or Hinglish become editable, versioned purchase and reminder plans. Only the shop owner can approve them.
- The Gemini planner (ADK on Vertex AI or Agent Engine) works through typed ADK tools for catalog, quotes, overdue balances and the plan schema. It proposes plans and never executes them.
- Gemini Live voice is a turn-based conversation for creating a purchase plan. You speak, Gemini replies out loud in your language and asks only for what is missing among **what** you want, **how much**, and **by when**, then waits for you. Anything else, spoken or typed (prices, suppliers, general questions), gets the single reply "Mujhe iski jankari nahi hai." Typed off-topic requests are refused with that message instead of becoming a plan. One plan covers one item. The mic is muted while the reply plays, so the assistant never hears itself. Each thing you say is added to the request box, and the planner uses the latest value when you correct yourself. The conversation shows under the mic button.
- Invoice photo capture: `POST /api/invoices/capture` reads a photographed invoice with Gemini (`CAPTURE_MODEL`). The owner confirms the fields, and the photo is stored privately in Cloud Storage (`STORAGE_BUCKET`).
- Billing: the owner records what a customer took (`POST /api/bills`) at each item's selling price, which can be edited per line, and saves the bill as **Paid** or **Not paid (overdue)**. Each bill is an invoice (`INV-NNNN`, issued and due today) that reduces on-hand stock and shows up in Billing and Overview. Billing is the single place for all invoices; there is no separate Receivables tab. Click an invoice number to preview or download its PDF. Click an **Overdue** badge for the overdue details and the SMS alert. **Capture invoice** (photo) and search live there too. An unpaid bill can be marked paid later (`POST /api/invoices/{id}/paid`) or sent an SMS alert straight away. It is badged "Due today" on the day it is made and counts as overdue from the next day. A repeated `request_id` returns the original bill, so a double-click never bills twice. Customers are identified by **mobile number only**, because names can repeat. The New bill lookup searches by mobile number (any 3+ digits; spaces, dashes and +91 are ignored). A bill or captured invoice with a known mobile files under that customer. A new mobile, or no mobile, creates a new customer even if the name already exists. A plain 10-digit Indian number is stored as +91….
- Supplier availability: the admin switches supplier offers on or off (`/api/offers`), and quotes and running plans re-check them.
- Inventory editing: only the admin edits stock rows (`PUT /api/stock/{sku}`) and adds catalog items (`POST /api/stock`).
- New item while ordering: in a plan's **Change details**, the owner (or the admin) can pick **+ Add a new item…** and type the item name, pack size, supplier and quoted price per pack (`POST /api/stock/new-item`). The item joins the inventory with 0 stock and no selling price. The owner's quote becomes its only supplier offer, so the order is planned with that supplier straight away. Typing an item that already exists, in any letter case, is refused with a hint to pick it from the list. Staff do not get this option.
- Loose selling: 5 kg bags (rice, atta) can be billed whole or loose by the kg, at a per-kg price taken from the bag price. Loose sales use the open bag first and open a new one when needed; Inventory shows sealed bags plus what is left in the open one.
- Goods received: when a purchase order arrives, the owner clicks **Mark goods received** on the workflow (`POST /api/flows/{key}/receive`). This adds the ordered quantity to stock exactly once. Billing reduces stock and receiving adds it back, so items never get stuck at zero.
- Safe retries: an order whose outcome was unknown (`uncertain`) can be retried. Retry first looks up the supplier receipt and adopts it, so the supplier never gets a duplicate order. Uncertain messages on a channel that cannot confirm them (Twilio SMS) stay manual.
- Clear AI errors: if Gemini's free quota runs out, you get 429 "…free quota is used up…" instead of a generic failure. A reply the app can't understand gives 422 "Please rephrase: what you want, how much, and by when."
- Abuse limits: request bodies are capped before authentication at 64 KB, or 12 MB for invoice photos. Each shop can run 2 photo captures at a time, and each user one voice session.
- Invoice PDFs, and customer reminders through pluggable notification channels (`server/notify/`): a demo channel and Twilio SMS today. A new channel such as WhatsApp or email is one module that registers itself; workflows and the UI need no change.
- On Google Cloud: Cloud Run, Firebase Authentication, Firestore, Cloud Storage, Secret Manager, structured audit logs in Cloud Logging, Vertex AI Agent Engine and Gemini Enterprise registration.

## Run locally

Use Python 3.12 and Node.js 22.13 or later. From the project root on Windows:

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.venv/Scripts/python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

On macOS or Linux:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. For frontend development, run the API on port 8000 and run `npm --prefix frontend run dev` in another terminal. Local records persist in `.data`. Set `DATA_DIR` to use another database.

The plain `uvicorn` command uses `AUTH_MODE=demo`, which signs you in automatically as the Sharma owner. Automated tests use it; for real sign-in, use the script below.

### Sign-in, roles and merchants locally

`scripts/local.sh` (macOS, Linux, WSL) runs the app with real Firebase sign-in. **All settings live in `.env`** (git-ignored): copy `.env.example` to `.env` and fill it in. The code and the script hold no project ids, keys, ports or passwords. It needs `requirements-cloud.txt` for `firebase-admin`.

```sh
.venv/bin/python -m pip install -r requirements-cloud.txt
npm --prefix frontend run build
cp .env.example .env        # then edit .env
scripts/local.sh
```

- **Real Firebase project** (real Google sign-in): set `GOOGLE_CLOUD_PROJECT` and `FIREBASE_WEB_CONFIG` (Firebase console > Project settings > Your apps), run `gcloud auth application-default login` once, and in the Firebase console enable **Authentication > Sign-in method > Email/Password and Google**. `PASSWORD_2FA=off` until the project has billing: Firebase SMS two-step verification needs Identity Platform. Open the app at **http://localhost:`PORT`** (Firebase authorizes `localhost` by default).
- **Firebase Auth Emulator** (no Google project): set the emulator block from `.env.example` (`FIREBASE_AUTH_EMULATOR_HOST`, an emulator `GOOGLE_CLOUD_PROJECT` and `FIREBASE_WEB_CONFIG`, `LOCAL_PASSWORD`). The script starts the emulator (port in `firebase.json`; one already running is reused), creates the test accounts below on every start, and stops the emulator when it exits. Google sign-in shows the emulator's stand-in account picker.

Emulator test accounts (password: `LOCAL_PASSWORD` from `.env`):

| Account | Role | Two-step verification number |
| --- | --- | --- |
| `admin@vyapaar.local` | admin: every merchant | `+919800000001` |
| `owner@sharma.local` | owner of Sharma Kirana Store | `+919800000002` |
| `staff@sharma.local` | staff of Sharma Kirana Store | `+919800000003` |
| `owner@mehta.local` | owner of Mehta Wholesale | `+919800000004` |

A new account has no access until it registers a shop or the admin adds it to a merchant.

**Create an account** on the login page signs up with your name, email, password and mobile number, then either registers a new shop or waits for the admin to add you to one. Firebase emails a verification link first. With the emulator no email is sent: it prints the link in the `scripts/local.sh` output and lists it at `http://<FIREBASE_AUTH_EMULATOR_HOST>/emulator/v1/projects/<GOOGLE_CLOUD_PROJECT>/oobCodes`. After verifying, sign in, set up two-step verification with the mobile number, sign in again with the SMS code, and create your shop. Registering (`POST /api/merchants/register`) gives the shop the standard catalog and supplier offers, with no sample customers or invoices, and makes you its owner. Passwords stay in Firebase Authentication; the app database stores only your email, role and shop.

With `PASSWORD_2FA=sms` (the default), password sign-in needs two-step verification: after the password, Firebase sends a 6-digit SMS code to the account's mobile number. The emulator sends no real SMS. It prints each code in the `scripts/local.sh` output and lists them at `http://<FIREBASE_AUTH_EMULATOR_HOST>/emulator/v1/projects/<GOOGLE_CLOUD_PROJECT>/verificationCodes`. `PASSWORD_2FA=off` skips the second step (for a project without billing). A password account without a number is asked to add one before it can use the app. Google sign-in has no extra step; the Google account's own 2-Step Verification applies.

Roles:

- **admin**: the platform admin, above all merchants. Picks a merchant by its merchant ID and can do everything an owner can there. Only the admin edits inventory, switches supplier offers on or off, and manages a merchant's members.
- **owner**: one merchant. Approves plans, records bills, marks them paid, sends alerts, receives goods and starts restocks. Manages their own team on the **Team** tab: sees the members, invites staff by email and revokes pending invites. Only the admin invites another owner.
- **staff**: one merchant. Drafts plans only.

Each merchant has a random, permanent merchant ID such as `merchant_6f1c2a9e-3b4d-4c5e-8f90-1a2b3c4d5e6f`, assigned when the shop is first seeded (existing shops are backfilled once). The admin's requests carry it in the `X-Merchant-Id` header; members always act in their own merchant. Grant access from the command line with:

```sh
python -m server.provision admin someone@example.com
python -m server.provision member merchant_… someone@example.com owner   # or staff
```

The person must have signed in once first. The admin can also add members in the app.

**Email invites.** In the Admin tab, pick a merchant and use **Invite by email** with a role (owner or staff). A shop owner does the same for their own shop on the **Team** tab, for staff only. The server records the invite (`POST /api/merchants/{id}/invites`) and the browser has Firebase Authentication email a sign-in link. Whoever opens the link and signs in with that email joins the merchant with that role straight away (`POST /api/invites/accept`); no approval step. Their email must be verified, which the email link does. Invites expire after 7 days. Inviting the same email again replaces the older invite. The admin sees each invite as pending, accepted, revoked or expired, and can resend or revoke pending ones. People who already have an account join from the "Waiting for access" screen with **Check again**. Someone who is already a member of a merchant cannot accept another invite. Sending sign-in links needs **Email link (passwordless sign-in)** enabled under Authentication > Sign-in method in the Firebase console, and the app domain in its authorized domains. With the emulator, the link is printed in its output and listed at `/emulator/v1/projects/<project>/oobCodes`.

### Gemini locally without Vertex AI

Install `requirements-cloud.txt`, then set a Gemini API key from Google AI Studio together with the model variables you want. Leave `GOOGLE_GENAI_USE_VERTEXAI` unset. The local demo login and SQLite store keep working.

```sh
.venv/bin/python -m pip install -r requirements-cloud.txt
export GOOGLE_API_KEY=your-key PLANNER_MODEL=gemini-model-id LIVE_MODEL=live-model-id CAPTURE_MODEL=gemini-model-id
.venv/bin/python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

On Windows PowerShell, set each variable with `$env:GOOGLE_API_KEY="your-key"` and so on. `GEMINI_API_KEY` works in place of `GOOGLE_API_KEY`. Use model IDs that your key can access. A feature whose model variable is unset stays off, and its endpoint answers 503 with the setting it needs.

## Reference workflow

1. Select **Order stock + collect udhaar**, then **Prepare plan**. You can also type or dictate in English, Hindi or Hinglish. Local voice capture uses the browser’s speech recognition and requires microphone permission and browser support. With Gemini Live configured, the browser streams microphone audio via the authenticated backend.
2. Review 50 one-kilogram rice packets from Supplier B for ₹8,500 (the cheapest quote that arrives by the deadline) and 12 individual reminder previews. Edit quantities, due date, recipients or wording before approval.
3. Select **Approve plan** as the shop owner. Track order and message submission receipts, including skipped or failed actions, under **Orders**. Inventory lists on-hand stock. Submitting a purchase order leaves on-hand stock at its current level until goods are received.

The local interpreter covers the seeded catalog and example command patterns. Unresolved purchase fields appear in an editable clarification form. The Gemini planner supports free-form requests when configured.

## Service boundaries

- `server/intent.py` and `server/agents.py` interpret goals. Gemini agents only propose structured intent. The server independently validates the request and reads business facts.
- `server/workflows.py` handles quotes, owner-approved plan versions, per-customer invoice grouping, action claims, receipts, retry and recovery. It rechecks terms and current balances before submission. Unknown provider results remain visible for reconciliation.
- `server/store.py` supports local SQLite and transactional Firestore. The pilot stores each workflow with its action records and audit history in one document. This limits workflow size to Firestore’s document size limit when using the managed store.
- `server/observability.py` sends logs and workflow audit records to Cloud Logging on Cloud Run. `server/deploy_agent.py` and `server/register_enterprise.py` publish the planner to Agent Engine and Gemini Enterprise.
- `server/main.py` serves the UI, authenticated API, live audio gateway and recovery worker. `/docs` exposes the HTTP contracts. The gateway stores receipts separately from workflow updates to exercise recovery after a crash.

## Google Cloud configuration

The Dockerfile builds the frontend and serves it with FastAPI on Cloud Run as a non-root user. Cloud mode needs a project, Application Default Credentials, Firebase Authentication with email/password sign-in, and a Firestore Native database. The runtime service account needs Firestore, Firebase token revocation checks, Cloud Storage on the invoice bucket, Vertex AI, Cloud Logging, and the Twilio secret. `deploy/setup.sh` grants exactly these.

| Setting | Use |
| --- | --- |
| `AUTH_MODE=firebase`, `STORE=firestore` | Verify Firebase ID tokens: a `role: admin` claim is the platform admin, a `merchant` claim plus the merchant's `members/{uid}` record gives owner or staff. Cloud Run always requires Firebase authentication. Local defaults are `demo` and `sqlite`; `firebase` with `sqlite` is allowed locally. Startup fails on any other value, and on demo auth with `STORE=firestore`, so a typo can never open demo login on live data. With `STORE=sqlite` the demo shops are seeded at startup. |
| `FIREBASE_WEB_CONFIG` | JSON containing the Firebase web app configuration for sign-in. |
| `FIREBASE_AUTH_EMULATOR_HOST` | `host:port` of the Firebase Auth Emulator (must match `firebase.json`). The server and the browser both use it. `provision local-accounts` refuses to run without it. |
| `PASSWORD_2FA=sms\|off` | `sms` (default): password sign-ins need a Firebase SMS second factor. `off`: no second step, for a project without billing. |
| `LOCAL_PASSWORD`, `PORT` | `scripts/local.sh`: password of the emulator test accounts, and the app port. Both required in `.env`; no built-in defaults. |
| `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI=true` | Select the project, Vertex AI region and Vertex AI SDK mode. |
| `GOOGLE_API_KEY` or `GEMINI_API_KEY` | Use the Gemini API instead of Vertex AI, which is handy for local runs. Leave `GOOGLE_GENAI_USE_VERTEXAI` unset. |
| `PLANNER_MODEL` | Set an available Gemini model ID to enable the ADK planner and its typed tools. |
| `AGENT_ENGINE_RESOURCE` | Plan with the deployed Agent Engine resource (`projects/…/reasoningEngines/…`) instead of running the planner inside the API. |
| `LIVE_MODEL` | Set a supported Live audio model to enable server-side Gemini Live sessions with spoken replies. |
| `LIVE_VOICE` | Optional reply voice: a prebuilt voice name, a BCP-47 language code, or both (`hi-IN:Kore`). |
| `LIVE_SILENCE_MS` | Pause length (default 1200 ms) before Gemini Live treats your turn as finished. Raise it if replies start while you are still speaking. |
| `CAPTURE_MODEL` | Gemini model that reads invoice photos. Falls back to `PLANNER_MODEL`. |
| `STORAGE_BUCKET` | Cloud Storage bucket name (no `gs://`) for invoice photos. Local runs store photos under `DATA_DIR/uploads`. Cloud Run refuses photo capture without a bucket. |
| `STAGING_BUCKET` | `gs://` bucket that `server.deploy_agent` stages the Agent Engine package in. |
| `CLOUD_LOGGING=1` | Send logs, including the `vyapaar.audit` workflow audit records, to Cloud Logging outside Cloud Run. Cloud Run (`K_SERVICE`) enables this automatically. |
| `LOG_LEVEL` | Local log level when Cloud Logging is off (default `WARNING`; `INFO` shows audit records). |
| `SMS_MODE=demo\|twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` or `TWILIO_MESSAGING_SERVICE_SID` | Channel for customer reminders: `demo` (simulated, nobody is contacted) or `twilio` (real SMS; customers without a mobile number are left out of the plan). On Cloud Run the auth token comes from Secret Manager. |
| `GEMINI_ENTERPRISE_APP_ID`, `GEMINI_ENTERPRISE_LOCATION` | Gemini Enterprise app, and its multi-region (`global` by default, or `us`/`eu`), for `server.register_enterprise`. |
| `DATA_DIR` | Local SQLite database, session key and photo folder (default `.data`). |

Each workflow event (created, edited, approved, each action result, finished) is also written as a structured record to the `vyapaar.audit` logger. The record has the fields `shop`, `flow`, `seq`, `actor`, `message` and `at`. On Cloud Run, filter for it in Logs Explorer with `jsonPayload.shop="sharma"` or `jsonPayload.flow="FLOW_ID"`. Records are emitted inside the workflow transaction, so a Firestore retry can repeat one; `shop`, `flow` and `seq` together identify the event.

## Google Cloud deployment

The scripts in `deploy/` are idempotent and read `PROJECT_ID`, `REGION` (default `asia-south1`) and `SERVICE` (default `vyapaar`). `GOOGLE_CLOUD_LOCATION` (default `us-central1`) is the Vertex AI region. Pick one where your Gemini, Live and Agent Engine models are available. You need `gcloud` signed in as a project owner (`gcloud auth login` and `gcloud auth application-default login`), Node.js for the Firebase CLI, and Python 3.12 with `requirements-cloud.txt`. Run the scripts with bash on macOS, Linux, WSL or Cloud Shell.

1. **Set up the project.** This enables the APIs and links Firebase. It creates the Firestore Native database and deploys `firestore.rules`, which deny all client access because the server uses the Admin SDK, plus `firestore.indexes.json`, the `flows.status` collection-group index for recovery. It also creates the private invoice and staging buckets, the Artifact Registry repository, and the least-privilege runtime and build service accounts. If `TWILIO_AUTH_TOKEN` is set, it stores the token in Secret Manager.

   ```sh
   export PROJECT_ID=my-project
   TWILIO_AUTH_TOKEN=optional-token deploy/setup.sh
   ```

   In the Firebase console, enable **Authentication > Email/Password** and **Google**, register a web app, and copy its config into `FIREBASE_WEB_CONFIG`. Two-step verification needs Firebase Authentication with Identity Platform and SMS multi-factor: upgrade under **Authentication > Settings** before running the script, which then enables SMS multi-factor through the Identity Toolkit admin API (and stops with instructions if the upgrade is missing).

2. **Deploy the planner to Agent Engine.** It prints the `AGENT_ENGINE_RESOURCE`.

   ```sh
   export GOOGLE_CLOUD_PROJECT=$PROJECT_ID GOOGLE_CLOUD_LOCATION=us-central1 PLANNER_MODEL=gemini-model-id
   STAGING_BUCKET=gs://$PROJECT_ID-vyapaar-staging .venv/bin/python -m server.deploy_agent
   ```

3. **Build and deploy the service.** Cloud Build builds the image and `gcloud run deploy` releases it. The service runs with one minimum instance and CPU always allocated so the recovery loop keeps running, and with session affinity and a 60-minute request timeout for the `/api/voice` WebSocket. Unset model variables leave those features off. For Twilio, add `SMS_MODE=twilio TWILIO_ACCOUNT_SID=… TWILIO_FROM_NUMBER=…`. The script also adds the Cloud Run domain to the Firebase authorized domains.

   ```sh
   export FIREBASE_WEB_CONFIG='{"apiKey":"…","authDomain":"…","projectId":"…","appId":"…"}'
   export AGENT_ENGINE_RESOURCE=projects/…/reasoningEngines/… LIVE_MODEL=live-model-id CAPTURE_MODEL=gemini-model-id
   deploy/deploy.sh
   ```

4. **Provision users.** Each person signs in once, then you grant access. Every run loads the sample shops if missing and prints their merchant IDs. Make yourself the admin first; the admin can then add members in the app, or use `member`. Users sign in again to receive the new claim. Use `staff` for a draft-only account.

   ```sh
   GOOGLE_CLOUD_PROJECT=$PROJECT_ID .venv/bin/python -m server.provision admin you@example.com
   GOOGLE_CLOUD_PROJECT=$PROJECT_ID .venv/bin/python -m server.provision member merchant_… owner@example.com owner
   ```

5. **Register in Gemini Enterprise (optional).** This adds the Agent Engine planner to a Gemini Enterprise app as an agent. You need the Gemini Enterprise Admin role. Re-running it reports the existing agent.

   ```sh
   GEMINI_ENTERPRISE_APP_ID=my-app .venv/bin/python -m server.register_enterprise
   ```

On Windows, run steps 1 and 3 in WSL or Cloud Shell, and use `.venv/Scripts/python` for the Python steps. Supplier adapters stay mocked in the cloud demo.

## Verification

```powershell
.venv/Scripts/python -m pip install -r requirements-test.txt
.venv/Scripts/python -m unittest discover -s tests -v
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:e2e
```

On macOS or Linux:

```sh
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m unittest discover -s tests -v
npm --prefix frontend run build
npm --prefix frontend run test:e2e
```

Browser tests use installed Chrome. Set `BROWSER_CHANNEL=msedge` for Edge. They start a separate API on port 8021 (override with `E2E_PORT`) with an isolated temporary database. Backend tests cover multilingual intent, ambiguous packs, deadline rejection, changed quotes, stale approvals, shop and role isolation, concurrent restart, partial retry, and invoice settlement.
