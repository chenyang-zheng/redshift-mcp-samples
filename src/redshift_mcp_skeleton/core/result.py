"""The one shape every tabular tool result takes.

A tool function returns a Result (or a subclass, such as the Redshift
QueryResult). The framework turns it into the same envelope for every tool,
so a model learns the shape once:

    columns, rows, row_count, truncated      always
    total_rows                               only when truncated
    as_of                                    when the data source says how current the data is
    notes                                    when there is something to know about the figures
    next_cursor                              when there is another page (see paging.py)

`as_of` and `notes` come from the data source. The framework only gives
them a fixed place.

A result is limited twice: in rows (the tool's max_rows) and in size
(MAX_RESULT_CHARS), because a few rows of long text can be as large as
thousands of short ones.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable

from .errors import InvalidInput

HARD_MAX_ROWS = 1000  # no tool may return more rows than this in one call
MAX_RESULT_CHARS = 200_000  # nor more than this many characters, measured as compact JSON


@dataclass
class Result:
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    total_rows: int = 0  # rows the source produced; may exceed len(rows)
    as_of: str | date | datetime | None = None  # how current the data is
    notes: list[str] = field(default_factory=list)  # definitions, caveats
    source_ref: str | None = None  # the data source's id of the request; audited, not shown to the model
    more: Callable[[], "Result"] | None = None  # reads the rows after these; calling it again reads the same ones

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def truncated(self) -> bool:
        return self.total_rows > len(self.rows)

    def records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row)) for row in self.rows]

    def scalar(self) -> Any:
        return self.rows[0][0] if self.rows else None


def jsonable(value: Any) -> Any:
    """Convert database values to something JSON can carry."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def size_of(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def _fitting(rows: list, budget: int) -> list:
    """The leading rows that fit into the budget."""
    for i, row in enumerate(rows):
        budget -= size_of(row) + 2  # the ", " between rows
        if budget < 0:
            return rows[:i]
    return rows


def envelope(result: Result, max_rows: int, *, seen: int = 0, paged: bool = False) -> dict:
    """The result as the model sees it, cut to max_rows and to MAX_RESULT_CHARS.

    seen   rows of the same result that earlier pages carried
    paged  the rows cut off here come with the next page
    """
    asked = jsonable(result.rows[:max_rows])
    rows = _fitting(asked, MAX_RESULT_CHARS - size_of([result.columns, result.notes]))
    if asked and not rows:
        raise InvalidInput(f"a single row is larger than one result may be ({MAX_RESULT_CHARS} characters); ask for less")
    notes = list(result.notes)
    if len(rows) < len(asked) and not paged:
        notes.append(f"Cut to {len(rows)} rows because of the size limit; ask for fewer or shorter columns to see more.")
    total = max(result.total_rows, seen + len(result.rows))
    out: dict[str, Any] = {
        "columns": list(result.columns),
        "rows": rows,
        "row_count": len(rows),
        "truncated": total > seen + len(rows),
    }
    if out["truncated"]:
        out["total_rows"] = total
    if result.as_of is not None:
        out["as_of"] = jsonable(result.as_of)
    if notes:
        out["notes"] = notes
    return out
