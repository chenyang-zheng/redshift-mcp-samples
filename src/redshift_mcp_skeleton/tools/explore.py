"""Toolset `explore`: look around the database and run free-form read-only SQL.

For development and for analysts who are allowed to see everything the
database role can read. These tools take SQL from the model, so they do not
belong in a deployment that relies on session variables to tell users apart.
`query` is marked free_sql, so the server refuses to start with both.
"""

from __future__ import annotations

from typing import Any, Callable

from ..core import HARD_MAX_ROWS, InvalidInput, NotAllowed, Result, tool
from ..redshift import PermissionDenied, QueryError, QueryTimeout, catalog, default_api

INSTRUCTIONS = """\
Exploring the database:
1. Call list_tables to see the tables and views you are allowed to read.
2. Call describe_table for the columns and a few sample rows of the one you need.
3. Write ONE SELECT statement and call query. Aggregate in SQL instead of fetching many rows.
"""


def _sql_from_model(run: Callable[[], Any]) -> Any:
    """Here the model wrote the SQL (or the table name), so it may read the database's own error text."""
    try:
        return run()
    except QueryTimeout:
        raise
    except PermissionDenied as e:
        raise NotAllowed(e.detail, source_ref=e.source_ref) from None
    except QueryError as e:
        raise InvalidInput(str(e), source_ref=e.source_ref) from None


@tool(toolset="explore", max_rows=HARD_MAX_ROWS)
def list_tables(schema: str | None = None) -> dict:
    """List the tables and views this server may read: schema, name and type. Optionally only one schema."""
    return _sql_from_model(lambda: catalog.list_tables(default_api(), schema, max_rows=HARD_MAX_ROWS))


@tool(toolset="explore")
def describe_table(name: str) -> dict:
    """Columns (name, type) and 3 sample rows of one table or view, e.g. 'mart.mv_service_monthly'."""
    return _sql_from_model(lambda: catalog.describe_table(default_api(), name))


@tool(toolset="explore", max_rows=HARD_MAX_ROWS, free_sql=True, paged=True)
def query(sql: str, max_rows: int = 200) -> Result:
    """Run ONE read-only SQL statement (SELECT / WITH / SHOW / EXPLAIN).

    Runs inside a READ ONLY transaction as a database user that only has
    SELECT on the exposed schemas. Returns columns, rows, and whether the
    result was truncated. One call returns at most 1000 rows; if max_rows asks
    for more, next_cursor leads to the next page, up to a limit the server
    sets. Aggregate in SQL rather than fetching many rows.
    """
    return _sql_from_model(lambda: default_api().read_only(sql, max_rows=max(1, max_rows)))


TOOLS = [list_tables, describe_table, query]
