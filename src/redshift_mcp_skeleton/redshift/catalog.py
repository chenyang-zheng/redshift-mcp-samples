"""What the signed-in database user may read: tables, views and their columns."""

from __future__ import annotations

import re
from typing import Any

from ..core.errors import InvalidInput
from ..core.result import jsonable
from .data_api import DataApi

SAMPLE_ROWS = 3
SAMPLE_CHARS = 200  # of each value: enough to see what a column looks like

_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_$]*"
_SCHEMA_NAME = re.compile(rf"^{_IDENTIFIER}$")
_TABLE_NAME = re.compile(rf"^{_IDENTIFIER}(\.{_IDENTIFIER})?$")

# Catalog tables only, because the privilege functions run on the leader node
# and cannot be combined with the SVV_* system views. Lists exactly what the
# signed-in database user may SELECT, so the model is never shown a table it
# would then be refused. External (Spectrum) tables are not in pg_class.
_LIST_TABLES = """\
SELECT n.nspname AS table_schema,
       c.relname AS table_name,
       CASE c.relkind WHEN 'r' THEN 'TABLE' ELSE 'VIEW' END AS table_type
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'v')
  AND n.nspname NOT LIKE 'pg\\\\_%' AND n.nspname <> 'information_schema'
  AND has_schema_privilege(n.oid, 'usage')
  AND has_table_privilege(c.oid, 'select'){schema_filter}
ORDER BY 1, 2"""


def list_tables(api: DataApi, schema: str | None = None, max_rows: int = 1000) -> dict:
    schema_filter = ""
    if schema:
        if not _SCHEMA_NAME.match(schema):
            raise InvalidInput(f"Not a valid schema name: {schema!r}")
        # Safe to inline: the pattern above admits no quote or space.
        schema_filter = f"\n  AND n.nspname = '{schema.lower()}'"
    result = api.read_only(_LIST_TABLES.format(schema_filter=schema_filter), max_rows=max_rows)
    out = {"tables": result.records(), "truncated": result.truncated}
    if result.truncated:
        out["total_tables"] = result.total_rows
    return out


def _shorten(value: Any) -> Any:
    return value[:SAMPLE_CHARS] + "..." if isinstance(value, str) and len(value) > SAMPLE_CHARS else value


def describe_table(api: DataApi, name: str) -> dict:
    if not _TABLE_NAME.match(name):
        raise InvalidInput(f"Not a valid table name: {name!r}. Use 'table' or 'schema.table'.")
    # The database decides whether this user may read the table; a table it
    # may not read fails here with "permission denied", like any query would.
    result = api.read_only(f"SELECT * FROM {name} LIMIT {SAMPLE_ROWS}", max_rows=SAMPLE_ROWS)
    return {
        "table": name,
        "columns": [{"name": c, "type": t} for c, t in zip(result.columns, result.column_types)],
        "sample": [[_shorten(value) for value in row] for row in jsonable(result.rows)],
    }
