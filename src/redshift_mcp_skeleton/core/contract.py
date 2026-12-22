"""The tool contract: what the author of a tool declares.

A tool is a plain function with `@tool(...)` on it:

    @tool(toolset="reports", max_rows=50)
    def top_customers(caller: Caller, top_n: TopN = 10) -> Result:
        '''What the tool answers, written for the model.'''
        return ...   # fetch the data however your platform provides it

The contract is the decorator arguments, the docstring and the type
annotations. How the function gets its data is its own business: the
framework never looks inside. What happens around a call is in tooling.py,
the rules a declaration has to follow are in conventions.py.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Callable

from .caller import Caller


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
