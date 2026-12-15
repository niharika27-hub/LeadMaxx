# Authentication and role permissions

| Principal | Access |
|---|---|
| CRO | All leads, reports, planner, exports, scoreboard, CRM approval and sync, learning candidates |
| Marketing Ops | File preview and import, export, lead directory, attribution, insights, source status and scoreboard |
| Sales Rep | Assigned leads and export, own activity, request push for a qualified assigned contact |
| Analyst agent | Minimized leads, aggregate reports, forecasts and published learning snapshots |
| Sales agent | Minimized assigned leads, own per-day activity, request push for qualified assigned contacts |

Human sessions use HTTP-only, same-site cookies and expire. Local and persistent deployments store a digest of each session and revoke it on sign-out. Vercel signs its two-hour session cookie with SESSION_SECRET so it can validate sessions across disposable instances. Vercel sign-out removes the browser cookie. Rotate that secret to invalidate all outstanding Vercel sessions.

Agents use a separate bearer key. Set AGENT_KEY for analyst reads and SALES_AGENT_KEY only when enabling agent writes. Rotate or remove a key to revoke it. Local stdio MCP submits each request to the same REST policy checks. No remote MCP OAuth endpoint is deployed. Use HTTPS for remote REST requests.

Only CRO approval can invoke an outbound CRM write. Credentials belong in private environment settings. Share temporary evaluator credentials through the assessment submission form. Keep the demo isolated and synthetic.
