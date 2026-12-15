import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    target = Path(__file__).with_name("server.py")
    env = {key: os.environ[key] for key in ("LEADMAXX_URL", "LEADMAXX_AGENT_KEY") if key in os.environ}
    async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(target)], env=env)) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = [tool.name for tool in (await session.list_tools()).tools]
            expected = {"get_leads", "attribution_report", "what_if", "push_to_crm"}
            assert expected <= set(tools), tools
            for name, args in [
                ("get_leads", {"limit": 2}),
                ("attribution_report", {"model": "last"}),
                ("what_if", {"channel": "linkedin", "additional_inr": 1000000}),
            ]:
                result = await session.call_tool(name, args)
                assert not result.isError, result.content
                print(f"PASS {name}")
            denied = await session.call_tool("push_to_crm", {"lead_id": 1, "idempotency_key": "read-only-smoke"})
            assert denied.isError and "403" in str(denied.content), denied.content
            print("PASS read-only agent CRM write denied")


if __name__ == "__main__":
    asyncio.run(main())
