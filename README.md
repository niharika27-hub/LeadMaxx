# LeadMaxx

LeadMaxx gives a B2B chief revenue officer a single view of campaign spend, lead quality, pipeline and won revenue. The Aster Industrial demo uses synthetic sample data, INR and the Asia/Kolkata reporting timezone.

**Stack:** Python, FastAPI, SQLite, OpenPyXL, browser JavaScript, and the official Model Context Protocol Python SDK. The prompt dashboard uses a bounded, rule-based interpreter.

## Quick start

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open [the dashboard](http://127.0.0.1:8000) or [interactive API docs](http://127.0.0.1:8000/docs). The first startup applies the schema and seeds a reproducible set of fictional campaigns and deals. You can also run `py -m backend.seed` explicitly. Local-only defaults are `cro-local-demo`, `ops-local-demo`, and `rep-local-demo` for their corresponding sign-in options. The local analyst key is `analyst-local-demo`. Hosted mode rejects these defaults and requires separate credentials provisioned through private environment settings.

### Work through the demo

1. Sign in as Marketing Ops. Under Data imports, preview and import [demo-leads.csv](sample-data/demo-leads.csv), then upload [offline-spend.xlsx](sample-data/offline-spend.xlsx) as campaign spend. Repeating an import leaves unique source events unchanged.
2. Open Unified leads and use Next page if necessary. The imported Anita Mehta lead has three source events.
3. Sign in as CRO. Compare attribution models, then ask “Show cost per good lead by industry for last quarter” or “Show won revenue by campaign for last 90 days using first-touch.”
4. Open Investment planner and model ₹10 lakh in additional LinkedIn spend. Compare sensitivities, spend cohorts and the allocation suggestion.
5. Queue a qualified lead and inspect the CRM & learning page. A CRM write requires approval and configured, verified test-portal credentials.

### Agent JSON and MCP

```powershell
curl.exe -H "Authorization: Bearer analyst-local-demo" "http://127.0.0.1:8000/v1/leads?limit=2"
curl.exe -H "Authorization: Bearer analyst-local-demo" "http://127.0.0.1:8000/v1/reports/attribution?model=linear"
.\.venv\Scripts\python.exe -m pip install -r mcp-server/requirements.txt
$env:LEADMAXX_URL = "http://127.0.0.1:8000"
$env:LEADMAXX_AGENT_KEY = "analyst-local-demo"
.\.venv\Scripts\python.exe mcp-server/smoke.py
```

Copy [mcp.json](mcp-server/mcp.json) into your client configuration and replace the path, URL, and key placeholder. The server runs as a local stdio subprocess. Point it to the hosted API once the API is deployed. Do not commit a populated client configuration.

### Deploy

The dashboard and agent API run on the same origin. Set `LEADMAXX_ENV=production`, distinct `CRO_PASSWORD`, `OPS_PASSWORD`, and `AGENT_KEY` values of at least 16 characters, and optionally `REP_PASSWORD` and `SALES_AGENT_KEY`. For Vercel set `SESSION_SECRET` of at least 32 characters, select the FastAPI preset, and use the repository root. Vercel runs with instance-local SQLite, so changes can reset or differ between instances. The Dockerfile supports durable deployments. Mount a writable volume and set `LEADMAXX_DB` to a path on it.

For a durable HubSpot test integration, configure `HUBSPOT_TEST_TOKEN` and `HUBSPOT_TEST_PORTAL_ID`, add contact properties for score and reason, and map one local deal to a remote test deal. The provider verifies the specified portal before writes. See [.env.example](.env.example). CRM is disabled on the Vercel ephemeral database.

Hosted dashboard and JSON URLs are pending deployment verification. MCP uses the local client configuration. The [captioned demo video](https://github.com/niharika27-hub/LeadMaxx/releases/tag/assessment-demo) shows the verified local workflows.

### Engineering notes

- [Architecture](docs/architecture.md)
- [Auth and role matrix](docs/auth-rbac.md)
- [Attribution, scoring, and worked example](docs/attribution-scoring.md)
- [Demo walkthrough](docs/demo.md)
- [Generated learning snapshot](docs/skill.md)

Run the workflow tests with `python -m pip install pytest` and `python -m pytest -q`. Tests cover import preview and retry, scoped export, Excel parsing, attribution totals, prompt parity, forecasting, authorization, simulated CRM approval and skill generation.

File connectors use synthetic samples. The bounded prompt layer recognizes supported reporting phrases. Outcome learning generates a candidate snapshot and a reusable skill, with activation pending temporal validation. The repository does not claim an end-to-end external integration until a test portal record and outcome are verified.
