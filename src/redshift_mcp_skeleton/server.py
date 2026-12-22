"""MCP server (stdio) for read-only data retrieval: puts the pieces together.

    core/      the tool contract and what happens around every call
    redshift/  optional building blocks to get data out of Amazon Redshift
    tools/     toolsets; REDSHIFT_MCP_TOOLSETS picks the ones this process serves

To serve your own tools, leave this file alone and write an entry point that
calls `main` with the parts you want to replace (see build):

    from redshift_mcp_skeleton import server
    import sales                      # a module with TOOLS and INSTRUCTIONS

    server.main(toolsets={"sales": sales}, data_rules="Amounts are in EUR.")

There is deliberately no tool that writes, refreshes or
administers anything; keep those operations out of a model's reach.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

from mcp.server.mcpserver import MCPServer

from .core import Before, ConventionError, Identity, SetupRequired, Translator, env_identity, register, spec_of
from .redshift import translate_aws_error
from .tools import examples, explore

SERVER_NAME = "redshift-mcp-skeleton"
ENV_TOOLSETS = "REDSHIFT_MCP_TOOLSETS"


class Toolset(Protocol):
    """A module (or any object) with these two names."""

    TOOLS: Sequence[Callable[..., Any]]  # functions declared with @tool
    INSTRUCTIONS: str  # what the model should know to use them


TOOLSETS: Mapping[str, Toolset] = {"explore": explore, "examples": examples}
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


def enabled_toolsets(env: Mapping[str, str], toolsets: Mapping[str, Toolset], default: Iterable[str]) -> list[str]:
    raw = (env.get(ENV_TOOLSETS) or "").strip()
    names = [n.strip() for n in raw.split(",") if n.strip()] if raw else list(default)
    unknown = sorted(set(names) - set(toolsets))
    if unknown:
        raise SetupRequired(f"{ENV_TOOLSETS} names unknown toolset(s) {unknown}. Available: {sorted(toolsets)}")
    return list(dict.fromkeys(names))


def build(
    env: Mapping[str, str] | None = None,
    *,
    toolsets: Mapping[str, Toolset] | None = None,
    identity: Identity | None = None,
    before: Before | None = None,
    translators: Iterable[Translator] = (),
    data_rules: str = DATA_RULES,
) -> MCPServer:
    """Put a server together. Every part has a default; pass the ones you want to replace.

    env          where REDSHIFT_MCP_TOOLSETS and REDSHIFT_MCP_CALLER_ID are read from,
                 by default the process environment. The connection settings are not
                 taken from here: default_api() always reads the process environment.
    toolsets     name -> toolset, instead of the built-in ones. REDSHIFT_MCP_TOOLSETS
                 picks from them; unset, all of them are served.
    identity     who a call is made for; by default REDSHIFT_MCP_CALLER_ID
    before       a check that runs before every tool; by default none
    translators  sort the exceptions of your own data source into failure
                 categories; asked before the built-in one for AWS errors
    data_rules   what the model has to know about your data
    """
    env = os.environ if env is None else env
    default = DEFAULT_TOOLSETS if toolsets is None else toolsets
    toolsets = TOOLSETS if toolsets is None else toolsets
    enabled = enabled_toolsets(env, toolsets, default)
    for name, toolset in toolsets.items():
        for spec in map(spec_of, toolset.TOOLS):
            if spec.toolset != name:  # it would silently not be served
                raise ConventionError(f"tool {spec.name!r} is declared for toolset {spec.toolset!r} but listed in {name!r}")
    instructions = "\n".join([ABOUT, *(toolsets[name].INSTRUCTIONS for name in enabled), data_rules])
    mcp = MCPServer(SERVER_NAME, instructions=instructions, log_level="WARNING")
    register(
        mcp,
        [fn for toolset in toolsets.values() for fn in toolset.TOOLS],
        toolsets=enabled,
        identity=identity or env_identity(env),
        before=before,
        translators=[*translators, translate_aws_error],
    )
    return mcp


def main(**parts: Any) -> None:
    """Run a server over stdio. Takes the same keyword arguments as build."""
    # stdout carries the MCP protocol, so logs (and audit records) go to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        mcp = build(**parts)
    except (SetupRequired, ConventionError) as e:
        sys.exit(f"{SERVER_NAME}: {e}")
    mcp.run()


if __name__ == "__main__":
    main()
