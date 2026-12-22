"""What the framework does around every tool call.

`register` wraps each function declared with @tool (see contract.py) so that
every call, of every tool, goes through the same steps (a call that fails
step 1 ends there, without an audit record):

    1. arguments are validated against the annotations     (by the MCP SDK)
    2. the caller is resolved and passed in, if the function asks for one
    3. the function runs
    4. a Result is cut to the row and size limits and put in the standard envelope
    5. a failure is sorted into a category the model can act on
    6. one audit record is written, success or not
"""

from __future__ import annotations

import inspect
import time
from typing import Any, Callable, Collection, Iterable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import audit
from .caller import Caller, Identity
from .contract import ConventionError, ToolSpec, spec_of, tool
from .conventions import problems
from .errors import InvalidInput, NotAllowed, ToolFailure, Translator, classify
from .paging import Cursors
from .result import HARD_MAX_ROWS, MAX_RESULT_CHARS, Result, envelope, jsonable, size_of

# Every tool of this server only reads, and only from the configured database.
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def _shape(spec: ToolSpec, value: Any, cursors: Cursors, caller: Caller | None) -> dict:
    if isinstance(value, Result):
        return cursors.page(value, spec.max_rows, caller) if spec.paged else envelope(value, spec.max_rows)
    if isinstance(value, dict):
        if "rows" in value:
            raise ToolFailure(f"tool {spec.name} returned a dict with rows, which max_rows does not limit; return a Result")
        value = jsonable(value)
        if size_of(value) > MAX_RESULT_CHARS:
            raise InvalidInput(f"the answer is larger than one result may be ({MAX_RESULT_CHARS} characters); ask for less")
        return value
    raise ToolFailure(f"tool {spec.name} returned {type(value).__name__}; expected a Result or a dict")


def _page_tool(cursors: Cursors, identity: Identity) -> Callable[..., Any]:
    """The tool that serves the following pages, for all tools declared with paged=True."""

    # The cursor stays out of the audit record; source_ref says which result it was.
    @tool(toolset="core", max_rows=HARD_MAX_ROWS, log_args=False, paged=True)
    def fetch_page(cursor: str) -> Result:
        """The next page of an earlier result: pass the next_cursor that came with the previous page.

        Meant for programs that need every row. The last page has no next_cursor.
        """
        return cursors.rest(cursor, identity())

    return fetch_page


def bind(
    spec: ToolSpec,
    *,
    identity: Identity,
    translators: Iterable[Translator] = (),
    cursors: Cursors | None = None,
) -> Callable[..., dict]:
    """The function the MCP server exposes for one tool: the tool function plus steps 2-6."""
    translators = tuple(translators)
    cursors = cursors or Cursors()
    # What the model sees: the tool function's parameters minus the caller.
    signature = inspect.signature(spec.fn, eval_str=True)
    public = [p for p in signature.parameters.values() if p.name != spec.caller_param]
    public_names = {p.name for p in public}

    def call(**arguments: Any) -> dict:
        started = time.monotonic()
        caller: Caller | None = None
        value: Any = None

        def write_audit(outcome: str, **more: Any) -> None:
            audit.record(
                tool=spec.name,
                caller_id=caller.user_id if caller else None,
                arguments=arguments,
                log_args=spec.log_args,
                outcome=outcome,
                duration_ms=int((time.monotonic() - started) * 1000),
                **more,
            )

        try:
            # The caller is never taken from the arguments, whatever they are named.
            unknown = sorted(set(arguments) - public_names)
            if unknown:
                raise InvalidInput(f"unknown argument(s): {', '.join(unknown)}")
            caller = identity()
            passed = dict(arguments)
            if spec.caller_param:
                if caller is None:
                    # Fail closed: a tool that answers on behalf of someone
                    # does not run when the server cannot say who that is.
                    raise NotAllowed(
                        "this tool answers on behalf of a user, and the server has no caller identity configured"
                    )
                passed[spec.caller_param] = caller
            value = spec.fn(**passed)
            payload = _shape(spec, value, cursors, caller)
        except Exception as exc:
            category, text, reference = classify(exc, translators)
            # The function may have failed, or succeeded with a result that is refused.
            write_audit(category, reference=reference, source_ref=getattr(exc if value is None else value, "source_ref", None))
            raise ToolError(text) from None
        write_audit(
            "ok",
            row_count=payload.get("row_count"),
            truncated=payload.get("truncated"),
            source_ref=getattr(value, "source_ref", None),
        )
        return payload

    call.__signature__ = signature.replace(parameters=public, return_annotation=dict)  # type: ignore[attr-defined]
    call.__name__ = call.__qualname__ = spec.name
    call.__doc__ = spec.description
    return call


def register(
    mcp: MCPServer,
    tools: Iterable[Callable[..., Any]],
    *,
    toolsets: Collection[str],
    identity: Identity,
    translators: Iterable[Translator] = (),
) -> list[str]:
    """Expose the tools of the enabled toolsets, and fetch_page if one is paged. Returns their names."""
    specs = [spec for spec in map(spec_of, tools) if spec.toolset in toolsets]
    cursors = Cursors()
    if any(spec.paged for spec in specs):
        specs.append(spec_of(_page_tool(cursors, identity)))
    found = problems(specs)
    if found:
        raise ConventionError("Tools break the framework conventions:\n  - " + "\n  - ".join(found))
    for spec in specs:
        mcp.add_tool(
            bind(spec, identity=identity, translators=translators, cursors=cursors),
            name=spec.name,
            description=spec.description,
            annotations=READ_ONLY,
        )
    return [spec.name for spec in specs]
