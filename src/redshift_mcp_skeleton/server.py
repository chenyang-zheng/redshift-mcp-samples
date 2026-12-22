"""MCP server (stdio) for read-only data retrieval: puts the pieces together.

    core/      the tool contract and what happens around every call
    redshift/  optional building blocks to get data out of Amazon Redshift
    tools/     toolsets; REDSHIFT_MCP_TOOLSETS picks the ones this process serves

To add a tool, write a function with @tool in a module under tools/ and list
it in that module's TOOLS. To add a toolset, add a module and name it in
TOOLSETS below. There is deliberately no tool that writes, refreshes or
administers anything; keep those operations out of a model's reach.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Mapping

from mcp.server.mcpserver import MCPServer

from .core import ConventionError, SetupRequired, env_identity, register
from .redshift import translate_aws_error
from .tools import examples, explore

SERVER_NAME = "redshift-mcp-skeleton"
ENV_TOOLSETS = "REDSHIFT_MCP_TOOLSETS"

TOOLSETS = {"explore": explore, "examples": examples}
DEFAULT_TOOLSETS = ("explore",)

# The model reads the instructions once per session. This first part is about
# the framework and rarely changes.
ABOUT = """\
Read-only access to data in Amazon Redshift.

Results: every table-shaped result has columns, rows, row_count and truncated (plus total_rows
when truncated). It may carry as_of (how current the data is) and notes (definitions and caveats);
pass both on to the user. next_cursor means there is another page: it is for programs that need
every row. To answer a question, aggregate instead of paging.

Failures start with a category that tells you what to do:
- invalid_input: correct the arguments and call again.
- not_allowed: the current user may not see this; tell them, do not retry.
- try_again_later: wait briefly, then retry.
- setup_required: tell the user what has to be fixed on the server.
- internal: tell the user the reference id.
"""

# This part is where you teach the model about YOUR data: which schema to
# read, how measures aggregate, what dimension values look like. The example
# rules below describe a service-order data mart built on pre-aggregated
# materialized views (see examples/sql); replace them.
DATA_RULES = """\
Rules of the data (example - replace with the rules of your own data):
- Read the pre-aggregated views in schema `mart`. Detail tables are not exposed.
- Measures are additive sums and counts. Compute ratios as SUM(numerator) / SUM(denominator)
  (e.g. SLA rate = SUM(sla_met_cnt) / SUM(order_cnt)); never average a ratio.
- Dimension values are Chinese (e.g. region '华东', modality 'CT', order_type '故障维修').
"""


def enabled_toolsets(env: Mapping[str, str] | None = None) -> list[str]:
    env = os.environ if env is None else env
    raw = (env.get(ENV_TOOLSETS) or "").strip()
    names = [n.strip() for n in raw.split(",") if n.strip()] if raw else list(DEFAULT_TOOLSETS)
    unknown = sorted(set(names) - set(TOOLSETS))
    if unknown:
        raise SetupRequired(f"{ENV_TOOLSETS} names unknown toolset(s) {unknown}. Available: {sorted(TOOLSETS)}")
    return list(dict.fromkeys(names))


def instructions(toolsets: list[str]) -> str:
    return "\n".join([ABOUT, *(TOOLSETS[name].INSTRUCTIONS for name in toolsets), DATA_RULES])


def build(env: Mapping[str, str] | None = None) -> MCPServer:
    """The server for the toolsets and the caller identity this environment configures."""
    toolsets = enabled_toolsets(env)
    mcp = MCPServer(SERVER_NAME, instructions=instructions(toolsets), log_level="WARNING")
    register(
        mcp,
        [fn for module in TOOLSETS.values() for fn in module.TOOLS],
        toolsets=toolsets,
        identity=env_identity(env),
        translators=[translate_aws_error],
    )
    return mcp


def main() -> None:
    # stdout carries the MCP protocol, so logs (and audit records) go to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        mcp = build()
    except (SetupRequired, ConventionError) as e:
        sys.exit(f"{SERVER_NAME}: {e}")
    mcp.run()


if __name__ == "__main__":
    main()
