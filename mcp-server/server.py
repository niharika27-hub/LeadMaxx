import os
from typing import Literal

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

mcp = FastMCP("LeadMaxx")


async def request(method, path, *, params=None, body=None):
    base = os.getenv("LEADMAXX_URL", "http://127.0.0.1:8000").rstrip("/")
    url = httpx.URL(base)
    if (url.scheme != "https" and (url.scheme != "http" or url.host not in {"127.0.0.1", "localhost", "::1"})):
        raise ToolError("Use HTTPS or a loopback development URL.")
    key = os.getenv("LEADMAXX_AGENT_KEY")
    if not key:
        raise ToolError("Set LEADMAXX_AGENT_KEY in the MCP client environment.")
    try:
        async with httpx.AsyncClient(base_url=base, timeout=10,
                                     headers={"Authorization": f"Bearer {key}"}) as client:
            result = await client.request(method, "/v1"+path, params=params, json=body)
        if result.is_error:
            detail = result.json().get("detail")
            raise ToolError(f"LeadMaxx HTTP {result.status_code}: " +
                            (detail if isinstance(detail, str) else "Invalid or unavailable request."))
        return result.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError("LeadMaxx API could not be reached or returned an invalid response.") from exc


@mcp.tool()
async def get_leads(cursor: int = 0, limit: int = 10) -> dict:
    """Read authorized lead records and scores using cursor pagination."""
    return await request("GET", "/leads", params={"cursor": cursor, "limit": limit})


@mcp.tool()
async def attribution_report(model: Literal["first", "last", "linear"] = "linear",
                             period: Literal["all", "last_quarter", "last_90_days"] = "all") -> dict:
    """Get campaign spend and attributed won revenue grouped by channel."""
    return await request("GET", "/reports/attribution", params={"model": model, "period": period})


@mcp.tool()
async def what_if(channel: Literal["meta", "google", "linkedin", "website", "offline"],
                  additional_inr: int) -> dict:
    """Estimate expected leads, deals and booked revenue from more spend."""
    return await request("POST", "/planner/what-if", body={"channel": channel, "additional_inr": additional_inr})


@mcp.tool()
async def push_to_crm(lead_id: int, idempotency_key: str) -> dict:
    """Request CRO approval for a qualified, assigned lead. Requires a sales identity."""
    return await request("POST", "/crm/push-requests",
                         body={"lead_id": lead_id, "idempotency_key": idempotency_key})


@mcp.tool()
async def get_learned_skills() -> dict:
    """Read the latest evidence-backed learning candidate."""
    return await request("GET", "/learning/skills")


@mcp.tool()
async def submit_daily_update(day: str, meetings: int, evidence: str, cost_minor: int | None = None) -> dict:
    """Submit an activity report as the authenticated sales agent."""
    return await request("PUT", "/sales/activity", body={
        "day": day, "meetings": meetings, "evidence": evidence, "cost_minor": cost_minor,
    })


if __name__ == "__main__":
    mcp.run(transport="stdio")
