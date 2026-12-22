"""The framework core: contract, caller injection, envelope, failure categories, audit, conventions."""

import asyncio
import functools
import inspect
import json
import logging
import os
import subprocess
import sys
from datetime import date
from decimal import Decimal
from typing import Annotated, Optional

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from redshift_mcp_skeleton.core import (
    Caller, ConventionError, InvalidInput, NotAllowed, Result, SetupRequired, ToolFailure, TryAgainLater,
    env_identity, register, tool,
)
from redshift_mcp_skeleton.core.caller import ENV_CALLER_ID, CallerFromModel
from redshift_mcp_skeleton.core.contract import spec_of
from redshift_mcp_skeleton.core.conventions import problems
from redshift_mcp_skeleton.core.params import Month, TopN
from redshift_mcp_skeleton.core.result import MAX_RESULT_CHARS, size_of
from redshift_mcp_skeleton.core.tooling import bind

ALICE = Caller("alice")


def as_alice():
    return ALICE


def nobody():
    return None


def bound(fn, identity=as_alice, translators=(), before=None):
    return bind(spec_of(fn), identity=identity, translators=translators, before=before)


def audit_records(caplog):
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "redshift_mcp_skeleton.audit"]


@pytest.fixture(autouse=True)
def capture_audit(caplog):
    caplog.set_level(logging.INFO, logger="redshift_mcp_skeleton.audit")


# ---- caller -----------------------------------------------------------------

@tool(toolset="t")
def whose_orders(caller: Caller, top_n: TopN = 5) -> dict:
    """Orders of the current user, most recent first."""
    return {"user": caller.user_id, "top_n": top_n}


@tool(toolset="t")
def public_figures(month: Month) -> dict:
    """Figures everyone may see, for one month."""
    return {"month": month}


def test_the_caller_is_passed_in_by_the_server_and_is_not_a_tool_parameter():
    call = bound(whose_orders)
    assert list(inspect.signature(call).parameters) == ["top_n"]
    assert call(top_n=3) == {"user": "alice", "top_n": 3}


def test_a_tool_that_needs_a_caller_refuses_when_there_is_none(caplog):
    ran = []

    @tool(toolset="t")
    def secret_rows(caller: Caller) -> dict:
        """Rows that depend on who is asking."""
        ran.append(caller)
        return {}

    with pytest.raises(ToolError, match="^not_allowed: .*no caller identity"):
        bound(secret_rows, identity=nobody)()
    assert ran == []  # fail closed: the function never ran
    assert audit_records(caplog)[-1]["outcome"] == "not_allowed"


def test_a_tool_without_a_caller_parameter_works_without_an_identity():
    assert bound(public_figures, identity=nobody)(month="2026-03") == {"month": "2026-03"}


def test_env_identity():
    assert env_identity({})() is None
    assert env_identity({ENV_CALLER_ID: "  "})() is None
    assert env_identity({ENV_CALLER_ID: "alice@example.com"})() == Caller("alice@example.com")
    with pytest.raises(SetupRequired):
        env_identity({ENV_CALLER_ID: "alice'; DROP TABLE x"})()


async def async_identity():
    return ALICE


@pytest.mark.filterwarnings("ignore:coroutine .* was never awaited")
@pytest.mark.parametrize(
    "identity", [lambda: "alice", lambda: {"user_id": "alice"}, async_identity, lambda: Caller(None), lambda: Caller(" ")],
    ids=["string", "dict", "async", "no user id", "blank user id"],
)
def test_an_identity_source_that_returns_no_proper_caller_stops_the_call(identity, caplog):
    ran = []

    @tool(toolset="t")
    def report() -> dict:
        """A tool that must not run."""
        ran.append(1)
        return {}

    with pytest.raises(ToolError, match="^internal: "):
        bound(report, identity=identity)()
    record = audit_records(caplog)[-1]
    assert ran == [] and (record["outcome"], record["caller"]) == ("internal", None)


def test_a_broken_identity_source_stops_the_call():
    def broken():
        raise SetupRequired("identity source is misconfigured")

    with pytest.raises(ToolError, match="^setup_required: identity source is misconfigured"):
        bound(public_figures, identity=broken)(month="2026-03")


# ---- before -----------------------------------------------------------------

def test_before_sees_tool_caller_and_a_copy_of_the_arguments():
    seen = []

    def before(spec, caller, arguments):
        seen.append((spec.name, caller, dict(arguments)))
        arguments["top_n"] = 99

    assert bound(whose_orders, before=before)(top_n=3) == {"user": "alice", "top_n": 3}
    assert seen == [("whose_orders", ALICE, {"top_n": 3})]


def refuse(spec, caller, arguments):
    raise NotAllowed("analysts only")


def crash(spec, caller, arguments):
    raise KeyError("role")


async def forgotten_await(spec, caller, arguments):
    raise NotAllowed("never raised, because nobody awaits it")


@pytest.mark.filterwarnings("ignore:coroutine .* was never awaited")
@pytest.mark.parametrize(
    "before, text",
    [(refuse, "not_allowed: analysts only"), (crash, "internal: "), (lambda *_: False, "internal: "), (forgotten_await, "internal: ")],
    ids=["refuses", "crashes", "returns a value", "async"],
)
def test_the_tool_runs_only_if_before_clearly_lets_it(before, text, caplog):
    ran = []

    @tool(toolset="t")
    def report() -> dict:
        """A tool that must not run."""
        ran.append(1)
        return {}

    with pytest.raises(ToolError, match=f"^{text}"):
        bound(report, before=before)()
    assert ran == [] and audit_records(caplog)[-1]["outcome"] == text.split(":")[0]


# ---- result envelope --------------------------------------------------------

def test_a_result_is_cut_to_max_rows_and_says_so():
    @tool(toolset="t", max_rows=2)
    def five_rows() -> Result:
        """Five rows, of which the tool may return two."""
        return Result(columns=["n", "amt", "d"], rows=[[i, Decimal("1.50"), date(2026, 1, i + 1)] for i in range(5)], total_rows=5)

    assert bound(five_rows)() == {
        "columns": ["n", "amt", "d"],
        "rows": [[0, 1.5, "2026-01-01"], [1, 1.5, "2026-01-02"]],
        "row_count": 2,
        "truncated": True,
        "total_rows": 5,
    }


def test_truncation_upstream_is_reported_too():
    @tool(toolset="t", max_rows=10)
    def already_cut() -> Result:
        """The source produced 40 rows and handed over 3."""
        return Result(columns=["n"], rows=[[1], [2], [3]], total_rows=40)

    out = bound(already_cut)()
    assert (out["row_count"], out["truncated"], out["total_rows"]) == (3, True, 40)


def test_as_of_and_notes_appear_only_when_the_source_provides_them():
    @tool(toolset="t")
    def with_extras() -> Result:
        """A result that knows how current it is."""
        return Result(columns=["n"], rows=[[1]], total_rows=1, as_of=date(2026, 12, 21), notes=["rate = a / b"])

    @tool(toolset="t")
    def plain() -> Result:
        """A result without extras."""
        return Result(columns=["n"], rows=[[1]], total_rows=1)

    assert bound(with_extras)() == {
        "columns": ["n"], "rows": [[1]], "row_count": 1, "truncated": False,
        "as_of": "2026-12-21", "notes": ["rate = a / b"],
    }
    assert bound(plain)() == {"columns": ["n"], "rows": [[1]], "row_count": 1, "truncated": False}


def test_a_dict_passes_through_json_safe():
    @tool(toolset="t")
    def facts() -> dict:
        """Something that is not a table."""
        return {"amount": Decimal("2"), "raw": b"\x01\xff"}

    assert bound(facts)() == {"amount": 2, "raw": "01ff"}


def test_a_result_that_is_too_large_loses_rows_and_says_so():
    @tool(toolset="t")
    def long_texts() -> Result:
        """200 rows of the longest text Redshift returns."""
        return Result(columns=["t"], rows=[["x" * 65_535] for _ in range(200)], total_rows=200, notes=["raw text"])

    out = bound(long_texts)()
    assert (out["row_count"], out["truncated"], out["total_rows"]) == (3, True, 200)
    assert out["notes"][0] == "raw text" and "Cut to 3 rows because of the size limit" in out["notes"][1]
    assert size_of(out) < MAX_RESULT_CHARS + 500


def test_one_row_that_does_not_fit_is_refused():
    @tool(toolset="t")
    def huge_row() -> Result:
        """One row larger than a result may be."""
        return Result(columns=["t"], rows=[["x" * MAX_RESULT_CHARS]], total_rows=1)

    with pytest.raises(ToolError, match="^invalid_input: a single row is larger"):
        bound(huge_row)()


def test_a_dict_cannot_get_around_the_limits():
    @tool(toolset="t", max_rows=5)
    def rows_in_a_dict() -> dict:
        """A table that is not a Result."""
        return {"rows": [[i] for i in range(5000)]}

    @tool(toolset="t")
    def huge_dict() -> dict:
        """A large answer under another name."""
        return {"items": ["x" * 1000] * 201}

    with pytest.raises(ToolError, match="^internal: "):
        bound(rows_in_a_dict)()
    with pytest.raises(ToolError, match="^invalid_input: the answer is larger"):
        bound(huge_dict)()


# ---- failure categories -----------------------------------------------------

@pytest.mark.parametrize(
    "error, text",
    [
        (InvalidInput("month must be YYYY-MM"), "invalid_input: month must be YYYY-MM"),
        (NotAllowed("not your region"), "not_allowed: not your region"),
        (TryAgainLater("busy"), "try_again_later: busy"),
        (SetupRequired("set REDSHIFT_MCP_DATABASE"), "setup_required: set REDSHIFT_MCP_DATABASE"),
    ],
)
def test_expected_failures_reach_the_model_with_their_category(error, text, caplog):
    @tool(toolset="t")
    def failing() -> dict:
        """A tool that fails in a known way."""
        raise error

    with pytest.raises(ToolError) as caught:
        bound(failing)()
    assert str(caught.value) == text
    assert audit_records(caplog)[-1]["outcome"] == text.split(":")[0]


@pytest.mark.parametrize("error", [RuntimeError("table dwd.secret_salary missing"), ToolFailure("password=hunter2"), KeyError("x"),
                                   ValueError("/srv/secret_salary.sql not found")])
def test_unexpected_failures_reveal_nothing_but_a_reference(error, caplog):
    @tool(toolset="t")
    def crashing() -> dict:
        """A tool that hits a defect."""
        raise error

    with pytest.raises(ToolError) as caught:
        bound(crashing)()
    text = str(caught.value)
    assert text.startswith("internal: ") and "secret_salary" not in text and "hunter2" not in text
    record = audit_records(caplog)[-1]
    assert record["outcome"] == "internal" and record["reference"] in text
    # The details are in the server log, under the same reference.
    assert any(record["reference"] in r.getMessage() and r.exc_info for r in caplog.records)


def test_detail_goes_to_the_server_log_and_not_to_the_model(caplog):
    @tool(toolset="t")
    def refused() -> dict:
        """A tool whose source explains more than the user should know."""
        raise NotAllowed("not your data", detail="permission denied for schema secret_salary")

    with pytest.raises(ToolError) as caught:
        bound(refused)()
    assert str(caught.value) == "not_allowed: not your data"
    reference = audit_records(caplog)[-1]["reference"]
    assert any(reference in r.getMessage() and "secret_salary" in r.getMessage() for r in caplog.records if r.levelname == "WARNING")


def test_returning_something_else_is_a_defect_of_the_tool():
    @tool(toolset="t")
    def wrong() -> dict:
        """A tool that returns the wrong thing."""
        return [1, 2, 3]

    with pytest.raises(ToolError, match="^internal: "):
        bound(wrong)()


def test_translators_sort_foreign_exceptions():
    class DriverBusy(Exception):
        pass

    @tool(toolset="t")
    def uses_driver() -> dict:
        """A tool whose data source raises its own exception types."""
        raise DriverBusy()

    def translate(exc):
        return TryAgainLater("the warehouse is busy") if isinstance(exc, DriverBusy) else None

    with pytest.raises(ToolError, match="^try_again_later: the warehouse is busy"):
        bound(uses_driver, translators=[translate])()


# ---- audit ------------------------------------------------------------------

def test_every_call_leaves_one_audit_record(caplog):
    @tool(toolset="t", max_rows=1)
    def two_rows(caller: Caller, region: str) -> Result:
        """Two rows for a region."""
        return Result(columns=["n"], rows=[[1], [2]], total_rows=2)

    bound(two_rows)(region="华东")
    (record,) = audit_records(caplog)
    assert record["tool"] == "two_rows" and record["caller"] == "alice" and record["outcome"] == "ok"
    assert record["arguments"] == {"region": "华东"}  # the caller is not an argument
    assert (record["row_count"], record["truncated"]) == (1, True)
    assert "time" in record and record["duration_ms"] >= 0


def test_audit_can_leave_argument_values_out_and_clips_long_ones(caplog):
    @tool(toolset="t", log_args=False)
    def lookup(name: str) -> dict:
        """Look someone up by name."""
        return {}

    @tool(toolset="t")
    def run_sql(sql: str) -> dict:
        """Run a long statement."""
        return {}

    bound(lookup)(name="张三")
    bound(run_sql)(sql="SELECT " + "x" * 5000)
    private, clipped = audit_records(caplog)
    assert private["argument_names"] == ["name"] and "arguments" not in private and "张三" not in json.dumps(private, ensure_ascii=False)
    assert clipped["arguments"]["sql"] == "SELECT " + "x" * 3993 + "... [cut, 5007 characters in total]"


def test_the_id_at_the_data_source_is_audited_and_not_shown_to_the_model(caplog):
    @tool(toolset="t")
    def found() -> Result:
        """A result the data source can be asked about."""
        return Result(columns=["n"], rows=[[1]], total_rows=1, source_ref="stmt-1")

    @tool(toolset="t")
    def failed() -> dict:
        """A request that failed at the data source."""
        raise ToolFailure("syntax error", source_ref="stmt-2")

    @tool(toolset="t")
    def refused() -> Result:
        """A result that is too large to return."""
        return Result(columns=["t"], rows=[["x" * MAX_RESULT_CHARS]], total_rows=1, source_ref="stmt-3")

    assert "stmt-1" not in json.dumps(bound(found)())
    for fn in (failed, refused):
        with pytest.raises(ToolError) as caught:
            bound(fn)()
        assert "stmt-" not in str(caught.value)
    assert [r["source_ref"] for r in audit_records(caplog)] == ["stmt-1", "stmt-2", "stmt-3"]


def test_audit_records_appear_without_the_servers_own_entry_point():
    script = (
        "import asyncio\n"
        "from redshift_mcp_skeleton.server import build\n"
        "try: asyncio.run(build({}).call_tool('query', {'sql': 'DROP TABLE t'}))\n"
        "except Exception: pass\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("REDSHIFT_MCP_")}
    env |= {"REDSHIFT_MCP_WORKGROUP": "wg", "REDSHIFT_MCP_DATABASE": "db", "REDSHIFT_MCP_ALLOW_SUPERUSER": "1",
            "AWS_DEFAULT_REGION": "us-east-1", "AWS_EC2_METADATA_DISABLED": "true"}
    run = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert '"tool": "query"' in run.stderr and run.stdout == ""  # stdout belongs to the MCP protocol


# ---- conventions ------------------------------------------------------------

def test_well_formed_tools_have_no_problems():
    assert problems([spec_of(whose_orders), spec_of(public_figures)]) == []


def test_conventions_catch_the_usual_mistakes():
    @tool(toolset="t")
    def orders_of(user_id: str) -> dict:
        """Orders of whichever user the model names."""
        return {}

    @tool(toolset="t", name="Bad-Name")
    def bad_name() -> dict:
        """A tool with a name that is not snake case."""
        return {}

    @tool(toolset="t")
    def undocumented() -> dict:
        return {}

    @tool(toolset="t")
    def untyped(region) -> dict:
        """A parameter without a type gets no validation."""
        return {}

    @tool(toolset="t")
    def anything(**kwargs) -> dict:
        """Parameters the model cannot see."""
        return {}

    @tool(toolset="t", max_rows=5000)
    def too_many() -> dict:
        """More rows than any tool may return."""
        return {}

    @tool(toolset="t")
    async def not_awaited() -> dict:
        """A tool the framework would not wait for."""
        return {}

    def only(fn):
        return " | ".join(problems([spec_of(fn)]))

    assert "let the model choose whose data" in only(orders_of)
    assert "lower_snake_case" in only(bad_name)
    assert "needs a description" in only(undocumented)
    assert "needs a type annotation" in only(untyped)
    assert "hides the parameters" in only(anything)
    assert "max_rows must be between" in only(too_many)
    assert "is an async function" in only(not_awaited)
    assert "more than one tool" in " | ".join(problems([spec_of(public_figures), spec_of(public_figures)]))


class Employee(Caller):
    """What a student may write to carry extra attributes."""


@pytest.mark.parametrize(
    "annotation",
    [Caller | None, Optional[Caller], Annotated[Caller, "who is asking"], Employee, list[Caller]],
    ids=str,
)
def test_a_caller_the_model_could_fill_in_is_refused_at_start_up(annotation):
    def my_rows(who) -> dict:
        """Rows that belong to the current user."""
        return {}

    my_rows.__annotations__["who"] = annotation
    spec = spec_of(tool(toolset="t")(my_rows))
    assert "annotate it as plain `Caller`" in " | ".join(problems([spec]))
    # Even without the convention check the SDK cannot build such a tool.
    with pytest.raises(CallerFromModel):
        MCPServer("x").add_tool(bind(spec, identity=as_alice))


def test_a_caller_cannot_hide_inside_a_parameter_model():
    with pytest.raises(CallerFromModel):
        class Request(BaseModel):
            on_behalf_of: Caller


def test_free_form_sql_and_per_user_tools_never_share_a_server():
    @tool(toolset="t", free_sql=True)
    def run_sql(sql: str) -> dict:
        """Run a statement the model wrote."""
        return {}

    assert problems([spec_of(run_sql), spec_of(public_figures)]) == []
    with pytest.raises(ConventionError, match=r"\(run_sql\) cannot be served together .*\(whose_orders\)"):
        register(MCPServer("x"), [run_sql, whose_orders], toolsets={"t"}, identity=as_alice)


def test_a_tool_that_takes_sql_has_to_say_so():
    @tool(toolset="t")
    def run_sql(sql: str) -> dict:
        """Run a statement the model wrote."""
        return {}

    assert "declare @tool(free_sql=True)" in " | ".join(problems([spec_of(run_sql)]))


def admins_only(fn):
    @functools.wraps(fn)
    def refuse(*args, **kwargs):
        raise NotAllowed("admins only")

    return refuse


def test_a_decorator_above_tool_is_refused_because_the_server_would_skip_it():
    @admins_only
    @tool(toolset="t")
    def secret_total() -> dict:
        """A figure only administrators may see."""
        return {"secret": 42}

    with pytest.raises(ConventionError, match="put @tool on top"):
        register(MCPServer("x"), [secret_total], toolsets={"t"}, identity=as_alice)


def test_a_decorator_below_tool_takes_effect():
    @tool(toolset="t")
    @admins_only
    def secret_total() -> dict:
        """A figure only administrators may see."""
        return {"secret": 42}

    with pytest.raises(ToolError, match="^not_allowed: admins only"):
        bound(secret_total)()


def test_register_refuses_tools_that_break_a_convention():
    @tool(toolset="t")
    def orders_of(username: str) -> dict:
        """Orders of whichever user the model names."""
        return {}

    with pytest.raises(ConventionError, match="username"):
        register(MCPServer("x"), [orders_of], toolsets={"t"}, identity=as_alice)
    with pytest.raises(ConventionError, match="not declared with @tool"):
        register(MCPServer("x"), [len], toolsets={"t"}, identity=as_alice)


# ---- through the MCP SDK ----------------------------------------------------

@tool(toolset="other")
def not_enabled() -> dict:
    """A tool of a toolset this server does not serve."""
    return {}


def served():
    mcp = MCPServer("x")
    names = register(mcp, [whose_orders, public_figures, not_enabled], toolsets={"t"}, identity=as_alice)
    return mcp, names


def test_only_enabled_toolsets_are_served_and_every_tool_is_read_only():
    mcp, names = served()
    tools = asyncio.run(mcp.list_tools())
    assert names == ["whose_orders", "public_figures"] == [t.name for t in tools]
    for t in tools:
        hint = getattr(t.annotations, "read_only_hint", None)
        if hint is None:
            hint = getattr(t.annotations, "readOnlyHint", None)
        assert hint is True
        assert t.description


def test_the_schema_shown_to_the_model_has_no_caller():
    mcp, _ = served()
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    schema = getattr(tools["whose_orders"], "input_schema", None) or tools["whose_orders"].inputSchema
    assert list(schema["properties"]) == ["top_n"]
    assert schema["properties"]["top_n"]["maximum"] == 100


def test_arguments_are_validated_before_the_tool_runs():
    mcp, _ = served()
    with pytest.raises(ToolError, match="pattern"):
        asyncio.run(mcp.call_tool("public_figures", {"month": "2026-13"}))
    with pytest.raises(ToolError, match="less than or equal to 100"):
        asyncio.run(mcp.call_tool("whose_orders", {"top_n": 1000}))


def test_the_model_cannot_pass_itself_off_as_someone_else():
    # Through the SDK an argument named like the caller parameter is dropped ...
    mcp, _ = served()
    res = asyncio.run(mcp.call_tool("whose_orders", {"caller": {"user_id": "bob"}, "top_n": 1}))
    assert json.loads(res.content[0].text)["user"] == "alice"
    # ... and the framework refuses it on its own, should it ever get that far.
    with pytest.raises(ToolError, match="^invalid_input: unknown argument"):
        bound(whose_orders)(caller=Caller("bob"), top_n=1)
