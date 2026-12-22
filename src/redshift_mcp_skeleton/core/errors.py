"""Failure categories: what a tool tells the model when it cannot answer.

A model reads the error text and decides what to do next, so every failure
falls into one of five categories, each with a different next step:

    invalid_input     the arguments are wrong            -> correct them and call again
    not_allowed       this caller may not see the data   -> tell the user, do not retry
    try_again_later   a temporary condition              -> wait, then retry
    setup_required    the operator has to fix the setup  -> tell the user what to fix
    internal          a defect or an unexpected failure  -> tell the user the reference id

The first four carry a message written for the model. The text of an
`internal` failure never leaves the server: the model gets a reference id
and the details go to the server log under that id.

Tool functions and data-access code raise these (or subclasses of them).
A plain ValueError counts as invalid_input. Anything else is internal.
"""

from __future__ import annotations

import logging
import uuid
from typing import Callable, Iterable

log = logging.getLogger("redshift_mcp_skeleton")


class ToolFailure(Exception):
    """Base class. Raised directly, it is an internal failure."""

    category = "internal"


class InvalidInput(ToolFailure):
    category = "invalid_input"


class NotAllowed(ToolFailure):
    category = "not_allowed"


class TryAgainLater(ToolFailure):
    category = "try_again_later"


class SetupRequired(ToolFailure):
    category = "setup_required"


# Turns an exception the framework does not know (an AWS SDK error, a driver
# error) into a ToolFailure, or returns None to leave it as internal.
Translator = Callable[[BaseException], "ToolFailure | None"]


def classify(exc: BaseException, translators: Iterable[Translator] = ()) -> tuple[str, str, str | None]:
    """(category, text for the model, reference id or None) for any exception."""
    failure: ToolFailure | None = exc if isinstance(exc, ToolFailure) else None
    if failure is None:
        for translate in translators:
            failure = translate(exc)
            if failure is not None:
                break
    if failure is None and isinstance(exc, ValueError):
        failure = InvalidInput(str(exc))
    if failure is not None and failure.category != "internal":
        return failure.category, f"{failure.category}: {failure}", None

    ref = uuid.uuid4().hex[:8]
    log.error("internal failure, ref %s", ref, exc_info=exc)
    return "internal", f"internal: unexpected failure, reference {ref}. Details are in the server log.", ref
