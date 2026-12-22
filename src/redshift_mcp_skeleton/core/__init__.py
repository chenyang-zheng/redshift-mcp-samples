"""Framework core: the tool contract and what happens around every tool call.

Nothing in this package knows where the data comes from. See tooling.py for
the call sequence, and the `redshift` package for data-access building blocks.
"""

from .caller import Caller, Identity, env_identity
from .errors import InvalidInput, NotAllowed, SetupRequired, ToolFailure, TryAgainLater
from .result import Result
from .tooling import HARD_MAX_ROWS, ConventionError, register, tool

__all__ = [
    "Caller",
    "ConventionError",
    "HARD_MAX_ROWS",
    "Identity",
    "InvalidInput",
    "NotAllowed",
    "Result",
    "SetupRequired",
    "ToolFailure",
    "TryAgainLater",
    "env_identity",
    "register",
    "tool",
]
