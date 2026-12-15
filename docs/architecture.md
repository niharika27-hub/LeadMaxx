# LeadMaxx architecture

```mermaid
flowchart LR
  F[Five sample adapters and CSV / XLSX uploads] --> I[Validated file import]
  I --> D[(SQLite contacts, touchpoints, deals, spend and audit)]
  B[HubSpot test portal] <-->|Approved contact push and mapped deal outcome| C[CRM adapter]
  C --> D
  D --> S[Shared reporting, scoring, planner and learning]
  W[Human dashboard] --> A[FastAPI roles and request validation]
  M[Local stdio MCP client] --> A
  J[Agent HTTP client] --> A
  A --> S
  A --> C
```

Local and container deployments use a SQLite file that can be placed on a persistent volume. Vercel offers a synthetic demo using instance-local temporary storage. Data can reset or differ between Vercel instances. Use a durable container or migrate storage before enabling CRM outbound actions.
