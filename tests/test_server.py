"""The assembled server: toolsets, instructions, and calls through the MCP SDK."""

import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from redshift_mcp_skeleton import server
from redshift_mcp_skeleton.core import ConventionError, SetupRequired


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


@pytest.mark.parametrize("toolset", sorted(server.TOOLSETS))
def test_every_tool_is_registered_read_only(toolset):
    for tool in tools_of({"REDSHIFT_MCP_TOOLSETS": toolset}).values():
        hint = getattr(tool.annotations, "read_only_hint", None)
        if hint is None:
            hint = getattr(tool.annotations, "readOnlyHint", None)
        assert hint is True


def test_instructions_follow_the_enabled_toolsets():
    explore_only = server.instructions(["explore"])
    assert "list_tables" in explore_only and "region_monthly_trend" not in explore_only
    fixed_only = server.instructions(["examples"])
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
