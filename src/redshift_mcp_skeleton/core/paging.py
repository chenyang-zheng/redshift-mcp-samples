"""Handing out a large result page by page.

A tool declared with `paged=True` may produce more rows than one call may
return. The first page then carries a `next_cursor`, and the tool
`fetch_page` turns that cursor into the next page, until a page has none:

    page = query(sql, max_rows=10000)
    while "next_cursor" in page:
        page = fetch_page(page["next_cursor"])

The data source decides how many rows there are to hand out (for Redshift,
REDSHIFT_MCP_MAX_ROWS). It continues the result it already has, so nothing
runs twice and all pages belong to the same result.

A cursor is a random name for something kept in this process. It works only
for the caller it was given to, for TTL_S seconds; a restart forgets it.
Until then it can be used again, so a client may repeat a failed call.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

from .caller import Caller
from .errors import InvalidInput
from .result import Result, envelope

TTL_S = 900
MAX_OPEN = 100  # cursors kept at a time; the oldest go first


@dataclass
class Rest(Result):
    """What is left of a result after the pages handed out so far."""

    seen: int = 0  # rows on earlier pages
    max_rows: int = 0  # per page, as declared by the tool that produced the result


@dataclass(frozen=True)
class _Entry:
    owner: str | None
    expires: float
    rest: Rest


def _user(caller: Caller | None) -> str | None:
    return caller.user_id if caller else None


class Cursors:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()  # oldest first
        self._lock = threading.Lock()  # the MCP SDK may run tools in threads

    def page(self, result: Result, max_rows: int, caller: Caller | None) -> dict:
        """The next page of a result, with a cursor if there is more to hand out."""
        seen = 0
        if isinstance(result, Rest):
            seen, max_rows = result.seen, result.max_rows
        rows, more = result.rows, result.more
        while more and len(rows) < max_rows:
            chunk = more()
            rows, more = rows + chunk.rows, chunk.more
        rest = Rest(
            columns=result.columns, rows=rows, total_rows=result.total_rows, as_of=result.as_of,
            notes=result.notes, source_ref=result.source_ref, more=more, seen=seen, max_rows=max_rows,
        )
        out = envelope(rest, max_rows, seen=seen, paged=True)
        rest.rows = rows[out["row_count"]:]
        rest.seen += out["row_count"]
        if rest.rows or more:
            out["next_cursor"] = self._keep(rest, caller)
        return out

    def rest(self, cursor: str, caller: Caller | None) -> Rest:
        with self._lock:
            entry = self._entries.get(cursor)
        # The owner is what the server recorded, compared with who the server
        # says is asking. All three cases read the same, so that a stranger
        # cannot tell which cursors exist.
        if entry is None or entry.owner != _user(caller) or entry.expires <= self._clock():
            raise InvalidInput("unknown or expired cursor; call the tool that gave it to you again")
        return entry.rest

    def _keep(self, rest: Rest, caller: Caller | None) -> str:
        cursor = secrets.token_urlsafe(24)
        now = self._clock()
        with self._lock:
            while self._entries and (
                len(self._entries) >= MAX_OPEN or next(iter(self._entries.values())).expires <= now
            ):
                self._entries.popitem(last=False)
            self._entries[cursor] = _Entry(_user(caller), now + TTL_S, rest)
        return cursor
