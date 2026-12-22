"""The tool contract and what the framework does around every tool call.

A tool is a plain function with `@tool(...)` on it:

    @tool(toolset="examples", max_rows=50)
    def top_customers(caller: Caller, top_n: TopN = 10) -> Result:
        '''What the tool answers, written for the model.'''
        return ...   # fetch the data however your platform provides it

The contract is the decorator arguments, the docstring and the type
annotations. How the function gets its data is its own business: the
framework never looks inside.

`register` wraps each function so that every call, of every tool, goes
through the same steps (a call that fails step 1 ends there, without an
audit record):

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
from dataclasses import dataclass
from typing import Any, Callable, Collection, Iterable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import audit
from .caller import Caller, Identity
from .errors import InvalidInput, NotAllowed, ToolFailure, Translator, classify
from .paging import Cursors
from .result import HARD_MAX_ROWS, MAX_RESULT_CHARS, Result, envelope, jsonable, size_of

# Every tool of this server only reads, and only from the configured database.
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


@dataclass(frozen=True)
class ToolSpec:
    fn: Callable[..., Any]
    name: str
    description: str
    toolset: str
    max_rows: int
    log_args: bool
    free_sql: bool
    paged: bool
    caller_param: str | None  # name of the parameter annotated `Caller`, if any


class ConventionError(Exception):
    """A tool breaks a rule of the framework. Raised at start-up, not per call."""


def tool(
    *,
    toolset: str,
    max_rows: int = 200,
    name: str | None = None,
    description: str | None = None,
    log_args: bool = True,
    free_sql: bool = False,
    paged: bool = False,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Declare a function as a tool. It stays an ordinary, directly callable function.

    Put it on top: other decorators go below @tool, or they would not take effect.

    toolset      the group it belongs to; a deployment enables toolsets, not single tools
    max_rows     most rows a Result may return in one call (at most HARD_MAX_ROWS)
    name         tool name shown to the model; defaults to the function name
    description  text shown to the model; defaults to the docstring
    log_args     False keeps argument values out of the audit record (not out of error details in the server log)
    free_sql     True when the tool runs SQL the model wrote; such a tool cannot be
                 served together with tools that take a Caller (see conventions.py)
    paged        True lets a program fetch the rows beyond max_rows page by page (see paging.py)
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(fn, eval_str=True)
        callers = [p.name for p in signature.parameters.values() if p.annotation is Caller]
        fn.__tool_spec__ = ToolSpec(  # type: ignore[attr-defined]
            fn=fn,
            name=name or fn.__name__,
            description=inspect.cleandoc(description or fn.__doc__ or ""),
            toolset=toolset,
            max_rows=max_rows,
            log_args=log_args,
            free_sql=free_sql,
            paged=paged,
            caller_param=callers[0] if callers else None,
        )
        return fn

    return decorator


def spec_of(fn: Callable[..., Any]) -> ToolSpec:
    spec = getattr(fn, "__tool_spec__", None)
    if spec is None:
        raise ConventionError(f"{getattr(fn, '__name__', fn)!r} is not declared with @tool")
    if spec.fn is not fn:
        # functools.wraps copies the spec onto the wrapper, but the spec still
        # points at the inner function: the server would run the tool without
        # the wrapper, for example without its permission check.
        raise ConventionError(f"{spec.name!r} has a decorator above @tool, which would be skipped; put @tool on top")
    return spec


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
    from .conventions import problems  # here to avoid a circular import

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
