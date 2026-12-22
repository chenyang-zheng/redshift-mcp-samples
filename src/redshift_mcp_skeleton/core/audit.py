"""One record per tool call: who asked which tool for what, and what came back.

Records are JSON lines on the logger `redshift_mcp_skeleton.audit`. The
server sends that logger to stderr; attach your own handler to ship the
records to wherever your organisation keeps audit trails.

A call whose arguments do not match the tool's schema leaves no record: the
MCP SDK rejects it before the framework sees it, and no tool code runs.

Argument values are part of the record by default, because "which customer
did this user look up" is what an audit is for. A tool whose arguments may
hold free text or personal data sets `log_args=False`; then only the
argument names are recorded. Result rows are never recorded.

`log_args` covers this record only. The server log also holds the details of
failures, and a database error can quote a value, so restrict who reads it.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Mapping

log = logging.getLogger("redshift_mcp_skeleton.audit")

log.setLevel(logging.INFO)  # here, so that no entry point can forget it

MAX_VALUE_CHARS = 4000


def _clip(value: Any) -> Any:
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    text = str(value)
    return text if len(text) <= MAX_VALUE_CHARS else f"{text[:MAX_VALUE_CHARS]}... [cut, {len(text)} characters in total]"


def record(
    *,
    tool: str,
    caller_id: str | None,
    arguments: Mapping[str, Any],
    log_args: bool,
    outcome: str,  # "ok" or a failure category
    duration_ms: int,
    row_count: int | None = None,
    truncated: bool | None = None,
    reference: str | None = None,  # finds the details in the server log
    source_ref: str | None = None,  # finds the request at the data source
) -> None:
    entry: dict[str, Any] = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "tool": tool,
        "caller": caller_id,
        "outcome": outcome,
        "duration_ms": duration_ms,
    }
    if log_args:
        entry["arguments"] = {k: _clip(v) for k, v in arguments.items()}
    else:
        entry["argument_names"] = sorted(arguments)
    if row_count is not None:
        entry["row_count"] = row_count
        entry["truncated"] = bool(truncated)
    if reference:
        entry["reference"] = reference
    if source_ref:
        entry["source_ref"] = source_ref
    log.info(json.dumps(entry, ensure_ascii=False, default=str))
