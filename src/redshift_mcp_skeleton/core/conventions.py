"""Rules every tool has to follow, checked by code instead of by review.

`problems` runs when the server starts (see tooling.register) and in the
unit tests, so a new tool that breaks a rule fails fast with the reason.
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Iterable

from pydantic import TypeAdapter

from .caller import Caller, CallerFromModel
from .contract import ToolSpec
from .result import HARD_MAX_ROWS

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
MIN_DESCRIPTION_CHARS = 20

# A parameter with one of these names lets the model say who it is acting
# for. Identity comes from the server: declare a parameter of type Caller.
# The list is a reminder, not a proof: it cannot know every name (`email`,
# `employee_no`, ...), so reviewers still have to look.
IDENTITY_NAMES = frozenset({
    "user", "user_id", "userid", "user_name", "username",
    "caller", "caller_id", "principal", "principal_id",
    "on_behalf_of", "impersonate", "tenant", "tenant_id",
})


# A parameter with one of these names most likely carries SQL.
SQL_NAMES = frozenset({"sql", "sql_text", "statement"})


def _mixed_audiences(specs: list[ToolSpec]) -> list[str]:
    """Tools that run the model's SQL, served next to tools that answer per user.

    Per-user tools tell the database who is asking through a session variable.
    Whoever can run SQL of their own can set that variable too, and read
    another user's rows. So the two kinds never share a server.
    """
    free = sorted(s.name for s in specs if s.free_sql)
    per_user = sorted(s.name for s in specs if s.caller_param)
    if not (free and per_user):
        return []
    return [
        f"free-form SQL ({', '.join(free)}) cannot be served together with tools that answer per user "
        f"({', '.join(per_user)}): SQL written by the model could change whose rows it reads. "
        "Enable only one of these toolsets"
    ]


def _contains_caller(annotation: Any) -> bool:
    """Whether a Caller sits anywhere inside this type (see Caller for how it tells)."""
    try:
        TypeAdapter(annotation)
    except CallerFromModel:
        return True
    except Exception:  # not a type pydantic can handle; the SDK reports that on its own
        return False
    return False


def problems(specs: Iterable[ToolSpec]) -> list[str]:
    specs = list(specs)
    found = _mixed_audiences(specs)
    seen: set[str] = set()
    for spec in specs:
        where = f"tool {spec.name!r}"
        if not _NAME.match(spec.name):
            found.append(f"{where}: the name must be lower_snake_case")
        if spec.name in seen:
            found.append(f"{where}: the name is used by more than one tool")
        seen.add(spec.name)
        if len(spec.description) < MIN_DESCRIPTION_CHARS:
            found.append(f"{where}: needs a description (docstring) that tells the model what it answers")
        if inspect.iscoroutinefunction(spec.fn) or inspect.isasyncgenfunction(spec.fn):
            found.append(f"{where}: is an async function, which the framework does not await; write it with plain `def`")
        if not 1 <= spec.max_rows <= HARD_MAX_ROWS:
            found.append(f"{where}: max_rows must be between 1 and {HARD_MAX_ROWS}")

        callers = 0
        for p in inspect.signature(spec.fn, eval_str=True).parameters.values():
            if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                found.append(f"{where}: *{p.name} hides the parameters from the model; declare each one")
            elif p.annotation is Caller:
                callers += 1
            elif p.annotation is p.empty:
                found.append(f"{where}: parameter {p.name!r} needs a type annotation")
            elif p.name.lower() in SQL_NAMES and not spec.free_sql:
                found.append(f"{where}: parameter {p.name!r} looks like SQL from the model; declare @tool(free_sql=True)")
            elif _contains_caller(p.annotation):
                found.append(
                    f"{where}: parameter {p.name!r} would let the model fill in the caller; annotate it as plain "
                    "`Caller` (no Optional, Annotated or subclass). The call is refused when there is no caller"
                )
            elif p.name.lower() in IDENTITY_NAMES:
                found.append(
                    f"{where}: parameter {p.name!r} would let the model choose whose data to read; "
                    "take the identity from a parameter of type Caller instead"
                )
        if callers > 1:
            found.append(f"{where}: more than one parameter of type Caller")
    return found
