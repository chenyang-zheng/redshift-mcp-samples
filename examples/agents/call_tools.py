"""Call the server's tools from a plain MCP client. No model involved.

This is what any MCP client does under the hood: start the server, read its
instructions, list the tools it offers, call them with JSON arguments.

    uv run python examples/agents/call_tools.py                                    # toolset `explore`
    uv run python examples/agents/call_tools.py --toolsets examples --caller u_east
    uv run python examples/agents/call_tools.py --toolsets explore,examples --list  # only show what can be called
    uv run python examples/agents/call_tools.py --call query '{"sql": "SELECT 1 AS one"}'

Needs the REDSHIFT_MCP_* connection variables in the environment (see the
README at the top of the repository). `--list` works without them.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]
CATEGORY = re.compile(r"\b(invalid_input|not_allowed|try_again_later|setup_required|internal): ")


def server(toolsets: str, caller: str | None) -> StdioServerParameters:
    """How an MCP client starts this server: a command plus environment variables.

    Which tools exist and on whose behalf they answer is decided here, by
    whoever configures the server. A model can change neither.
    """
    env = dict(os.environ, REDSHIFT_MCP_TOOLSETS=toolsets)
    env.pop("REDSHIFT_MCP_CALLER_ID", None)
    if caller:
        env["REDSHIFT_MCP_CALLER_ID"] = caller
    return StdioServerParameters(command="uv", args=["run", "--directory", str(ROOT), "redshift-mcp-skeleton"], env=env)


def field(obj, *names):
    """Read a field under whichever spelling this MCP SDK version uses."""
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    raise AttributeError(names)


def show_tool(tool) -> None:
    schema = field(tool, "input_schema", "inputSchema")
    required = set(schema.get("required", []))
    print(f"\n  {tool.name}")
    print(f"    {(tool.description or '').strip().splitlines()[0]}")
    for name, spec in schema.get("properties", {}).items():
        kind = spec.get("type") or "/".join(s.get("type", "?") for s in spec.get("anyOf", []))
        notes = []
        if "enum" in spec:
            notes.append("one of " + ", ".join(map(str, spec["enum"])))
        if "pattern" in spec:
            notes.append(f"pattern {spec['pattern']}")
        if "minimum" in spec or "maximum" in spec:
            notes.append(f"{spec.get('minimum', '')}..{spec.get('maximum', '')}")
        notes.append("required" if name in required else f"default {spec.get('default')!r}")
        print(f"      {name}: {kind}  ({'; '.join(notes)})")


async def call(session: ClientSession, name: str, arguments: dict):
    """Call one tool and print what came back. Returns the data, or None on failure."""
    print(f"\n> {name} {json.dumps(arguments, ensure_ascii=False)}")
    result = await session.call_tool(name, arguments)
    text = " ".join(c.text for c in result.content if hasattr(c, "text"))
    if field(result, "is_error", "isError"):
        # The text starts with a category that says what to do next.
        category = CATEGORY.search(text)
        print(f"  FAILED [{category.group(1) if category else 'rejected by the schema'}] {text[:300]}")
        return None
    structured = field(result, "structured_content", "structuredContent")
    data = structured.get("result", structured) if structured is not None else json.loads(text)
    if "rows" in data:  # the standard table-shaped result
        print(f"  columns: {data['columns']}")
        for row in data["rows"][:5]:
            print(f"  {row}")
        more = f" of {data['total_rows']}" if data["truncated"] else ""
        print(f"  ({data['row_count']}{more} rows" + (", truncated)" if data["truncated"] else ")"))
        if "as_of" in data:
            print(f"  as_of: {data['as_of']}")
        for note in data.get("notes", []):
            print(f"  note: {note}")
    else:
        print("  " + json.dumps(data, ensure_ascii=False)[:600])
    return data


async def demo_explore(session: ClientSession) -> None:
    listing = await call(session, "list_tables", {})
    if listing and listing["tables"]:
        first = listing["tables"][0]
        table = f"{first['table_schema']}.{first['table_name']}"
        await call(session, "describe_table", {"name": table})
        await call(session, "query", {"sql": f"SELECT COUNT(*) AS row_count FROM {table}"})
    await call(session, "query", {"sql": "SELECT 1 AS n UNION ALL SELECT 2 UNION ALL SELECT 3", "max_rows": 2})
    # A write never reaches the database.
    await call(session, "query", {"sql": "DELETE FROM some_table"})


async def demo_examples(session: ClientSession) -> None:
    await call(session, "region_monthly_trend", {"region": "华东", "start_month": "2026-01", "end_month": "2026-03"})
    # A value outside the enum is rejected before the tool runs.
    await call(session, "region_monthly_trend", {"region": "火星", "start_month": "2026-01", "end_month": "2026-03"})
    # Answers for the caller the server was started with; refuses when there is none.
    await call(session, "top_customers_by_cost", {"top_n": 3})


DEMOS = {"explore": demo_explore, "examples": demo_examples}


async def main(args: argparse.Namespace) -> None:
    with open(os.devnull, "w") as quiet:  # the server writes its audit records to stderr
        async with stdio_client(server(args.toolsets, args.caller), errlog=quiet) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                print(f"server: {field(init, 'server_info', 'serverInfo').name}"
                      f"   toolsets: {args.toolsets}   caller: {args.caller or '(none)'}")
                print("\ninstructions the server gives to a model:")
                print("  " + (init.instructions or "").strip().replace("\n", "\n  "))

                tools = (await session.list_tools()).tools
                print(f"\n{len(tools)} tool(s) can be called:")
                for tool in tools:
                    show_tool(tool)
                if args.list:
                    return

                if args.call:
                    await call(session, args.call[0], json.loads(args.call[1]))
                    return
                for toolset in args.toolsets.split(","):
                    await DEMOS[toolset.strip()](session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--toolsets", default="explore", help="comma-separated toolsets to serve: explore, examples")
    parser.add_argument("--caller", help="user the server answers on behalf of (sets REDSHIFT_MCP_CALLER_ID)")
    parser.add_argument("--list", action="store_true", help="only show the instructions and the tools")
    parser.add_argument("--call", nargs=2, metavar=("TOOL", "JSON"), help="call one tool with these JSON arguments")
    asyncio.run(main(parser.parse_args()))
