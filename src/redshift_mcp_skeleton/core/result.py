"""The one shape every tabular tool result takes.

A tool function returns a Result (or a subclass, such as the Redshift
QueryResult). The framework turns it into the same envelope for every tool,
so a model learns the shape once:

    columns, rows, row_count, truncated      always
    total_rows                               only when truncated
    as_of                                    when the data source says how current the data is
    notes                                    when there is something to know about the figures

`as_of` and `notes` come from the data source. The framework only gives
them a fixed place.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any


@dataclass
class Result:
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    total_rows: int = 0  # rows the source produced; may exceed len(rows)
    as_of: str | date | datetime | None = None  # how current the data is
    notes: list[str] = field(default_factory=list)  # definitions, caveats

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


def envelope(result: Result, max_rows: int) -> dict:
    """The result as the model sees it, cut to max_rows."""
    rows = result.rows[:max_rows]
    total = max(result.total_rows, len(result.rows))
    out: dict[str, Any] = {
        "columns": list(result.columns),
        "rows": jsonable(rows),
        "row_count": len(rows),
        "truncated": total > len(rows),
    }
    if out["truncated"]:
        out["total_rows"] = total
    if result.as_of is not None:
        out["as_of"] = jsonable(result.as_of)
    if result.notes:
        out["notes"] = list(result.notes)
    return out
