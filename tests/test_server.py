"""The assembled server: toolsets, instructions, and calls through the MCP SDK."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from redshift_mcp_skeleton import instructions, server
from redshift_mcp_skeleton.core import Caller, ConventionError, NotAllowed, SetupRequired, TryAgainLater, tool


def tools_of(env):
    return {t.name: t for t in asyncio.run(server.build(env).list_tools())}


def test_only_the_explore_toolset_is_served_by_default():
    assert sorted(tools_of({})) == ["describe_table", "fetch_page", "list_tables", "query"]


def test_toolsets_are_chosen_by_the_environment():
    assert sorted(tools_of({"REDSHIFT_MCP_TOOLSETS": "examples"})) == ["region_monthly_trend", "top_customers_by_cost"]
    assert len(tools_of({"REDSHIFT_MCP_TOOLSETS": " explore, ,explore"})) == 4


@pytest.mark.parametrize("caller", [{}, {"REDSHIFT_MCP_CALLER_ID": "u_east"}], ids=["no caller", "caller"])
def test_explore_and_the_per_user_examples_cannot_be_combined(caller):
    with pytest.raises(ConventionError, match="cannot be served together"):
        server.build({"REDSHIFT_MCP_TOOLSETS": "explore,examples", **caller})


def test_an_unknown_toolset_is_a_setup_error():
    with pytest.raises(SetupRequired, match="unknown toolset"):
        server.build({"REDSHIFT_MCP_TOOLSETS": "explore,admin"})


def test_every_instruction_reaches_a_model_word_for_word():
    served = [server.build({"REDSHIFT_MCP_TOOLSETS": name}).instructions for name in server.TOOLSETS]
    modules = (instructions.server, instructions.tools.explore, instructions.tools.examples)
    texts = {f"{m.__name__}.{name}": text for m in modules for name, text in vars(m).items() if name.isupper()}
    assert len(texts) == 4 and [name for name, text in texts.items() if not any(text in s for s in served)] == []


@pytest.mark.parametrize("toolset", sorted(server.TOOLSETS))
def test_every_tool_is_registered_read_only(toolset):
    for tool in tools_of({"REDSHIFT_MCP_TOOLSETS": toolset}).values():
        hint = getattr(tool.annotations, "read_only_hint", None)
        if hint is None:
            hint = getattr(tool.annotations, "readOnlyHint", None)
        assert hint is True


def test_instructions_follow_the_enabled_toolsets():
    explore_only = server.build({"REDSHIFT_MCP_TOOLSETS": "explore"}).instructions
    assert "list_tables" in explore_only and "region_monthly_trend" not in explore_only
    fixed_only = server.build({"REDSHIFT_MCP_TOOLSETS": "examples"}).instructions
    assert "region_monthly_trend" in fixed_only and "list_tables" not in fixed_only
    for text in (explore_only, fixed_only):
        assert "not_allowed" in text and "as_of" in text and "Rules of the data" in text


@pytest.mark.parametrize("toolset", sorted(server.TOOLSETS))
def test_the_caller_never_shows_up_in_a_tool_schema(toolset):
    for tool in tools_of({"REDSHIFT_MCP_TOOLSETS": toolset}).values():
        schema = getattr(tool, "input_schema", None) or tool.inputSchema
        assert not {"caller", "user_id"} & set(schema.get("properties", {}))


def test_a_per_user_tool_refuses_without_a_configured_caller():
    mcp = server.build({"REDSHIFT_MCP_TOOLSETS": "examples"})
    with pytest.raises(ToolError, match="not_allowed: .*no caller identity"):
        asyncio.run(mcp.call_tool("top_customers_by_cost", {"top_n": 3}))


def test_bad_arguments_are_rejected_before_any_data_access():
    mcp = server.build({"REDSHIFT_MCP_TOOLSETS": "examples"})
    with pytest.raises(ToolError, match="Input should be"):
        asyncio.run(mcp.call_tool("region_monthly_trend", {"region": "火星", "start_month": "2026-01", "end_month": "2026-02"}))


# ---- every part can be replaced from outside --------------------------------

class SourceBusy(Exception):
    pass


@tool(toolset="sales")
def my_sales(caller: Caller) -> dict:
    """Sales of the current user, from a source of our own."""
    return {"seller": caller.user_id}


@tool(toolset="stock")
def stock_level() -> dict:
    """Stock level, from a source that happens to be busy."""
    raise SourceBusy()


SALES = SimpleNamespace(TOOLS=[my_sales], INSTRUCTIONS="Use my_sales for sales.")
STOCK = SimpleNamespace(TOOLS=[stock_level], INSTRUCTIONS="Use stock_level for stock.")


def call(mcp, name):
    return json.loads(asyncio.run(mcp.call_tool(name, {})).content[0].text)


def test_own_toolsets_replace_the_built_in_ones_and_the_environment_picks():
    def names(env):
        return [t.name for t in asyncio.run(server.build(env, toolsets={"sales": SALES, "stock": STOCK}).list_tools())]

    assert names({}) == ["my_sales", "stock_level"]
    assert names({"REDSHIFT_MCP_TOOLSETS": "stock"}) == ["stock_level"]
    with pytest.raises(SetupRequired, match="Available: .*'sales', 'stock'"):
        names({"REDSHIFT_MCP_TOOLSETS": "explore"})


@pytest.mark.parametrize("env", [{}, {"REDSHIFT_MCP_TOOLSETS": "stock"}], ids=["enabled", "not enabled"])
def test_a_tool_listed_under_another_toolset_is_reported_at_start_up(env):
    with pytest.raises(ConventionError, match="'my_sales' is declared for toolset 'sales' but listed in 'sale'"):
        server.build(env, toolsets={"sale": SALES, "stock": STOCK})


def test_identity_check_translator_and_data_rules_are_passed_in():
    def before(spec, caller, arguments):
        if spec.name == "my_sales" and caller.user_id != "alice":
            raise NotAllowed("not a seller")

    who = ["alice"]
    mcp = server.build(
        {},
        toolsets={"sales": SALES, "stock": STOCK},
        identity=lambda: Caller(who[0]),
        before=before,
        translators=[lambda exc: TryAgainLater("stock system is busy") if isinstance(exc, SourceBusy) else None],
        data_rules="Amounts are in EUR.",
    )
    assert call(mcp, "my_sales") == {"seller": "alice"}
    who[0] = "bob"
    with pytest.raises(ToolError, match="not_allowed: not a seller"):
        call(mcp, "my_sales")
    with pytest.raises(ToolError, match="try_again_later: stock system is busy"):
        call(mcp, "stock_level")
    assert "Use my_sales" in mcp.instructions and "EUR" in mcp.instructions and "SLA" not in mcp.instructions
