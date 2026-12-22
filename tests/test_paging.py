"""Paging: a program gets every row once, the server sets the limit, and a cursor serves its owner only."""

import asyncio
import json

import pytest
from fakes import cells, read_only_batch
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from redshift_mcp_skeleton.core import Caller, InvalidInput, Result, TryAgainLater, register, tool
from redshift_mcp_skeleton.core import paging
from redshift_mcp_skeleton.core.result import MAX_RESULT_CHARS
from redshift_mcp_skeleton.redshift import DataApi, Settings
from redshift_mcp_skeleton.tools import explore

ALICE, BOB = Caller("alice"), Caller("bob")


def result_of(n, **kwargs):
    return Result(columns=["n"], rows=[[i] for i in range(n)], total_rows=n, **kwargs)


def redshift(n, *, ceiling, page=700):
    """A DataApi whose statement produced n rows, served by the Data API in pages of 700."""
    client = read_only_batch([("n", "int8")], [], total_rows=n)
    meta = client.pages[0]["ColumnMetadata"]
    starts = range(0, n, page)
    client.pages = [{"Records": [cells(i) for i in range(s, min(s + page, n))]} for s in starts]
    client.pages[0]["ColumnMetadata"] = meta
    for i in range(len(starts) - 1):
        client.pages[i]["NextToken"] = str(i + 1)
    return DataApi(Settings(workgroup="wg", database="db", max_rows=ceiling), client=client), client


class Server:
    """Tools called the way a client calls them; `caller` says who the server takes the client for."""

    def __init__(self, *tools, caller=None, before=None):
        self.caller = caller
        self.mcp = MCPServer("x")
        self.names = register(self.mcp, tools, toolsets={"t", "explore"}, identity=lambda: self.caller, before=before)

    def call(self, name, **arguments):
        return json.loads(asyncio.run(self.mcp.call_tool(name, arguments)).content[0].text)

    def pages(self, name, **arguments):
        pages = [self.call(name, **arguments)]
        while "next_cursor" in pages[-1]:
            pages.append(self.call("fetch_page", cursor=pages[-1]["next_cursor"]))
        return pages


def numbers(pages):
    return [row[0] for page in pages for row in page["rows"]]


@tool(toolset="t", max_rows=100, paged=True)
def my_orders(caller: Caller) -> Result:
    """All orders of the current user, page by page."""
    return result_of(250, notes=["net amounts"], as_of="2026-12", source_ref="stmt-1")


# ---- through the Data API ---------------------------------------------------

def test_ten_thousand_rows_arrive_once_each_from_one_statement(monkeypatch):
    api, client = redshift(10_000, ceiling=10_000)
    monkeypatch.setattr(explore, "default_api", lambda: api)
    pages = Server(explore.query).pages("query", sql="SELECT n FROM t", max_rows=10_000)
    assert numbers(pages) == list(range(10_000))
    assert [p["row_count"] for p in pages] == [1000] * 10
    assert [p["truncated"] for p in pages] == [True] * 9 + [False]
    assert len(client.batches()) == 1


@pytest.mark.parametrize("asked, ceiling, got", [(50_000, 2500, 2500), (1500, 2500, 1500), (200, 2500, 200), (5000, 1000, 1000)])
def test_the_server_limits_the_total_and_a_call_can_only_ask_for_less(monkeypatch, asked, ceiling, got):
    api, _ = redshift(5000, ceiling=ceiling)
    monkeypatch.setattr(explore, "default_api", lambda: api)
    pages = Server(explore.query).pages("query", sql="SELECT n FROM t", max_rows=asked)
    assert numbers(pages) == list(range(got))
    assert pages[-1]["truncated"] and pages[-1]["total_rows"] == 5000  # stopped, and says so


def test_later_rows_are_read_only_when_asked_for(monkeypatch):
    api, client = redshift(7000, ceiling=10_000)
    monkeypatch.setattr(explore, "default_api", lambda: api)
    Server(explore.query).call("query", sql="SELECT n FROM t", max_rows=7000)
    assert client.names().count("get_statement_result") == 2


# ---- any data source --------------------------------------------------------

def test_a_fixed_tool_keeps_its_page_size_and_what_belongs_to_the_result():
    server = Server(my_orders, caller=ALICE)
    pages = server.pages("my_orders")
    assert [p["row_count"] for p in pages] == [100, 100, 50] and numbers(pages) == list(range(250))
    assert all((p["columns"], p["notes"], p["as_of"]) == (["n"], ["net amounts"], "2026-12") for p in pages)


def test_rows_cut_off_by_the_size_limit_come_with_the_next_page():
    @tool(toolset="t", paged=True)
    def long_texts() -> Result:
        """Ten rows, of which three fit into one page."""
        return Result(columns=["t"], rows=[[str(i) + "x" * (MAX_RESULT_CHARS // 4)] for i in range(10)], total_rows=10)

    pages = Server(long_texts).pages("long_texts")
    assert [row[0][0] for p in pages for row in p["rows"]] == [str(i) for i in range(10)]
    assert [p["row_count"] for p in pages] == [3, 3, 3, 1] and not any("notes" in p for p in pages)


def test_a_failed_page_can_be_fetched_again():
    failures = [TryAgainLater("busy")]

    def more():
        if failures:
            raise failures.pop()
        return Result(rows=[[1]])

    @tool(toolset="t", max_rows=1, paged=True)
    def flaky() -> Result:
        """The source is busy when the second page is read."""
        return Result(columns=["n"], rows=[[0]], total_rows=2, more=more)

    server = Server(flaky)
    cursor = server.call("flaky")["next_cursor"]
    with pytest.raises(ToolError, match="try_again_later: busy"):
        server.call("fetch_page", cursor=cursor)
    first = server.call("fetch_page", cursor=cursor)
    assert first["rows"] == [[1]] and server.call("fetch_page", cursor=cursor) == first


def test_without_paged_the_rest_is_cut_off_and_there_is_no_page_tool():
    @tool(toolset="t", max_rows=100)
    def top_orders() -> Result:
        """More rows than the tool may return."""
        return result_of(250)

    server = Server(top_orders)
    out = server.call("top_orders")
    assert server.names == ["top_orders"]
    assert (out["row_count"], out["truncated"], "next_cursor" in out) == (100, True, False)


def test_the_check_before_every_tool_covers_later_pages_too():
    calls = []
    Server(my_orders, caller=ALICE, before=lambda spec, *_: calls.append(spec.name)).pages("my_orders")
    assert calls == ["my_orders", "fetch_page", "fetch_page"]


# ---- who may use a cursor ---------------------------------------------------

@pytest.mark.parametrize("other", [BOB, None], ids=["another user", "nobody"])
def test_a_cursor_works_for_its_owner_only(other):
    server = Server(my_orders, caller=ALICE)
    cursor = server.call("my_orders")["next_cursor"]
    server.caller = other
    with pytest.raises(ToolError) as stolen:
        server.call("fetch_page", cursor=cursor)
    with pytest.raises(ToolError) as made_up:
        server.call("fetch_page", cursor="made-up")
    assert "invalid_input: unknown or expired cursor" in str(stolen.value)
    assert str(stolen.value) == str(made_up.value)  # nothing gives away that the cursor exists
    server.caller = ALICE
    assert server.call("fetch_page", cursor=cursor)["rows"][0] == [100]


def test_a_cursor_expires_and_the_oldest_make_room(monkeypatch):
    now = [0.0]
    cursors = paging.Cursors(clock=lambda: now[0])
    first = cursors.page(result_of(2), 1, ALICE)["next_cursor"]
    now[0] = paging.TTL_S - 1
    assert cursors.rest(first, ALICE).rows == [[1]]
    now[0] = paging.TTL_S
    with pytest.raises(InvalidInput):
        cursors.rest(first, ALICE)

    monkeypatch.setattr(paging, "MAX_OPEN", 2)
    old, *new = [cursors.page(result_of(2), 1, ALICE)["next_cursor"] for _ in range(3)]
    with pytest.raises(InvalidInput):
        cursors.rest(old, ALICE)
    assert all(cursors.rest(c, ALICE).rows == [[1]] for c in new)


def test_the_audit_record_of_a_page_names_the_result_but_not_the_cursor(caplog):
    server = Server(my_orders, caller=ALICE)
    cursor = server.call("my_orders")["next_cursor"]
    server.call("fetch_page", cursor=cursor)
    record = json.loads([r for r in caplog.records if r.name == "redshift_mcp_skeleton.audit"][-1].getMessage())
    assert (record["tool"], record["caller"], record["source_ref"], record["row_count"]) == ("fetch_page", "alice", "stmt-1", 100)
    assert cursor not in caplog.text
