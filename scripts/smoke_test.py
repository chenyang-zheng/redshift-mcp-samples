"""End-to-end smoke test of the MCP server against a real Redshift.

    uv run python scripts/smoke_test.py              # toolset `explore`; needs the REDSHIFT_MCP_* connection variables
    uv run python scripts/smoke_test.py --examples   # also toolset `examples`; needs the objects of examples/sql
                                                     # (marts, and security/10..40 with its three sample users)

Starts the server over stdio the way an MCP host would, calls every tool, and
checks that writes, bad arguments and callers without entitlement are
refused. It only reads, so it is safe to run against any environment. Exits
non-zero on the first failed expectation.
"""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
SERVER = "redshift-mcp-skeleton"
EXPLORE_TOOLS = {"list_tables", "describe_table", "query", "fetch_page"}
EXAMPLE_TOOLS = {"region_monthly_trend", "top_customers_by_cost"}


def attr(obj, *names):
    """Read a field under whichever spelling this MCP SDK version uses."""
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    raise AttributeError(names)


def text(res) -> str:
    return " ".join(c.text for c in res.content if hasattr(c, "text"))


def is_error(res) -> bool:
    return bool(attr(res, "is_error", "isError"))


def data(res):
    """Tool result as Python data, whichever way the SDK delivered it."""
    structured = attr(res, "structured_content", "structuredContent")
    if structured is not None:
        return structured.get("result", structured)
    return json.loads(text(res))


def check(condition: bool, label: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + label)
    if not condition:
        # Leave at once, without the stack trace that unwinding the async
        # client would print; the server exits when its stdin closes.
        sys.stdout.flush()
        os._exit(1)


@asynccontextmanager
async def serve(toolsets: str, caller_id: str | None = None):
    """A server process configured like an MCP host would configure it, and a session with it."""
    env = dict(os.environ, REDSHIFT_MCP_TOOLSETS=toolsets, REDSHIFT_MCP_MAX_ROWS="2500")
    env.pop("REDSHIFT_MCP_CALLER_ID", None)
    if caller_id:
        env["REDSHIFT_MCP_CALLER_ID"] = caller_id
    params = StdioServerParameters(command="uv", args=["run", "--directory", str(ROOT), SERVER], env=env)
    with open(os.devnull, "w") as quiet:  # the server's audit records go to stderr; keep this output readable
        async with stdio_client(params, errlog=quiet) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                name = attr(init, "server_info", "serverInfo").name
                yield session, name, init.instructions or ""


async def explore() -> None:
    print("toolset explore")
    async with serve("explore") as (session, name, instructions):
        check(name == SERVER and bool(instructions), f"handshake with server {name!r}, instructions present")

        tools = {t.name: t for t in (await session.list_tools()).tools}
        check(set(tools) == EXPLORE_TOOLS, f"tools: {sorted(tools)}")
        hints = [attr(t.annotations, "read_only_hint", "readOnlyHint") for t in tools.values()]
        check(all(hints), "every tool is annotated read-only")

        res = await session.call_tool("query", {"sql": "SELECT 1 AS one, 'x' AS letter"})
        check(not is_error(res), "query reaches Redshift" + ("" if not is_error(res) else f": {text(res)}"))
        q = data(res)
        check(q["columns"] == ["one", "letter"] and q["rows"] == [[1, "x"]] and not q["truncated"], f"query -> {q['rows']}")

        res = await session.call_tool("query", {"sql": "SELECT 1 AS n UNION ALL SELECT 2 UNION ALL SELECT 3", "max_rows": 2})
        q = data(res)
        check(q["row_count"] == 2 and q["truncated"] and q["total_rows"] == 3, "max_rows truncates and says so (2 of 3)")

        res = await session.call_tool("query", {
            "sql": "SELECT row_number() OVER (ORDER BY a.oid, b.oid) AS n FROM pg_class a, pg_class b ORDER BY 1 LIMIT 3000",
            "max_rows": 3000,
        })
        numbers = []
        while True:
            check(not is_error(res), "page arrives" + ("" if not is_error(res) else f": {text(res)}"))
            q = data(res)
            numbers += [row[0] for row in q["rows"]]
            if "next_cursor" not in q:
                break
            res = await session.call_tool("fetch_page", {"cursor": q["next_cursor"]})
        check(numbers == list(range(1, 2501)) and q["truncated"], "paging delivers rows 1..2500 once each and stops at the server's limit")

        res = await session.call_tool("list_tables", {})
        check(not is_error(res), "list_tables succeeds" + ("" if not is_error(res) else f": {text(res)}"))
        tables = data(res)["tables"]
        print(f"       {len(tables)} readable table(s)/view(s): "
              + ", ".join(f"{t['table_schema']}.{t['table_name']}" for t in tables[:8]) + (" ..." if len(tables) > 8 else ""))

        if tables:
            table = f"{tables[0]['table_schema']}.{tables[0]['table_name']}"
            res = await session.call_tool("describe_table", {"name": table})
            check(not is_error(res), f"describe_table {table}" + ("" if not is_error(res) else f": {text(res)}"))
            d = data(res)
            check(len(d["columns"]) > 0 and len(d["sample"]) <= 3, f"  -> {len(d['columns'])} columns, {len(d['sample'])} sample rows")
            res = await session.call_tool("list_tables", {"schema": tables[0]["table_schema"]})
            same_schema = {t["table_schema"] for t in data(res)["tables"]}
            check(same_schema == {tables[0]["table_schema"]}, f"list_tables(schema) filters to {sorted(same_schema)}")
        else:
            print("       (no readable tables: grant the database user SELECT on a schema, see examples/sql/grants_reader.sql)")

        refusals = [
            ("write is refused", "query", {"sql": "DROP TABLE some_table"}, "invalid_input: Only SELECT"),
            ("SELECT ... INTO is refused", "query", {"sql": "SELECT 1 INTO some_table"}, "INTO"),
            ("two statements are refused", "query", {"sql": "SELECT 1; SELECT 2"}, "Exactly one statement"),
            ("session change is refused", "query", {"sql": "SET search_path TO public"}, "Only SELECT"),
            ("a SQL error comes back for the model to correct", "query", {"sql": "SELECT no_such_column FROM pg_namespace"}, "invalid_input:"),
            ("describe_table takes a plain name only", "describe_table", {"name": "t; DROP TABLE x"}, "Not a valid table name"),
            ("list_tables takes a plain schema name only", "list_tables", {"schema": "x' OR '1'='1"}, "Not a valid schema name"),
        ]
        for label, tool, args, expect in refusals:
            res = await session.call_tool(tool, args)
            check(is_error(res) and expect in text(res), f"{label}: {text(res)[:100]}")


async def examples() -> None:
    print("\ntoolset explore: example queries")
    async with serve("explore") as (session, _, _):
        for path in sorted((ROOT / "examples" / "sql" / "queries").glob("*.sql")):
            res = await session.call_tool("query", {"sql": path.read_text(), "max_rows": 3})
            check(not is_error(res), f"example {path.name}" + (f" -> {data(res)['rows'][:1]}" if not is_error(res) else f": {text(res)}"))

    print("\ntoolset examples, no caller configured")
    async with serve("examples") as (session, _, _):
        tools = {t.name: t for t in (await session.list_tools()).tools}
        check(set(tools) == EXAMPLE_TOOLS, f"tools: {sorted(tools)} (no free-form SQL tool)")
        schema = attr(tools["top_customers_by_cost"], "input_schema", "inputSchema")
        check(list(schema["properties"]) == ["top_n"], "top_customers_by_cost shows the model no caller parameter")

        res = await session.call_tool("region_monthly_trend", {"region": "华东", "start_month": "2026-01", "end_month": "2026-03"})
        check(not is_error(res), "region_monthly_trend (same for every caller)" + ("" if not is_error(res) else f": {text(res)}"))
        r = data(res)
        check(r["columns"][0] == "month" and 1 <= r["row_count"] <= 3 and not r["truncated"], f"  -> {r['rows'][:1]}")
        check(bool(r.get("as_of")) and bool(r.get("notes")), f"  -> carries as_of {r.get('as_of')!r} and {len(r.get('notes', []))} note(s)")

        res = await session.call_tool("region_monthly_trend", {"region": "火星", "start_month": "2026-01", "end_month": "2026-03"})
        check(is_error(res) and "Input should be" in text(res), "an unknown region is rejected by the schema")
        res = await session.call_tool("region_monthly_trend", {"region": "华东", "start_month": "2026-05", "end_month": "2026-01"})
        check(is_error(res) and "invalid_input:" in text(res), f"a reversed range is rejected: {text(res)[:80]}")

        res = await session.call_tool("top_customers_by_cost", {"top_n": 5})
        check(is_error(res) and "not_allowed:" in text(res), f"per-user tool refuses without a caller: {text(res)[:90]}")

    # The three users of examples/sql/security/10_schema_and_scope.sql, plus one the mapping table does not know.
    expectations = [("u_east", {"华东"}), ("u_south", {"华南"}), ("u_multi", {"华东", "华北"}), ("u_unknown", set())]
    for user, regions in expectations:
        print(f"\ntoolset examples, caller {user}")
        async with serve("examples", caller_id=user) as (session, _, _):
            res = await session.call_tool("top_customers_by_cost", {"top_n": 100})
            check(not is_error(res), "top_customers_by_cost" + ("" if not is_error(res) else f": {text(res)}"))
            r = data(res)
            seen = {row[r["columns"].index("region")] for row in r["rows"]}
            check(seen == regions, f"sees only its own regions: {sorted(seen) or 'no rows'} ({r['row_count']} rows)")
            if r["rows"]:
                names = [row[r["columns"].index("customer_name")] for row in r["rows"]]
                check(all(n.endswith("***") for n in names), f"customer names are masked: {names[0]}")
                ranks = [row[0] for row in r["rows"]]
                check(ranks == list(range(1, len(ranks) + 1)), "ranked 1..N within what the caller may see")


async def main(run_examples: bool) -> None:
    await explore()
    if run_examples:
        await examples()
    print("\nSmoke test passed.")


if __name__ == "__main__":
    asyncio.run(main("--examples" in sys.argv[1:]))
